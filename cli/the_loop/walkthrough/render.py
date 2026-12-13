"""Fill the one fixed template with the models and notes of a work item.

The template is the only source of markup. Everything else (source text, file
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
TEMPLATE_VERSION = 1
#: Above this the page leaves out bodies, largest first, and says so.
MAX_PAGE_BYTES = 4 * 1024 * 1024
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
    """Mask a body as one text, so a credential that spans lines is caught."""
    if not lines:
        return lines
    marks = [line[:1] for line in lines]
    joined = _mask("\n".join(line[1:] for line in lines))
    out = joined.split("\n")
    if len(out) != len(lines):
        return [(marks[0] if marks else " ") + line for line in out]
    return [mark + line for mark, line in zip(marks, out)]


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


def _data_body(module: Mapping[str, Any]) -> Optional[List[str]]:
    """The diff of a data file, with the secrets its keys name masked too."""
    body = _scrub_body(module.get("body"))
    if body is None:
        return None
    secrets = {
        _named_secret(str(row.get("path", "")), row.get(side))
        for setting in module.get("settings", [])
        for row in setting.get("values", [])
        for side in ("old", "new")
    } - {""}
    masked = []
    for line in body:
        for secret in sorted(secrets, key=len, reverse=True):
            line = line.replace(secret, _MASK)
        masked.append(_BARE_SECRET_RE.sub(r"\1" + _MASK, line))
    return masked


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
        item["body"] = _scrub_body(entry.get("body"))
    if entry.get("agent"):
        item["agent"] = True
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
            if entry["kind"] == "setting":
                item["body"] = _data_body(module)
            items[item["id"]] = item
            ids.append(item["id"])
        modules.append(
            {"path": module["path"], "change": module["change"], "items": ids}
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
            modules.append({"path": path, "change": "modified", "items": ids})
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
        tests.append(
            {
                "id": test["id"],
                "path": test["path"],
                "change": test["change"],
                "functions": functions[:60],
                "functionsMore": max(0, len(functions) - 60),
                "covers": test["covers"],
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


def _drop_bodies(data: Dict[str, Any], limit: int, size) -> None:
    bodies = [
        (sum(len(line) for line in item["body"]), tab_index, item_id)
        for tab_index, tab in enumerate(data["tabs"])
        for item_id, item in tab["items"].items()
        if item.get("body")
    ]
    bodies.sort(key=lambda b: (-b[0], b[1], b[2]))
    for _, tab_index, item_id in bodies:
        if size() <= limit:
            return
        item = data["tabs"][tab_index]["items"][item_id]
        item["body"] = None
        item["bodyDropped"] = True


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
        _drop_bodies(data, max_bytes, size)
    return shell.replace(_SLOT, embed(data))
