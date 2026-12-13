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


@lru_cache(maxsize=None)
def _parser(language: str) -> Parser:
    if language == "python":
        import tree_sitter_python as grammar

        pointer = grammar.language()
    elif language == "typescript":
        import tree_sitter_typescript as grammar

        pointer = grammar.language_typescript()
    elif language == "tsx":
        import tree_sitter_typescript as grammar

        pointer = grammar.language_tsx()
    elif language == "javascript":
        import tree_sitter_javascript as grammar

        pointer = grammar.language()
    elif language == "java":
        import tree_sitter_java as grammar

        pointer = grammar.language()
    elif language == "go":
        import tree_sitter_go as grammar

        pointer = grammar.language()
    else:
        raise ValueError(f"no grammar for {language!r}")
    return Parser(Language(pointer))


def parse(source: bytes, language: str) -> Tree:
    """The syntax tree of ``source``. Never raises on malformed code."""
    return _parser(language).parse(source)
