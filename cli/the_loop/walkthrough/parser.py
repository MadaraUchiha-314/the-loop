"""The one parsing engine: tree-sitter, one grammar per supported language.

A grammar is loaded on first use and kept. Parsing reads bytes and builds a
syntax tree; nothing is imported or executed (abuse case 8).
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Optional

from tree_sitter import Language, Parser, Tree

__all__ = ["LANGUAGE_FAMILY", "language_for", "parse", "supported_extensions"]

#: File extension -> grammar name.
_EXTENSIONS = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".java": "java",
    ".go": "go",
}

#: Grammar name -> the family whose files can reference each other.
LANGUAGE_FAMILY = {
    "python": "python",
    "typescript": "script",
    "tsx": "script",
    "javascript": "script",
    "java": "java",
    "go": "go",
}


def supported_extensions(family: Optional[str] = None) -> tuple:
    """The extensions the extractor parses, optionally of one family only."""
    return tuple(
        sorted(
            ext
            for ext, lang in _EXTENSIONS.items()
            if family is None or LANGUAGE_FAMILY[lang] == family
        )
    )


def language_for(path: str) -> Optional[str]:
    """The grammar name for ``path``, or ``None`` when the CLI cannot parse it."""
    return _EXTENSIONS.get(os.path.splitext(path)[1].lower())


def _pointer(language: str) -> object:
    if language == "python":
        import tree_sitter_python

        return tree_sitter_python.language()
    if language in ("typescript", "tsx"):
        import tree_sitter_typescript

        if language == "tsx":
            return tree_sitter_typescript.language_tsx()
        return tree_sitter_typescript.language_typescript()
    if language == "javascript":
        import tree_sitter_javascript

        return tree_sitter_javascript.language()
    if language == "java":
        import tree_sitter_java

        return tree_sitter_java.language()
    if language == "go":
        import tree_sitter_go

        return tree_sitter_go.language()
    raise ValueError(f"no grammar for {language!r}")


@lru_cache(maxsize=None)
def _parser(language: str) -> Parser:
    return Parser(Language(_pointer(language)))


def parse(source: bytes, language: str) -> Tree:
    """The syntax tree of ``source``. Never raises on malformed code."""
    return _parser(language).parse(source)
