"""Fill the one fixed template with the models and notes of a work item.

The page has one stop per source file: the file's whole diff, with the
explanation of each changed declaration placed at the line it starts on. The
template is the only source of markup. Everything else (source text, file
names, signatures, explanations) reaches the page inside one embedded JSON
block, and the page's script writes each value as text (abuse case 1). Before
embedding, every sequence that could end the block or open a comment is
escaped (abuse case 2), and credential-shaped values are masked (abuse case 6).
"""

from __future__ import annotations

import json
import re
from importlib import resources
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .. import redact
from . import notes as notes_mod

__all__ = [
    "MAX_LINE_CHARS",
    "MAX_PAGE_BYTES",
    "TEMPLATE_VERSION",
    "TemplateRefused",
    "check_template",
    "embed",
    "load_template",
    "page_data",
    "render_page",
]

#: Bump when the template's structure changes: a page built from an older
#: template is then stale.
TEMPLATE_VERSION = 3
#: Above this the page leaves out diffs, test files first, and says so.
MAX_PAGE_BYTES = 4 * 1024 * 1024
#: A longer diff line (minified code, an embedded blob) is cut on the page.
MAX_LINE_CHARS = 2000
_SLOT = "__WALKTHROUGH_DATA__"
_VERSION_SLOT = "__TEMPLATE_VERSION__"
# An external address in the template: anything a browser would fetch. The
# SVG namespace is a name, not an address, and is the one allowed string.
_EXTERNAL_RE = re.compile(r"""(?:https?:)?//[A-Za-z0-9.-]+\.[A-Za-z]{2,}[^\s"'<>)]*""")
_ALLOWED = ("http://www.w3.org/2000/svg",)
_LOADERS_RE = re.compile(
    r"@import|\bfetch\s*\(|XMLHttpRequest|\bimport\s*\(|WebSocket|EventSource|sendBeacon"
)


class TemplateRefused(ValueError):
    """The template would load something from the network."""


def load_template() -> str:
    return (
        resources.files("the_loop.walkthrough")
        .joinpath("template.html")
        .read_text(encoding="utf-8")
    )


def check_template(template: str) -> None:
    """Refuse a template that references an external address or a loader."""
    for found in _EXTERNAL_RE.findall(template):
        if not any(found.startswith(a) or a.endswith(found) for a in _ALLOWED):
            raise TemplateRefused(
                f"the template references an external address: {found}"
            )
    loader = _LOADERS_RE.search(template)
    if loader:
        raise TemplateRefused(
            f"the template can load from the network: {loader.group(0)}"
        )
    if template.count(_SLOT) != 1:
        raise TemplateRefused("the template must have exactly one data slot")


def embed(data: Any) -> str:
    """``data`` as JSON that cannot end its ``<script>`` block or open a comment."""
    text = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return (
        text.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\ufffd", "\\ufffd")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


def _mask(text: str) -> str:
    """Mask what is a credential by its form, and nothing from the environment.

    The page is built on one machine and compared on another. A value masked
    only because a variable of this process holds it would differ there, and no
    rebuild could make the two match.
    """
    return redact.scrub_credentials(text, env={})


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return _mask(value)
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()}
    return value


def _scrub_body(lines: Optional[List[str]]) -> Optional[List[str]]:
    """Mask a body as one text, so a credential that spans lines is caught.

    The result has a line for every line that came in, so every line keeps
    its mark and its line number.
    """
    if not lines:
        return lines
    plain = [line[1:] for line in lines]
    masked = _mask("\n".join(plain)).split("\n")
    if len(masked) != len(plain):
        head = 0
        while head < len(masked) and masked[head] == plain[head]:
            head += 1
        tail = 0
        while tail < len(masked) - head and masked[-1 - tail] == plain[-1 - tail]:
            tail += 1
        # Between the first and the last masked line nothing can be matched
        # to its own line any more, so all of it is masked.
        room = len(plain) - head - tail
        masked = plain[:head] + [_MASK] * room + plain[len(plain) - tail :]
    return [line[:1] + text for line, text in zip(lines, masked)]


def _scrub_hunks(
    hunks: Optional[Sequence[Mapping[str, Any]]],
    secrets: Sequence[str] = (),
    named: bool = False,
) -> List[Dict[str, Any]]:
    """A file's diff with credentials masked.

    A hunk is masked as one text, so a credential that spans lines is caught.
    ``secrets`` are values a setting's key names as secret; ``named`` also
    masks a value written bare after such a key. A line that was changed loses
    its colour marks: they no longer point at the right places.
    """
    out: List[Dict[str, Any]] = []
    for hunk in hunks or []:
        lines = hunk["lines"]
        masked = _scrub_body(list(lines)) or []
        marks = []
        for at, line in enumerate(masked):
            for secret in secrets:
                line = line.replace(secret, _MASK)
            if named:
                line = line[:1] + _BARE_SECRET_RE.sub(r"\1" + _MASK, line[1:])
            row = hunk["marks"][at] if at < len(hunk["marks"]) else []
            row = list(row) if line == lines[at] else []
            # Cut only after masking: a credential cut in two has no form left.
            if len(line) > MAX_LINE_CHARS + 1:
                line = line[: MAX_LINE_CHARS + 1] + "…"
                row = [
                    n
                    for i in range(0, len(row), 3)
                    if row[i] + row[i + 1] <= MAX_LINE_CHARS
                    for n in row[i : i + 3]
                ]
            masked[at] = line
            marks.append(row)
        out.append(
            {
                "oldStart": hunk["oldStart"],
                "newStart": hunk["newStart"],
                "lines": masked,
                "marks": marks,
            }
        )
    return out


_KEY_WORD_RE = re.compile(r"[A-Za-z_][\w-]*")
_MASK = "<redacted:token>"
# A value its key names as a secret, written without quotes as YAML allows.
_BARE_SECRET_RE = re.compile(
    r"(?i)((?:pass(?:word|wd)?|secret|token|api[_-]?key|access[_-]?key|private[_-]?key)"
    r"[\w-]*[\"']?\s*[:=]\s*)(?=[^\s\"',]*[0-9])(?=[^\s\"',]*[A-Za-z])([^\s\"',<]{16,})"
)


def _named_secret(path: str, text: Any) -> str:
    """The bare value when a key on its path names it as a secret, else ``""``.

    Some credentials have no form of their own: only the key beside them
    (``password``, ``api_key``) says what they are. A setting row holds the
    keys in its path and the value apart, so they are put together for the
    check. Every key of the path counts, so ``password.value`` is covered.
    """
    if not isinstance(text, str):
        return ""
    bare = text.strip("\"'")
    for key in _KEY_WORD_RE.findall(path):
        probe = f'{key}: "{bare}"'
        if _mask(probe) != probe:
            return bare
    return ""


def _masked_value(value: Mapping[str, Any]) -> Dict[str, Any]:
    """One row of a setting, with a value its key names as a secret masked."""
    row = dict(value)
    for side in ("old", "new"):
        if _named_secret(str(row.get("path", "")), row.get(side)):
            row[side] = _MASK
    return row


def _module_diff(module: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The diff of a module; in a data file the secrets its keys name are masked too."""
    if module.get("declarations"):
        return _scrub_hunks(module.get("diff"))
    secrets = {
        _named_secret(str(row.get("path", "")), row.get(side))
        for setting in module.get("settings", [])
        for row in setting.get("values", [])
        for side in ("old", "new")
    } - {""}
    return _scrub_hunks(
        module.get("diff"), sorted(secrets, key=len, reverse=True), named=True
    )


def _counts(hunks: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    lines = [line for hunk in hunks for line in hunk["lines"]]
    return {
        "adds": sum(1 for line in lines if line[:1] == "+"),
        "dels": sum(1 for line in lines if line[:1] == "-"),
    }


def _item(
    entry: Mapping[str, Any], path: str, checked: Mapping[str, Any]
) -> Dict[str, Any]:
    item_id = entry["id"]
    item: Dict[str, Any] = {
        "id": item_id,
        "name": entry["name"],
        "qualname": entry.get("qualname", entry["name"]),
        "kind": entry["kind"],
        "vis": entry.get("visibility", "public"),
        "change": entry["change"],
        "file": path,
        "status": checked["status"].get(item_id, "missing"),
        "why": checked["text"].get(item_id),
    }
    if entry["kind"] == "setting":
        item["values"] = [_masked_value(v) for v in entry["values"]]
        item["moreValues"] = entry.get("moreValues", 0)
    else:
        item["sig"] = entry.get("signature", "")
        for key in ("usedBy", "usedByMore", "uses", "tests", "testsMore", "members"):
            if entry.get(key):
                item[key] = entry[key]
        # Where the note goes in the file's diff: a removed declaration has
        # lines only in the old file.
        item["start"] = entry.get("startLine", 0)
        item["end"] = entry.get("endLine", 0)
        if entry.get("headLine"):
            item["head"] = entry["headLine"]
        item["side"] = "old" if entry["change"] == "removed" else "new"
    if entry.get("agent"):
        item["agent"] = True
        # The file may have no module of its own, and then no diff to sit in.
        item["body"] = _scrub_body(entry.get("body"))
    return item


def _tab(source: Mapping[str, Any]) -> Dict[str, Any]:
    model, notes = source["model"], source["notes"]
    checked = notes_mod.check(model, notes)
    items: Dict[str, Any] = {}
    modules = []
    agent_by_path: Dict[str, List[Mapping[str, Any]]] = {}
    for entry in model.get("agentEntries", []):
        agent_by_path.setdefault(entry["path"], []).append(entry)
    for module in model["modules"]:
        ids = []
        for entry in list(module["declarations"]) + list(module["settings"]):
            item = _item(entry, module["path"], checked)
            items[item["id"]] = item
            ids.append(item["id"])
        diff = _module_diff(module)
        modules.append(
            {
                "path": module["path"],
                "change": module["change"],
                "language": module.get("language") or "",
                "data": not module["declarations"],
                "items": ids,
                "diff": diff,
                "more": module.get("diffMore", 0),
                **_counts(diff),
            }
        )
    by_path = {m["path"]: m for m in modules}
    for path in sorted(agent_by_path):
        ids = []
        for entry in agent_by_path[path]:
            items[entry["id"]] = _item(entry, path, checked)
            ids.append(entry["id"])
        if path in by_path:
            # The file has cards of its own: one file is one module on the page.
            by_path[path]["items"].extend(ids)
        else:
            modules.append(
                {
                    "path": path,
                    "change": "modified",
                    "language": "",
                    "data": False,
                    "items": ids,
                    "diff": None,
                    "more": 0,
                    "adds": 0,
                    "dels": 0,
                }
            )
    order = dict(model.get("order") or {"byModule": [], "byFlow": []})
    order["byModule"] = list(order["byModule"]) + [
        p for p in sorted(agent_by_path) if p not in order["byModule"]
    ]
    order["byFlow"] = list(order["byFlow"]) + [
        e["id"] for p in sorted(agent_by_path) for e in agent_by_path[p]
    ]
    tests = []
    for test in model["tests"]:
        functions = test["functions"]
        diff = _scrub_hunks(test.get("diff"))
        tests.append(
            {
                "id": test["id"],
                "path": test["path"],
                "change": test["change"],
                "functions": functions[:60],
                "functionsMore": max(0, len(functions) - 60),
                "covers": test["covers"],
                "diff": diff,
                "more": test.get("diffMore", 0),
                **_counts(diff),
                "status": checked["status"].get(test["id"], "missing"),
                "why": checked["text"].get(test["id"]),
            }
        )
    explained = set(agent_by_path)
    other = [
        {"path": o["path"], "change": o["change"], "reason": o["reason"]}
        for o in model["otherFiles"]
        if o["path"] not in explained
    ]
    briefing = None
    raw: Mapping[str, Any] = {}
    if isinstance(notes.get("briefing"), Mapping):
        raw = notes["briefing"]
    if isinstance(raw.get("card"), str) and raw["card"].strip():
        effort: Mapping[str, Any] = {}
        if isinstance(raw.get("effort"), Mapping):
            effort = raw["effort"]
        score = effort.get("score")
        briefing = {
            "card": raw["card"].strip(),
            "effort": f"{score} / 5" if isinstance(score, int) else "not scored",
            "effortWhy": str(effort.get("reason") or ""),
            "decisions": [str(x) for x in raw.get("decisions") or []],
            "evidence": [str(x) for x in raw.get("evidence") or []],
            "questions": [str(x) for x in raw.get("questions") or []],
        }
    digest = model["codeDigest"].split(":", 1)[-1]
    return {
        "key": source["key"],
        "label": source["label"],
        "title": str(notes.get("title") or ""),
        "delivers": str(notes.get("delivers") or ""),
        "state": source.get("state", ""),
        "built": f"{source['label']} — built from code digest sha256:{digest[:8]}…{digest[-4:]}",
        "briefing": briefing,
        "modules": modules,
        "items": items,
        "tests": tests,
        "otherFiles": other,
        "order": order,
        "counts": {"missing": len(checked["missing"]), "stale": len(checked["stale"])},
    }


def _cross(tabs: Sequence[Mapping[str, Any]]) -> List[Dict[str, str]]:
    """Uses that cross from one pull request into another, matched by name and file."""
    owner: Dict[tuple, str] = {}
    for tab in tabs:
        for item in tab["items"].values():
            if item["kind"] != "setting":
                owner[(item["file"], item["qualname"])] = tab["label"]
    found = set()
    for tab in tabs:
        for item in tab["items"].values():
            for use in item.get("uses") or []:
                target = owner.get((use.get("file"), use.get("name")))
                if target and target != tab["label"]:
                    found.add(
                        (
                            f"{tab['label']} {item['qualname']}",
                            f"{target} {use['name']}",
                        )
                    )
    return [{"from": a, "to": b} for a, b in sorted(found)]


def _has_code(source: Mapping[str, Any]) -> bool:
    model = source["model"]
    return bool(model["modules"] or model["tests"] or model["otherFiles"])


def page_data(work_item: str, sources: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """The data block of the page. A pull request with no code change gets no tab."""
    tabs = [_tab(s) for s in sources if _has_code(s)]
    title = f"Code walkthrough — {work_item}" if work_item else "Code walkthrough"
    return {
        "title": title,
        "subtitle": f"{len(tabs)} pull request(s) with code changes",
        "tabs": tabs,
        "cross": _cross(tabs),
    }


def _drop_diffs(data: Dict[str, Any], limit: int, size) -> None:
    """Leave out diffs until the page fits: test files first, then the largest."""
    found = []
    for tab in data["tabs"]:
        for rank, group in enumerate((tab["tests"], tab["modules"])):
            for record in group:
                if record.get("diff"):
                    weight = sum(len(x) for h in record["diff"] for x in h["lines"])
                    found.append((rank, -weight, record["path"], record))
    found.sort(key=lambda f: f[:3])
    for _, _, _, record in found:
        if size() <= limit:
            return
        record["diff"] = None
        record["diffDropped"] = True


def render_page(
    work_item: str,
    sources: Sequence[Mapping[str, Any]],
    *,
    template: Optional[str] = None,
    max_bytes: int = MAX_PAGE_BYTES,
) -> str:
    """The page for a work item: one tab per pull request that changes code.

    Each source is ``{"key", "label", "state", "model", "notes"}``. Raises
    :class:`TemplateRefused` or :class:`notes.Refused`; writes nothing.
    """
    template = load_template() if template is None else template
    check_template(template)
    data = _scrub(page_data(work_item, sources))
    shell = template.replace(_VERSION_SLOT, str(TEMPLATE_VERSION))

    def size() -> int:
        return len(shell.encode("utf-8")) + len(embed(data).encode("utf-8"))

    if size() > max_bytes:
        _drop_diffs(data, max_bytes, size)
    return shell.replace(_SLOT, embed(data))
