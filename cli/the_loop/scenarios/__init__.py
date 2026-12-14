"""Extract Gherkin scenarios from integration tests (language-agnostic).

the-loop requires every integration test to carry a **Gherkin-syntax docstring**
(``Feature:`` / ``Scenario:`` / ``Given``-``When``-``Then``) describing the scenario
under test, optionally linked to a ``requirements.md`` via a ``Requirement:`` line and to
a failure-mode register row via a ``FailureMode:`` line. This module lets the harness (or a human) *query* those scenarios and present a tabular view
without running the tests — see ``the-loop scenarios``.

The extractor is intentionally text/line based rather than tied to one test framework, so
it works uniformly across Python docstrings, JS/TS block comments, Go comments, etc. — any
file where the Gherkin block appears near the test. Comment and docstring markers
(hash, slashes, stars, triple-quotes, C-style block comments) are stripped before matching.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional

# Gherkin keywords we recognise (case-insensitive, after marker stripping).
_FEATURE_RE = re.compile(r"(?i)^feature:\s*(.*)$")
_SCENARIO_RE = re.compile(r"(?i)^scenario(?:\s+outline)?:\s*(.*)$")
_REQUIREMENT_RE = re.compile(r"(?i)^requirement:\s*(.*)$")
_FAILURE_MODE_RE = re.compile(r"(?i)^failure\s*mode:\s*(.*)$")
_STEP_RE = re.compile(r"(?i)^(given|when|then|and|but)\b.*$")
_LINE_COMMENT_RE = re.compile(r"^(#+|//+)")
_BLOCK_OPENER_RE = re.compile(r'^(?:"""|\'\'\'|/\*+)')
_BLOCK_CLOSER_RE = re.compile(r'"""|\'\'\'|\*/')

# Default globs used when neither --glob nor testing.integrationTestGlobs is set.
DEFAULT_GLOBS: List[str] = [
    "**/tests/integration/**/*.py",
    "**/*_integration_test.py",
    "**/*.integration.test.ts",
    "**/*.integration.test.js",
    "**/integration/**/*_test.go",
]


@dataclass
class Scenario:
    """A single Gherkin scenario discovered in a test file."""

    feature: str
    scenario: str
    requirement: str
    failure_mode: str = ""
    steps: List[str] = field(default_factory=list)
    file: str = ""
    line: int = 0

    def as_dict(self) -> Dict[str, object]:
        return {
            "feature": self.feature,
            "scenario": self.scenario,
            "requirement": self.requirement,
            "failure_mode": self.failure_mode,
            "steps": list(self.steps),
            "file": self.file,
            "line": self.line,
        }


def _strip_markers(raw: str) -> str:
    """Remove leading/trailing comment & docstring markers from a line."""
    text = raw.strip()
    # Leading comment/docstring markers: # // * """ ''' /* plus surrounding quotes.
    text = re.sub(r'^\s*(?:#+|//+|\*+|/\*+|"""|\'\'\')\s*', "", text)
    # Trailing docstring/comment closers.
    text = re.sub(r'\s*(?:"""|\'\'\'|\*/)\s*$', "", text)
    return text.strip()


def _line_comment_prefix(raw: str) -> str:
    m = _LINE_COMMENT_RE.match(raw.strip())
    return m.group(1)[0] if m else ""


def _closes_block(raw: str, *, opens: bool = False) -> bool:
    """True when ``raw`` ends a docstring or block comment.

    ``opens`` marks the line a block may start on, whose leading opener is not a closer.
    """
    text = raw.strip()
    if opens:
        text = _BLOCK_OPENER_RE.sub("", text, count=1)
    return bool(_BLOCK_CLOSER_RE.search(text))


def extract_from_text(text: str, *, file: str = "") -> List[Scenario]:
    """Extract all scenarios from a file's ``text``.

    A ``Feature:`` sets the feature for every following scenario until the next
    ``Feature:``. A ``Requirement:`` seen before a ``Scenario:`` attaches to that
    scenario; one seen within a scenario's step block attaches to the open scenario.
    A ``FailureMode:`` (or ``Failure mode:``) attaches the same way.

    A scenario stays open only while its block does: a docstring or block comment ends at
    its closer, and a run of line comments ends at the first line that is not one.
    Text with no markers at all never closes a scenario this way.
    """
    scenarios: List[Scenario] = []
    current_feature = ""
    carry_requirement = ""
    carry_failure_mode = ""
    current: Optional[Scenario] = None
    comment_prefix = ""

    def close() -> None:
        nonlocal current
        if current is not None:
            scenarios.append(current)
            current = None

    for idx, raw in enumerate(text.splitlines(), start=1):
        if current is not None and comment_prefix:
            if _line_comment_prefix(raw) != comment_prefix:
                close()
        line = _strip_markers(raw)
        if not line:
            if current is not None and not comment_prefix and _closes_block(raw):
                close()
            continue

        m = _FEATURE_RE.match(line)
        if m:
            close()
            current_feature = m.group(1).strip()
            carry_requirement = ""
            carry_failure_mode = ""
            continue

        m = _SCENARIO_RE.match(line)
        if m:
            close()
            current = Scenario(
                feature=current_feature,
                scenario=m.group(1).strip(),
                requirement=carry_requirement,
                failure_mode=carry_failure_mode,
                file=file,
                line=idx,
            )
            carry_requirement = ""
            carry_failure_mode = ""
            comment_prefix = _line_comment_prefix(raw)
            if not comment_prefix and _closes_block(raw, opens=True):
                close()
            continue

        m = _REQUIREMENT_RE.match(line)
        if m:
            value = m.group(1).strip()
            if current is not None and not current.requirement:
                current.requirement = value
            else:
                carry_requirement = value
            continue

        m = _FAILURE_MODE_RE.match(line)
        if m:
            value = m.group(1).strip()
            if current is not None and not current.failure_mode:
                current.failure_mode = value
            else:
                carry_failure_mode = value
            continue

        if current is not None and _STEP_RE.match(line):
            current.steps.append(line)

        if current is not None and not comment_prefix and _closes_block(raw):
            close()

    close()
    return scenarios


def _iter_files(root: Path, globs: Iterable[str]) -> List[Path]:
    """Return the de-duplicated, sorted set of files matching any glob under ``root``."""
    seen: Dict[Path, None] = {}
    for pattern in globs:
        for path in sorted(root.glob(pattern)):
            if path.is_file():
                seen.setdefault(path.resolve(), None)
    return list(seen.keys())


def collect_scenarios(
    root: Path, globs: Iterable[str], *, display_root: Optional[Path] = None
) -> List[Scenario]:
    """Collect scenarios from every file matching ``globs`` under ``root``.

    ``display_root`` (defaults to ``root``) controls how file paths are reported —
    relative to it when possible, else the absolute path.
    """
    base = (display_root or root).resolve()
    results: List[Scenario] = []
    for path in _iter_files(root, globs):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        try:
            rel = str(path.relative_to(base))
        except ValueError:
            rel = str(path)
        results.extend(extract_from_text(text, file=rel))
    return results


__all__ = [
    "Scenario",
    "collect_scenarios",
    "extract_from_text",
    "DEFAULT_GLOBS",
]
