"""Which parts of a source line are a comment, a string, a keyword and so on.

The page colours a diff from these marks and tokenizes nothing itself. Code is
marked from its syntax tree, so a line in the middle of a docstring is known to
be a string even when the diff does not show where the string opens. Data files
have no grammar here and are marked line by line.

A line's marks are one flat list: start, length and class of each part, in
order and never overlapping. Starts and lengths count UTF-16 units, which is
how the page's script indexes a string.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from typing import Dict, Iterable, List, Optional, Sequence

from . import parser

__all__ = [
    "COMMENT",
    "FUNCTION",
    "KEY",
    "KEYWORD",
    "NUMBER",
    "STRING",
    "TYPE",
    "code_marks",
    "data_marks",
]

COMMENT, STRING, KEYWORD, NUMBER, FUNCTION, TYPE, KEY = 1, 2, 3, 4, 5, 6, 7

_STRINGS = frozenset(
    {
        "string",
        "template_string",
        "character_literal",
        "rune_literal",
        "text_block",
        "regex",
    }
)
_NUMBERS = frozenset({"number", "imaginary_literal"})
_WORD_CONSTANTS = frozenset(
    {"true", "false", "none", "null", "nil", "undefined", "this", "super", "iota"}
)
_TYPES = frozenset({"type_identifier", "primitive_type", "predefined_type"})
_NAMES = frozenset({"identifier", "property_identifier", "field_identifier"})


def _units(line: bytes, column: int) -> int:
    """A byte column of ``line`` as a count of UTF-16 units."""
    head = line[:column]
    if head.isascii():
        return len(head)
    return len(head.decode("utf-8", "replace").encode("utf-16-le")) // 2


def _class_of(node, source: bytes) -> Optional[int]:
    """The class of a node that is marked whole, or ``None`` to look inside it."""
    kind = node.type
    if node.is_named:
        if "comment" in kind:
            return COMMENT
        if kind in _STRINGS or kind.endswith("string_literal"):
            return STRING
    if node.child_count:
        return None
    if not node.is_named:
        word = source[node.start_byte : node.end_byte]
        return KEYWORD if word.isalpha() and word.isascii() else None
    if (
        kind in _NUMBERS
        or "integer" in kind
        or "float" in kind
        or kind == "int_literal"
    ):
        return NUMBER
    if kind in _WORD_CONSTANTS or kind.endswith("null_literal"):
        return KEYWORD
    if kind in _TYPES:
        return TYPE
    if kind in _NAMES and source[node.end_byte : node.end_byte + 1] == b"(":
        return FUNCTION
    return None


def code_marks(
    source: Optional[bytes], language: Optional[str], lines: Iterable[int]
) -> Dict[int, List[int]]:
    """The marks of the wanted lines (counted from 1) of a source file.

    Only the parts of the tree that reach a wanted line are walked, so the cost
    follows the size of the diff and not the size of the file.
    """
    wanted = sorted(set(lines))
    if not source or language is None or not wanted:
        return {}
    text = source.split(b"\n")
    wanted = [n for n in wanted if 1 <= n <= len(text)]
    marks: Dict[int, List[int]] = {n: [] for n in wanted}

    def reaches(first_row: int, last_row: int) -> bool:
        at = bisect_left(wanted, first_row + 1)
        return at < len(wanted) and wanted[at] <= last_row + 1

    def add(node, found: int) -> None:
        (first_row, first_col), (last_row, last_col) = node.start_point, node.end_point
        at = bisect_left(wanted, first_row + 1)
        while at < len(wanted) and wanted[at] <= last_row + 1:
            number = wanted[at]
            line = text[number - 1]
            start = first_col if number == first_row + 1 else 0
            end = last_col if number == last_row + 1 else len(line)
            if end > start:
                a, b = _units(line, start), _units(line, end)
                row = marks[number]
                if not row or a >= row[-3] + row[-2]:
                    row += [a, b - a, found]
            at += 1

    cursor = parser.parse(source, language).walk()
    while True:
        node = cursor.node
        down = False
        if node is not None and reaches(node.start_point[0], node.end_point[0]):
            found = _class_of(node, source)
            if found is not None:
                add(node, found)
            else:
                down = cursor.goto_first_child()
        if down:
            continue
        while not cursor.goto_next_sibling():
            if not cursor.goto_parent():
                return {n: row for n, row in marks.items() if row}


_DATA_TOKEN_RE = re.compile(
    r"""(?P<s>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')"""
    r"""|(?P<c>(?:^|(?<=\s))\#.*$)"""
    r"""|(?P<n>(?<![\w.+-])-?\d+(?:\.\d+)?(?![\w.-]))"""
    r"""|(?P<k>(?<![\w.-])(?:true|false|null|yes|no|on|off)(?![\w.-]))""",
    re.IGNORECASE,
)
_YAML_KEY_RE = re.compile(
    r"^(\s*(?:-\s+)*)([^\s#\"'\[\]{},&*!|>-][^:#]*?)(?=:(?:\s|$))"
)
_TOML_KEY_RE = re.compile(r"^(\s*)([A-Za-z0-9_.\-]+)(?=\s*=)")
_TOML_TABLE_RE = re.compile(r"^(\s*)(\[\[?[^\]#]*\]\]?)")
_CLASS_OF_GROUP = {"s": STRING, "c": COMMENT, "n": NUMBER, "k": KEYWORD}


def _data_line(line: str, fmt: str) -> List[int]:
    found: List[List[int]] = []
    at = 0
    key = None
    if fmt == "yaml":
        key = _YAML_KEY_RE.match(line)
    elif fmt == "toml":
        key = _TOML_TABLE_RE.match(line) or _TOML_KEY_RE.match(line)
    if key:
        found.append([key.start(2), key.end(2), KEY])
        at = key.end(2)
    for token in _DATA_TOKEN_RE.finditer(line, at):
        group = token.lastgroup or "s"
        if group == "c" and fmt == "json":
            continue
        found_class = _CLASS_OF_GROUP[group]
        if group == "s" and re.match(r"\s*:", line[token.end() :]):
            found_class = KEY
        found.append([token.start(), token.end(), found_class])
        if group == "c":
            break
    out: List[int] = []
    plain = line.isascii()
    for start, end, found_class in found:
        if not plain:
            start = len(line[:start].encode("utf-16-le")) // 2
            end = len(line[:end].encode("utf-16-le")) // 2
        out += [start, end - start, found_class]
    return out


def data_marks(lines: Sequence[str], fmt: Optional[str]) -> List[List[int]]:
    """The marks of each line of a YAML, JSON or TOML file, line by line."""
    if fmt not in ("yaml", "json", "toml"):
        return [[] for _ in lines]
    return [_data_line(line, fmt) for line in lines]
