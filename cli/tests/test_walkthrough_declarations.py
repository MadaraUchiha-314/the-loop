"""The extractor lists every kind of declaration in each language (T1; R1.1, R1.2, R1.11)."""

import pytest

from the_loop.walkthrough.declarations import extract
from walkthrough_support import FIXTURES

LANGUAGES = FIXTURES / "languages"


def _found(name):
    source = (LANGUAGES / name).read_bytes()
    return {d.qualname: d for d in extract(name, source)}


#: file -> {qualname: (kind, visibility)}
EXPECTED = {
    "sample.py": {
        "LIMIT": ("constant", "public"),
        "_SECRET_FACTOR": ("constant", "internal"),
        "Pair": ("constant", "internal"),  # not in __all__
        "Colour": ("enum", "public"),
        "Shape": ("class", "public"),
        "Shape.area": ("method", "public"),
        "Shape._hidden": ("method", "internal"),
        "area": ("function", "public"),
        "_square": ("function", "internal"),
    },
    "sample.ts": {
        "LIMIT": ("constant", "public"),
        "hiddenFactor": ("constant", "internal"),
        "Pair": ("type", "public"),
        "Named": ("interface", "public"),
        "Colour": ("enum", "public"),
        "Shape": ("class", "public"),
        "Shape.area": ("method", "public"),
        "Shape.hidden": ("method", "internal"),
        "area": ("function", "public"),
        "square": ("function", "internal"),
        "double": ("function", "public"),
    },
    "sample.js": {
        "LIMIT": ("constant", "public"),  # named in `export { … }`
        "Shape": ("class", "public"),
        "Shape.area": ("method", "public"),
        "Shape.#hidden": ("method", "internal"),
        "area": ("function", "public"),
        "square": ("function", "internal"),
        "double": ("function", "internal"),
        "main": ("function", "public"),  # export default
    },
    "Sample.java": {
        "Sample": ("class", "public"),
        "Sample.LIMIT": ("constant", "public"),
        "Sample.HIDDEN_FACTOR": ("constant", "internal"),
        "Sample.Colour": ("enum", "public"),
        "Sample.Colour.label": ("method", "public"),
        "Sample.Named": ("interface", "public"),
        "Sample.Named.name": ("method", "public"),
        "Sample.area": ("method", "public"),
        "Sample.square": ("method", "internal"),
    },
    "sample.go": {
        "Limit": ("constant", "public"),
        "hiddenFactor": ("constant", "internal"),
        "Pair": ("type", "public"),
        "Named": ("interface", "public"),
        "Shape": ("struct", "public"),
        "colour": ("type", "internal"),
        "Shape.Area": ("method", "public"),
        "Shape.hidden": ("method", "internal"),
        "Area": ("function", "public"),
        "square": ("function", "internal"),
    },
}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_each_kind_is_listed_with_its_visibility(name):
    found = _found(name)
    for qualname, (kind, visibility) in EXPECTED[name].items():
        assert qualname in found, f"{name}: {qualname} not listed"
        assert (found[qualname].kind, found[qualname].visibility) == (kind, visibility)


def test_a_declaration_carries_its_file_signature_and_lines():
    area = _found("sample.py")["area"]
    assert area.path == "sample.py"
    assert area.signature == "def area(shape: Shape) -> int"
    assert (area.start_line, area.end_line) == (30, 31)
    assert area.text.startswith("def area(") and area.text.endswith("_SECRET_FACTOR")
    assert area.id == "sample.py::area::function"


def test_a_decorator_belongs_to_its_declaration():
    shape = _found("sample.py")["Shape"]
    assert shape.text.startswith("@dataclass")
    assert shape.signature == "@dataclass class Shape"


def test_python_without_an_export_list_uses_the_underscore_rule():
    found = {d.name: d for d in extract("m.py", b"def a(): pass\ndef _b(): pass\n")}
    assert found["a"].visibility == "public"
    assert found["_b"].visibility == "internal"


def test_two_declarations_of_one_name_get_distinct_ids():
    source = b"class A {\n  void f() {}\n  void f(int x) {}\n}\n"
    ids = [d.id for d in extract("A.java", source) if d.name == "f"]
    assert ids == ["A.java::A.f::method", "A.java::A.f~2::method"]


def test_an_unsupported_file_yields_nothing():
    assert extract("Dockerfile", b"FROM scratch\n") == []


def test_the_hash_follows_the_text():
    a = extract("m.py", b"def f():\n    return 1\n")[0]
    b = extract("m.py", b"\n\ndef f():\n    return 1\n")[0]
    c = extract("m.py", b"def f():\n    return 2\n")[0]
    assert a.hash == b.hash != c.hash


def test_a_comment_after_the_header_is_not_part_of_the_signature():
    (found,) = extract("m.py", b"def f(a):  # why\n    # more\n    return a\n")
    assert found.signature == "def f(a)"


def test_a_python_type_statement_is_a_type():
    """Inline, because the syntax is newer than the oldest Python the CLI supports."""
    (found,) = extract("m.py", b"type Pair = tuple[int, int]\n")
    assert (found.kind, found.name) == ("type", "Pair")


def _heads(name, source):
    return {d.qualname: d.head_line for d in extract(name, source.encode())}


def test_a_callable_says_where_its_interface_ends():
    python = (
        "def one(a):\n    return a\n\n\n"
        "def two(\n    a,\n    b,\n):\n"
        '    """Adds.\n\n    Twice.\n    """\n    return a + b\n\n\n'
        "class Box:\n    def get(self):\n        return 1\n"
    )
    assert _heads("m.py", python) == {"one": 1, "two": 12, "Box": 0, "Box.get": 17}
    go = "package m\n\nfunc Add(\n\ta int,\n) int {\n\treturn a\n}\n"
    assert _heads("m.go", go) == {"Add": 5}
    script = "export function add(a: number): number {\n  return a;\n}\nexport const LIMIT = 1;\n"
    assert _heads("m.ts", script) == {"add": 1, "LIMIT": 0}
    java = "class Box {\n  int get() {\n    return 1;\n  }\n}\n"
    assert _heads("Box.java", java) == {"Box": 0, "Box.get": 2}
