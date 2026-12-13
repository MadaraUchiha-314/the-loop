"""Pair the agent's notes with the model, and refuse what the model does not back.

The agent writes one file per pull request: the briefing, one explanation per
declaration, setting and test file, and structure for files the CLI cannot
extract. Everything in it is *checked against the model*: an explanation can
only attach to something the CLI found, and an agent-written entry can only
name a file and lines the diff contains (abuse cases 3 and 4).
"""

from __future__ import annotations

import posixpath
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .declarations import LOOSE_REASON, body_hash

__all__ = [
    "BRIEFING_ID",
    "NOTES_SCHEMA",
    "Refused",
    "check",
    "empty_notes",
    "needs_explanation",
    "required",
    "resolve_entries",
]

NOTES_SCHEMA = 1
BRIEFING_ID = "briefing"
_ENTRY_KINDS = (
    "function", "method", "class", "enum", "interface", "struct", "type", "constant", "section",
)  # fmt: skip
_TEXT_LIMIT = 4000


class Refused(ValueError):
    """The notes name something the change does not contain. No page is written."""


def empty_notes() -> Dict[str, Any]:
    return {
        "schema": NOTES_SCHEMA,
        "title": "",
        "delivers": "",
        "briefing": {},
        "explanations": {},
        "entries": [],
    }


def _safe_path(path: Any) -> str:
    if not isinstance(path, str) or not path:
        raise Refused("an entry has no path")
    if path.startswith(("/", "\\")) or (len(path) > 1 and path[1] == ":"):
        raise Refused(f"path is absolute: {path}")
    parts = path.replace("\\", "/").split("/")
    if ".." in parts or posixpath.normpath(path) != path:
        raise Refused(f"path leaves the repository: {path}")
    return path


def resolve_entries(
    model: Mapping[str, Any],
    notes: Mapping[str, Any],
    head_text: Mapping[str, Optional[str]],
) -> List[Dict[str, Any]]:
    """Agent-written model entries, each checked against the diff.

    ``head_text`` maps a path of the model's other changed files to its text at
    the head. A path that is not in that list was never read from git.
    """
    other = {o["path"]: o for o in model.get("otherFiles", [])}
    parsed = {m["path"] for m in model.get("modules", [])} | {
        t["path"] for t in model.get("tests", [])
    }
    taken = {t["id"] for t in model.get("tests", [])}
    spans: Dict[str, List[Tuple[str, int, int]]] = {}
    for module in model.get("modules", []):
        for item in list(module["declarations"]) + list(module["settings"]):
            taken.add(item["id"])
            if item.get("change") != "removed" and "startLine" in item:
                spans.setdefault(module["path"], []).append(
                    (item["qualname"], item["startLine"], item["endLine"])
                )
    seen = set()
    entries = []
    for raw in notes.get("entries") or []:
        if not isinstance(raw, dict):
            raise Refused("an entry is not an object")
        path = _safe_path(raw.get("path"))
        name = raw.get("name")
        kind = raw.get("kind")
        if not isinstance(name, str) or not name.strip():
            raise Refused(f"an entry of {path} has no name")
        if kind not in _ENTRY_KINDS:
            raise Refused(f"entry {name} of {path}: unknown kind {kind!r}")
        loose = other.get(path, {}).get("reason") == LOOSE_REASON
        if path in parsed and not loose:
            raise Refused(f"entry {name}: the CLI already extracts {path}")
        if path not in other:
            raise Refused(
                f"entry {name}: {path} is not a changed file of this pull request"
            )
        text = head_text.get(path)
        if text is None:
            raise Refused(f"entry {name}: {path} does not exist at the head")
        lines = text.splitlines()
        start, end = raw.get("startLine"), raw.get("endLine")
        if not (isinstance(start, int) and isinstance(end, int)) or isinstance(
            start, bool
        ):
            raise Refused(
                f"entry {name} of {path}: startLine and endLine must be numbers"
            )
        if start < 1 or end < start or end > len(lines):
            raise Refused(f"entry {name}: lines {start}-{end} are outside {path}")
        ranges = other[path].get("ranges") or []
        if not any(a <= end and start <= b for a, b in ranges):
            raise Refused(
                f"entry {name}: lines {start}-{end} of {path} are outside the diff"
            )
        entry_id = f"{path}::{name}::{kind}"
        if entry_id in taken:
            # With a card's own id the entry would replace that card and the
            # hash its explanation is checked against.
            raise Refused(f"entry {name}: {path} already has a card with this id")
        for qualname, first, last in spans.get(path, ()):
            if first <= end and start <= last:
                raise Refused(
                    f"entry {name}: lines {start}-{end} covers {qualname}, "
                    "which has its own card"
                )
        if entry_id in seen:
            raise Refused(f"entry {name} of {path} is written twice")
        seen.add(entry_id)
        body = lines[start - 1 : end]
        changed = set()
        for a, b in ranges:
            changed.update(range(a, b + 1))
        entries.append(
            {
                "id": entry_id,
                "name": name,
                "qualname": name,
                "kind": kind,
                "change": "added" if other[path]["change"] == "added" else "modified",
                "visibility": "internal"
                if raw.get("visibility") == "internal"
                else "public",
                "signature": str(raw.get("signature") or body[0] if body else "")[:240],
                "hash": body_hash("\n".join(body)),
                "startLine": start,
                "endLine": end,
                "body": [
                    ("+" if start + i in changed else " ") + line
                    for i, line in enumerate(body)
                ],
                "usedBy": [],
                "usedByMore": 0,
                "uses": [],
                "tests": [],
                "members": [],
                "agent": True,
                "path": path,
            }
        )
    entries.sort(key=lambda e: (e["path"], e["startLine"], e["id"]))
    return entries


def needs_explanation(decl: Mapping[str, Any]) -> bool:
    """Whether a declaration must be explained before the gate passes.

    An internal constant is shown with its value and needs no words: its
    signature already says everything, and an explanation for each one would
    spend output on restating it. The agent may still write one.
    """
    return not (decl["kind"] == "constant" and decl.get("visibility") == "internal")


def _words(note: Any) -> Tuple[Optional[str], Optional[str]]:
    """``(text, hash)`` of one explanation, each ``None`` when unusable."""
    if not isinstance(note, Mapping):
        return None, None
    text, item_hash = note.get("text"), note.get("hash")
    words = text.strip()[:_TEXT_LIMIT] if isinstance(text, str) else ""
    return (words or None), (item_hash if isinstance(item_hash, str) else None)


def required(model: Mapping[str, Any]) -> List[Tuple[str, str]]:
    """Every ``(id, hash)`` that needs an explanation, in page order."""
    wanted: List[Tuple[str, str]] = []
    for module in model.get("modules", []):
        for decl in module["declarations"]:
            if needs_explanation(decl):
                wanted.append((decl["id"], decl["hash"]))
        for setting in module["settings"]:
            wanted.append((setting["id"], setting["hash"]))
    for entry in model.get("agentEntries", []):
        wanted.append((entry["id"], entry["hash"]))
    for test in model.get("tests", []):
        wanted.append((test["id"], test["hash"]))
    return wanted


def check(model: Mapping[str, Any], notes: Mapping[str, Any]) -> Dict[str, Any]:
    """The state of every explanation: ``current``, ``stale`` or ``missing``.

    Raises :class:`Refused` when a note explains something the model lacks.
    Pure: reads only the two documents, so the gate can run it too.
    """
    if not isinstance(notes, Mapping):
        raise Refused("the notes file is not an object")
    explanations = notes.get("explanations") or {}
    if not isinstance(explanations, Mapping):
        raise Refused("explanations must be an object keyed by id")
    wanted = dict(required(model))
    optional = {
        decl["id"]: decl["hash"]
        for module in model.get("modules", [])
        for decl in module["declarations"]
        if not needs_explanation(decl)
    }
    unknown = sorted(k for k in explanations if k not in wanted and k not in optional)
    if unknown:
        # All of them at once: after a push that removes code, several
        # explanations lose their subject together.
        raise Refused(
            "explanation for something the change does not contain: "
            + ", ".join(unknown)
            + ". Remove it from the notes file"
        )
    status: Dict[str, str] = {}
    text: Dict[str, str] = {}
    for item_id, item_hash in wanted.items():
        words, noted = _words(explanations.get(item_id))
        if words is None:
            status[item_id] = "missing"
        elif noted != item_hash:
            status[item_id] = "stale"
        else:
            status[item_id] = "current"
            text[item_id] = words
    for item_id, item_hash in optional.items():
        words, noted = _words(explanations.get(item_id))
        status[item_id] = "optional"
        if words is not None and noted == item_hash:
            status[item_id] = "current"
            text[item_id] = words
    no_code = not wanted and not optional and not model.get("otherFiles")
    briefing = (
        notes.get("briefing") if isinstance(notes.get("briefing"), Mapping) else {}
    )
    card = briefing.get("card") if isinstance(briefing, Mapping) else None
    effort = briefing.get("effort") if isinstance(briefing, Mapping) else None
    score = effort.get("score") if isinstance(effort, Mapping) else None
    if not no_code:
        # The card and the score are what the pull request description shows,
        # so a briefing without either is not written yet.
        written = (
            isinstance(card, str)
            and bool(card.strip())
            and isinstance(score, int)
            and not isinstance(score, bool)
            and 1 <= score <= 5
        )
        status[BRIEFING_ID] = "current" if written else "missing"
    return {
        "status": status,
        "text": text,
        "missing": [k for k, v in status.items() if v == "missing"],
        "stale": [k for k, v in status.items() if v == "stale"],
        "noCode": no_code,
    }
