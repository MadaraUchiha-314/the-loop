"""The parser is a required dependency and parses each supported language (T13)."""

import pytest

from the_loop.walkthrough import parser

SAMPLES = {
    "a.py": (b"def f():\n    return 1\n", "module"),
    "a.ts": (b"export function f(): number { return 1 }\n", "program"),
    "a.tsx": (b"export const A = () => <div />\n", "program"),
    "a.js": (b"function f() { return 1 }\n", "program"),
    "A.java": (b"class A { int f() { return 1; } }\n", "program"),
    "a.go": (b"package a\nfunc F() int { return 1 }\n", "source_file"),
}


@pytest.mark.parametrize("path", sorted(SAMPLES))
def test_each_grammar_parses_without_errors(path):
    source, root = SAMPLES[path]
    language = parser.language_for(path)
    assert language is not None
    tree = parser.parse(source, language)
    assert tree.root_node.type == root
    assert not tree.root_node.has_error


def test_an_unsupported_file_has_no_grammar():
    assert parser.language_for("Dockerfile") is None
    assert parser.language_for("script.sh") is None


def test_malformed_code_still_parses():
    tree = parser.parse(b"def (:\n", "python")
    assert tree.root_node.has_error


def test_the_parser_is_a_required_dependency():
    """No extra: a plain install of the CLI must bring the parser (issue-568)."""
    from importlib.metadata import requires

    required = [r for r in requires("the-loopy-one") or [] if "extra ==" not in r]
    names = {r.split(">")[0].split("=")[0].split(";")[0].strip() for r in required}
    assert {
        "tree-sitter",
        "tree-sitter-python",
        "tree-sitter-typescript",
        "tree-sitter-javascript",
        "tree-sitter-java",
        "tree-sitter-go",
    } <= names
