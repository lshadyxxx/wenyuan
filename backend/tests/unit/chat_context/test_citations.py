"""Answer syntax fixtures mirrored in frontend/components/chat/citations.test.ts."""
import pytest

from app.modules.qa.citations import citation_numbers, citation_spans


@pytest.mark.parametrize('text,expected', [
    ('$.items[0].id 与 $.items[1].id，结论[2]', [2]),
    ('items[0][1] $[1][2] [1][2].id，结论[3]', [3]),
    ('中文后引用[1][2]，另一个 [999]', [1, 2, 999]),
    ('Supported.[1] and [1] again.', [1, 1]),
    ('0.50 °C[1] 与 32 °F[2]，items[2] a.b[2] $.items[2] [999]', [1, 2, 999]),
    ('[0] [01] [-1] [1.0] [１２]', []),
    ('[1][2][3][4][5] 路径[1][2][3].id', [1, 2, 3, 4, 5]),
    ('~~~language' + chr(13) + chr(10) + '[999]' + chr(13) + chr(10) + '~~~' + chr(13) + chr(10) + '[1]', [1]),
    (r'转义 \[999]，偶数反斜杠 \\[1]', [1]),
    ('`[999] $.items[0]` 正文[1]', [1]),
    ('``含 ` [999] 的代码`` 正文[1]', [1]),
    ('`跨行\n[999]` 正文[1]', [1]),
    ('未闭合 ` 普通文字[1]', [1]),
    ('```json\n{"key": [999]}\n```\n正文[1]', [1]),
    ('   ~~~~\n[999]\n~~~\n[999]\n~~~~\n正文[1]', [1]),
    ('```\n[999]\n未闭合代码[1]', []),
    ('[1]\n```\n[999]\n```\n[2]', [1, 2]),
    ('partial[999].txt 中文[1].txt 正文[2]', [2]),
    ('$["items"][1] $[' + chr(39) + 'items' + chr(39) + '][2] [0][1] 中文[3]', [3]),
])
def test_citation_syntax(text, expected):
    spans = citation_spans(text)
    assert [number for _, _, number in spans] == expected
    assert citation_numbers(text) == set(expected)
    assert all(text[start:end] == f'[{number}]' for start, end, number in spans)
    assert all(left[1] <= right[0] for left, right in zip(spans, spans[1:]))


def test_spans_preserve_exact_offsets_and_repeated_occurrences():
    assert citation_spans('中[1] `略[2]` [1][2]') == [(1, 4, 1), (12, 15, 1), (15, 18, 2)]
