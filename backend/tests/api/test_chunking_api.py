from sqlalchemy import event
from app.processing.chunking.core import chunk_document
from app.processing.chunking.config import resolve_config
from support.knowledge_bases import client


def create(client):
    return client.post("/api/v1/knowledge-bases", json={"name": "分块规则"}).json()


def test_defaults_persist_and_reset(client):
    item = create(client)
    path = f"/api/v1/knowledge-bases/{item['id']}/processing-defaults"
    initial = client.get(path).json()
    assert initial["overrides"] == {} and initial["effective"]["parent_size"] == 4096
    sparse = {"parent_child_enabled": False, "chunk_overlap": 0, "languages": [], "separators": [], "token_limit": 0}
    updated = client.patch(path, json={"expected_config_version": 1, "overrides": sparse})
    assert updated.status_code == 200, updated.text
    assert updated.json()["overrides"] == sparse
    assert updated.json()["effective"]["chunk_overlap"] == 0
    assert client.get(path).json() == updated.json()
    assert client.get(f"/api/v1/knowledge-bases/{item['id']}").json()["processing_defaults"] == sparse
    restored = client.patch(path, json={"expected_config_version": 2, "overrides": {}})
    assert restored.json()["overrides"] == {}
    assert restored.json()["effective"]["parent_child_enabled"] is True
    assert restored.json()["effective"]["chunk_overlap"] == 80


def test_version_conflict_and_invalid_change_preserve_saved_data(client):
    item = create(client)
    path = f"/api/v1/knowledge-bases/{item['id']}/processing-defaults"
    assert client.patch(path, json={"expected_config_version": 1, "overrides": {"chunk_overlap": 0}}).status_code == 200
    conflict = client.patch(path, json={"expected_config_version": 1, "overrides": {"chunk_overlap": 10}})
    assert conflict.status_code == 409 and conflict.json()["code"] == "processing_config_conflict"
    invalid = client.patch(path, json={"expected_config_version": 2, "overrides": {"parent_size": 128, "child_size": 384}})
    assert invalid.status_code == 422
    assert client.get(path).json()["overrides"] == {"chunk_overlap": 0}
    assert client.get(path).json()["config_version"] == 2


def test_create_accepts_defaults_and_rejects_null(client):
    response = client.post("/api/v1/knowledge-bases", json={"name": "新配置", "processing_defaults": {"parent_child_enabled": False, "chunk_overlap": 0}})
    assert response.status_code == 201
    assert response.json()["processing_defaults"]["parent_child_enabled"] is False
    assert client.post("/api/v1/knowledge-bases", json={"name": "无效", "processing_defaults": {"parent_child_enabled": None}}).status_code == 422


def test_preview_reuses_core_without_sql_or_tasks(client, monkeypatch):
    engine = client.app.state.session_factory.kw["bind"].sync_engine
    authentication_reads = []
    def no_sql(connection, cursor, statement, parameters, context, executemany):
        # The public endpoint authenticates the login and locks the account.
        # Preview itself may neither read business tables nor write any table.
        if not context.compiled or not getattr(context.compiled.statement, 'is_select', False):
            raise AssertionError("preview must not write persistence")
        from sqlalchemy.sql import visitors
        from sqlalchemy import Table
        tables = {node.name for node in visitors.iterate(context.compiled.statement) if isinstance(node, Table)}
        assert tables and tables <= {'accounts', 'login_sessions'}, "preview must not read business persistence"
        authentication_reads.append(tables)
    def no_task(*args, **kwargs):
        raise AssertionError("preview must not enqueue tasks")
    event.listen(engine, "before_cursor_execute", no_sql)
    monkeypatch.setattr(client.app.state.celery_app, "send_task", no_task)
    text = "# 配送😀\r\n" + "验货后发货。\r\n" * 120
    overrides = {"parent_size": 512, "child_size": 128}
    try:
        response = client.post("/api/v1/chunking/preview", json={"text": text, "overrides": overrides})
    finally:
        event.remove(engine, "before_cursor_execute", no_sql)
    assert response.status_code == 200, response.text
    actual = response.json()
    assert authentication_reads
    expected = chunk_document(text, resolve_config(overrides))
    assert {key: actual[key] for key in expected} == expected
    assert actual["config_fingerprint"] and not actual["diagnostics"]["model_limits_checked"]
    assert not client.app.state.preview_runner.active


def test_preview_limits_unicode_and_empty_text(client):
    response = client.post("/api/v1/chunking/preview", json={"text": "😀" * 65536})
    assert response.status_code == 200, response.text
    assert response.json()["normalized_codepoints"] == 65536
    too_large = client.post("/api/v1/chunking/preview", json={"text": "😀" * 65537})
    assert too_large.status_code == 422 and too_large.json()["code"] == "preview_sample_too_large"
    for text in ["", " \r\n "]:
        assert client.post("/api/v1/chunking/preview", json={"text": text}).status_code == 422
    assert client.get("/api/v1/knowledge-bases").json() == []


def test_http_timeout_is_stable_and_releases_compute(client, monkeypatch):
    import asyncio
    import sys
    runner = client.app.state.preview_runner
    runner.timeout = .05
    processes = []
    async def slow_spawn():
        process = await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(60)", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        processes.append(process)
        return process
    monkeypatch.setattr(runner, "_spawn", slow_spawn)
    response = client.post("/api/v1/chunking/preview", json={"text": "测试超时"})
    assert response.status_code == 422
    assert response.json()["code"] == "preview_timeout"
    assert response.json()["request_id"]
    assert processes[0].returncode is not None and not runner.active


def test_missing_kb_cannot_write_defaults_and_invalid_preview_is_read_only(client):
    missing = client.patch("/api/v1/knowledge-bases/00000000-0000-0000-0000-000000000099/processing-defaults", json={"expected_config_version": 1, "overrides": {}})
    assert missing.status_code == 404
    invalid = client.post("/api/v1/chunking/preview", json={"text": "有效文字", "overrides": {"parent_size": 128}})
    assert invalid.status_code == 422 and invalid.json()["code"] == "invalid_chunk_config"
    assert client.get("/api/v1/knowledge-bases").json() == []
