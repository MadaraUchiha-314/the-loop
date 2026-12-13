"""The marks the page colours a diff from."""

from the_loop.walkthrough import highlight as h


def parts(source: str, language: str, line: int):
    """Each marked part of one line as (text, class)."""
    row = h.code_marks(source.encode(), language, [line]).get(line, [])
    text = source.split("\n")[line - 1].encode("utf-16-le")
    return [
        (text[2 * row[i] : 2 * (row[i] + row[i + 1])].decode("utf-16-le"), row[i + 2])
        for i in range(0, len(row), 3)
    ]


PY = '''def total(n, mode=None):
    """Add them up.

    A line in the middle of the docstring: for, in, 3.
    """
    # a comment
    return round_it(n * 2, "x")  # trailing
'''


def test_python_keywords_strings_comments_numbers_and_calls():
    assert ("def", h.KEYWORD) in parts(PY, "python", 1)
    assert ("None", h.KEYWORD) in parts(PY, "python", 1)
    assert parts(PY, "python", 6) == [("# a comment", h.COMMENT)]
    last = parts(PY, "python", 7)
    assert ("return", h.KEYWORD) in last and ("round_it", h.FUNCTION) in last
    assert ("2", h.NUMBER) in last and ('"x"', h.STRING) in last
    assert ("# trailing", h.COMMENT) in last


def test_a_line_inside_a_docstring_is_a_string_and_nothing_else():
    assert parts(PY, "python", 4) == [
        ("    A line in the middle of the docstring: for, in, 3.", h.STRING)
    ]
    assert parts(PY, "python", 5) == [('    """', h.STRING)]


def test_only_the_wanted_lines_are_marked():
    assert set(h.code_marks(PY.encode(), "python", [1, 7])) == {1, 7}
    assert h.code_marks(PY.encode(), "python", []) == {}
    assert h.code_marks(None, "python", [1]) == {}
    assert h.code_marks(PY.encode(), None, [1]) == {}
    assert h.code_marks(PY.encode(), "python", [999]) == {}


def test_marks_are_in_order_and_never_overlap():
    for line in range(1, 8):
        row = h.code_marks(PY.encode(), "python", [line]).get(line, [])
        end = 0
        for i in range(0, len(row), 3):
            assert row[i] >= end and row[i + 1] > 0
            end = row[i] + row[i + 1]


def test_columns_count_utf16_units_after_text_that_is_not_ascii():
    source = 's = "é😀"  # é\nreturn_ = 1\n'
    assert parts(source, "python", 1) == [('"é😀"', h.STRING), ("# é", h.COMMENT)]


def test_typescript_java_and_go():
    ts = "export function pay(x: number): Money {\n  return new Money(x); // c\n}\n"
    assert ("function", h.KEYWORD) in parts(ts, "typescript", 1)
    assert ("Money", h.TYPE) in parts(ts, "typescript", 1)
    assert ("// c", h.COMMENT) in parts(ts, "typescript", 2)
    java = (
        'class A {\n  /* block\n     more */\n  int f() { return g("s", 0x1F); }\n}\n'
    )
    assert parts(java, "java", 3) == [("     more */", h.COMMENT)]
    fourth = parts(java, "java", 4)
    assert ('"s"', h.STRING) in fourth and ("0x1F", h.NUMBER) in fourth
    assert ("g", h.FUNCTION) in fourth and ("return", h.KEYWORD) in fourth
    go = 'package a\n\nfunc F() string {\n\treturn `raw\nline` + "s"\n}\n'
    assert ("func", h.KEYWORD) in parts(go, "go", 3)
    assert parts(go, "go", 5)[0] == ("line`", h.STRING)


def test_malformed_code_is_still_marked_and_never_raises():
    broken = 'def f(:\n    return "x" +\n'
    assert ('"x"', h.STRING) in parts(broken, "python", 2)


def data(line: str, fmt: str):
    row = h.data_marks([line], fmt)[0]
    return [
        (line[row[i] : row[i] + row[i + 1]], row[i + 2]) for i in range(0, len(row), 3)
    ]


def test_yaml_json_and_toml_lines():
    assert data("  retries: 5  # why", "yaml") == [
        ("retries", h.KEY),
        ("5", h.NUMBER),
        ("# why", h.COMMENT),
    ]
    assert data('- name: "a # b"', "yaml") == [("name", h.KEY), ('"a # b"', h.STRING)]
    assert data('  "on": true,', "json") == [('"on"', h.KEY), ("true", h.KEYWORD)]
    assert data('  "v": "1.2", "n": -3.5', "json") == [
        ('"v"', h.KEY),
        ('"1.2"', h.STRING),
        ('"n"', h.KEY),
        ("-3.5", h.NUMBER),
    ]
    assert data("[tool.ruff]", "toml") == [("[tool.ruff]", h.KEY)]
    assert data("line-length = 88 # c", "toml") == [
        ("line-length", h.KEY),
        ("88", h.NUMBER),
        ("# c", h.COMMENT),
    ]
    assert h.data_marks(["a: 1"], None) == [[]]
    assert data("version: 1.2.3-rc1", "yaml") == [("version", h.KEY)]
