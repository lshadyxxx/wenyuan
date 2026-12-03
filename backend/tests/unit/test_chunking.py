import asyncio
import sys
import pytest
from pydantic import ValidationError
from app.processing.chunking.config import BUILTIN_SEPARATORS, ChunkOverrides, resolve_config
from app.processing.chunking.core import chunk_document, normalize_text
from app.modules.chunks.preview import PreviewRunner
from app.core.errors import ApiError


def test_sparse_falsy_overrides_and_restoration():
    sparse = ChunkOverrides(parent_child_enabled=False, chunk_overlap=0, token_limit=0, languages=[], separators=[])
    assert sparse.model_dump(exclude_unset=True) == {"parent_child_enabled": False, "chunk_overlap": 0, "token_limit": 0, "languages": [], "separators": []}
    effective = resolve_config(sparse)
    assert not effective.parent_child_enabled and effective.chunk_overlap == 0
    assert effective.separators == BUILTIN_SEPARATORS
    restored = resolve_config(ChunkOverrides())
    assert restored.parent_child_enabled and restored.chunk_overlap == 80


@pytest.mark.parametrize("data", [
    {"chunk_overlap": None}, {"parent_child_enabled": 0}, {"chunk_size": True},
    {"languages": ["en", "en"]}, {"separators": [""]}, {"separators": ["a", "a"]},
    {"chunk_size": 0}, {"parent_child_enabled": False, "chunk_size": 64, "chunk_overlap": 64},
    {"parent_size": 128, "child_size": 129},
])
def test_invalid_config_is_not_silently_normalized(data):
    with pytest.raises(ValidationError):
        resolve_config(ChunkOverrides(**data))


def assert_source_ranges(text, result):
    canonical = normalize_text(text)
    assert result["normalized_codepoints"] == len(canonical)
    for chunk in result["parents"] + result["chunks"]:
        assert chunk["content"] == canonical[chunk["start"]:chunk["end"]]
        assert chunk["end"] - chunk["start"] == len(chunk["content"])
    for chunk in result["chunks"]:
        if chunk["parent_index"] is not None:
            parent = result["parents"][chunk["parent_index"]]
            assert parent["start"] <= chunk["start"] < chunk["end"] <= parent["end"]


def test_unicode_crlf_parent_child_mapping_is_deterministic():
    text = "# 退货😀\r\n" + ("可在签收后30天退货。保留包装和订单号。\r\n" * 100)
    config = resolve_config({"parent_size": 512, "child_size": 128})
    result = chunk_document(text, config)
    assert result == chunk_document(normalize_text(text), config)
    assert len(result["parents"]) > 1
    assert len(result["chunks"]) > len(result["parents"])
    assert_source_ranges(text, result)


def test_zero_and_semantic_overlap_remain_bounded():
    text = ("每件商品都要单独检查。" * 7 + "\n\n") * 20
    for overlap in (0, 40):
        result = chunk_document(text, resolve_config({"parent_child_enabled": False, "chunk_size": 128, "chunk_overlap": overlap}))
        assert len(result["chunks"]) > 1
        for first, second in zip(result["chunks"], result["chunks"][1:]):
            assert 0 <= max(0, first["end"] - second["start"]) <= overlap
        assert_source_ranges(text, result)


def test_heading_selection_and_fenced_heading_fallback():
    text = "\n".join(f"# Topic {i}\n" + "Body text for the section. " * 6 for i in range(8))
    result = chunk_document(text, resolve_config({"parent_child_enabled": False, "chunk_size": 256, "chunk_overlap": 0}))
    assert result["diagnostics"]["selected_strategy"] == "heading"
    assert any(chunk["context_header"] for chunk in result["chunks"])
    fenced = "```markdown\n# not a heading\n## still code\n```\n" + "正文。" * 100
    result = chunk_document(fenced, resolve_config({"strategy": "heading", "parent_child_enabled": False}))
    # The source heading tier delegates internally when it sees no headings.
    assert result["diagnostics"]["selected_strategy"] == "heading"
    assert result["diagnostics"]["rejected"] == []
    assert all("not a heading" not in chunk["context_header"] for chunk in result["chunks"])


def test_heuristic_chapters_and_literal_separator():
    text = "\n".join(f"第{i}章 物流\n" + "商品检查与配送说明。" * 15 for i in range(1, 6))
    result = chunk_document(text, resolve_config({"strategy": "auto", "parent_child_enabled": False, "chunk_size": 256}))
    assert result["diagnostics"]["selected_strategy"] == "heuristic"
    literal = chunk_document("a.b" * 100, resolve_config({"strategy": "legacy", "parent_child_enabled": False, "chunk_size": 64, "chunk_overlap": 0, "separators": ["."]}))
    assert len(literal["chunks"]) < 10
    assert_source_ranges("a.b" * 100, literal)


def test_structure_protection_and_safety_limit_diagnostics():
    code = "```python\n" + "print('😀')\n" * 15 + "```\n"
    text = "开始。\n" + code + "\n| 商品 | 数量 |\n| --- | --- |\n| A | 12 |\n" + "结束。" * 20
    result = chunk_document(text, resolve_config({"parent_child_enabled": False, "chunk_size": 64, "chunk_overlap": 0}))
    assert any(code.rstrip("\n") in chunk["content"] for chunk in result["chunks"])
    assert "target_exceeded_to_preserve_structure" in result["diagnostics"]["warnings"]
    assert_source_ranges(text, result)
    long = "```\n" + "x" * 16000 + "\n```"
    limited = chunk_document(long, resolve_config({}))
    assert "protected_region_split_at_safety_limit" in limited["diagnostics"]["warnings"]
    assert_source_ranges(long, limited)


def test_timeout_kills_process_and_releases_capacity():
    async def run():
        runner = PreviewRunner(1, .15)
        spawned = []
        async def slow_spawn():
            process = await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(60)", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
            spawned.append(process)
            return process
        runner._spawn = slow_spawn
        with pytest.raises(ApiError) as error:
            await runner.run("sample", {})
        assert error.value.code == "preview_timeout"
        assert spawned[0].returncode is not None
        assert not runner.active and runner.slots.qsize() == 1
    asyncio.run(run())


def test_cancel_and_busy_cleanup():
    async def run():
        runner, spawned, processes = PreviewRunner(1, 3), asyncio.Event(), []
        async def slow_spawn():
            process = await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(60)", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
            processes.append(process)
            spawned.set()
            return process
        runner._spawn = slow_spawn
        task = asyncio.create_task(runner.run("sample", {}))
        await spawned.wait()
        with pytest.raises(ApiError) as error:
            await runner.run("another", {})
        assert error.value.code == "preview_busy"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert processes[0].returncode is not None
        assert not runner.active and runner.slots.qsize() == 1
    asyncio.run(run())


def test_disconnect_stops_compute():
    async def run():
        runner, processes = PreviewRunner(1, 3), []
        async def slow_spawn():
            process = await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(60)", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
            processes.append(process)
            return process
        async def disconnected():
            return True
        runner._spawn = slow_spawn
        with pytest.raises(asyncio.CancelledError):
            await runner.run("sample", {}, disconnected)
        assert processes[0].returncode is not None
    asyncio.run(run())


def test_heading_backbone_keeps_parent_ancestry():
    text = "# Root\n" + "\n".join(f"## Topic {i}\n" + "Body text. " * 20 for i in range(5))
    result = chunk_document(text, resolve_config({"strategy": "heading", "parent_child_enabled": False, "chunk_size": 256}))
    assert any(chunk["context_header"].startswith("# Root\n## Topic") for chunk in result["chunks"])
    assert_source_ranges(text, result)


def test_table_context_is_source_backed_even_with_parent_overlap():
    table = "| Product | Quantity |\n| --- | --- |\n" + "| A | 12345678901234567890 |\n" * 100
    text = "Intro paragraph.\n" + table + "\nEnd of table."
    result = chunk_document(text, resolve_config({"parent_size": 512, "child_size": 128}))
    rows = [chunk for chunk in result["chunks"] if chunk["start"] > text.index("| A |") and chunk["content"].lstrip().startswith("|")]
    assert rows
    assert all("| Product | Quantity |" in chunk["context_header"] for chunk in rows)
    assert_source_ranges(text, result)


def test_cancel_during_startup_does_not_orphan_process():
    async def run():
        runner, entered, release, processes = PreviewRunner(1, 3), asyncio.Event(), asyncio.Event(), []
        async def delayed_spawn():
            entered.set()
            await release.wait()
            process = await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(60)", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
            processes.append(process)
            return process
        runner._spawn = delayed_spawn
        task = asyncio.create_task(runner.run("sample", {}))
        await entered.wait()
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert processes[0].returncode is not None
        assert runner.slots.qsize() == 1 and not runner.active
    asyncio.run(run())


@pytest.mark.parametrize('strategy', ['auto', 'heading', 'heuristic', 'legacy'])
@pytest.mark.parametrize('parent_child', [False, True])
def test_html_tables_remain_complete_in_source_backed_chunks(strategy, parent_child):
    table = ('<table><thead><tr><th>设备</th><th>位置</th></tr></thead><tbody>\n'
        '<tr><td rowspan="2">EQ-003</td><td>机房A</td></tr>\n'
        '<tr><td>\n# cell heading\n第1章 cell text\n</td></tr>\n'
        + '<tr><td>EQ-004</td><td>检查温度与误差。</td></tr>\n' * 8 + '</tbody></table>')
    text = '# Before\n' + '说明。\n' * 50 + table + '\n# After\n' + '后续说明。\n' * 50
    result = chunk_document(text, resolve_config({'strategy': strategy,
        'parent_child_enabled': parent_child, 'parent_size': 512, 'child_size': 128,
        'chunk_size': 128, 'chunk_overlap': 40}))
    start, end = text.index('<table>'), text.index('</table>') + len('</table>')
    containing = []
    for chunk in result['parents'] + result['chunks']:
        if chunk['start'] < end and chunk['end'] > start:
            assert chunk['start'] <= start and chunk['end'] >= end
            assert table in chunk['content']
            containing.append(chunk)
        assert 'cell heading' not in chunk['context_header']
    assert containing
    assert 'target_exceeded_to_preserve_structure' in result['diagnostics']['warnings']
    assert_source_ranges(text, result)


def test_overlap_does_not_reuse_an_orphan_html_table_tail():
    table = '<table>\n<tr><td>First</td></tr>\n<tr><td>Last</td></tr>\n</table>'
    text = 'Before.\n' * 8 + table + '\nAfter.\n' * 40
    result = chunk_document(text, resolve_config({'strategy': 'legacy',
        'parent_child_enabled': False, 'chunk_size': 128, 'chunk_overlap': 40}))
    start, end = text.index('<table>'), text.index('</table>') + len('</table>')
    assert all(c['start'] <= start and c['end'] >= end
        for c in result['chunks'] if c['start'] < end and c['end'] > start)
    assert_source_ranges(text, result)


@pytest.mark.parametrize('size', [7500, 7501])
def test_html_table_safety_limit_is_explicit(size):
    prefix, suffix = '<table><tr><td>', '</td></tr></table>'
    table = prefix + '字' * (size - len(prefix) - len(suffix)) + suffix
    result = chunk_document(table, resolve_config({'parent_child_enabled': False,
        'chunk_size': 128, 'chunk_overlap': 0}))
    if size == 7500:
        assert [c['content'] for c in result['chunks']] == [table]
    assert ('protected_region_split_at_safety_limit' in result['diagnostics']['warnings']) == (size > 7500)
    assert max(len(c['content']) for c in result['chunks']) <= 7500
    assert_source_ranges(table, result)
