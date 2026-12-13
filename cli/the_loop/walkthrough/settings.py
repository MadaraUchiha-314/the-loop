"""Changed settings of a YAML, JSON or TOML file.

The base and the head are parsed as *data* and compared, so reordered keys and
changed comments give no setting. One setting is one changed section: a
top-level key, or one named item of a top-level list.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

import yaml

from .declarations import body_hash

try:  # Python 3.11+
    import tomllib as _toml
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    import tomli as _toml  # type: ignore[no-redef]

__all__ = ["MAX_VALUES", "ParseFailure", "diff_settings", "format_for", "listed_only"]

#: A section with more changed values keeps the first ones and a count.
MAX_VALUES = 50

_FORMATS = {".yaml": "yaml", ".yml": "yaml", ".json": "json", ".toml": "toml"}
_LOCK_NAMES = {
    "package-lock.json",
    "npm-shrinkwrap.json",
    "pnpm-lock.yaml",
    "composer.lock",
    "Pipfile.lock",
    "deno.lock",
}
_ITEM_KEYS = ("id", "name", "key", "slug")
_ORDER_SUFFIX = " (order)"
_FLAT_SECTION = "(top-level values)"
#: The one section of a file that was added or removed as a whole.
_WHOLE_FILE = "(whole file)"
_FLAT_KEYS = 8
#: The most values one data file may hold, aliases expanded.
_MAX_NODES = 500_000
_MISSING = object()


class ParseFailure(ValueError):
    """The file is not valid data in its format."""


def format_for(path: str) -> Optional[str]:
    return _FORMATS.get(os.path.splitext(path)[1].lower())


def listed_only(path: str) -> Optional[str]:
    """Why a changed file is listed without an explanation, or ``None``."""
    name = os.path.basename(path)
    if name in _LOCK_NAMES or name.endswith(".lock") or name in ("go.sum", "bun.lockb"):
        return "lock file"
    if name.endswith((".min.js", ".min.css", ".snap", ".model.json", ".map")):
        return "generated file"
    return None


def _load(source: bytes, fmt: str) -> Any:
    try:
        text = source.decode("utf-8")
        if fmt == "json":
            return json.loads(text) if text.strip() else None
        if fmt == "toml":
            return _toml.loads(text)
        budget = [_MAX_NODES]
        documents = [_plain_keys(d, budget) for d in yaml.safe_load_all(text)]
        if not documents:
            return None
        return documents[0] if len(documents) == 1 else documents
    except Exception as exc:  # noqa: BLE001 - every parser has its own error type
        reason = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        raise ParseFailure(reason) from None


def _item_key(items: List[Any]) -> Optional[str]:
    """The key that names every item of a list of mappings, if there is one."""
    if not items or not all(isinstance(i, dict) for i in items):
        return None
    for key in _ITEM_KEYS:
        values = [i.get(key) for i in items]
        if all(
            isinstance(v, (str, int)) and not isinstance(v, bool) for v in values
        ) and len(set(values)) == len(values):
            return key
    return None


def _sections(data: Any) -> Dict[str, Any]:
    """Split parsed data into named sections."""
    sections: Dict[str, Any] = {}
    if isinstance(data, dict):
        plain = {str(k): v for k, v in data.items() if not isinstance(v, (dict, list))}
        if len(plain) > _FLAT_KEYS:
            # A flat file of many plain values (a string catalogue): one section,
            # not one per key.
            sections[_FLAT_SECTION] = plain
            data = {k: v for k, v in data.items() if isinstance(v, (dict, list))}
        for key, value in data.items():
            name = str(key)
            item_key = _item_key(value) if isinstance(value, list) else None
            if item_key:
                for item in value:
                    sections[f"{name}[{item[item_key]}]"] = item
                sections.setdefault(name + _ORDER_SUFFIX, [i[item_key] for i in value])
            else:
                sections[name] = value
    elif isinstance(data, list):
        item_key = _item_key(data)
        if item_key:
            for item in data:
                sections[f"[{item[item_key]}]"] = item
        else:
            sections["(root)"] = data
    elif data is not None:
        sections["(root)"] = data
    return sections


def _joined(path: str, key: str) -> str:
    """The path of ``key`` under ``path``.

    A key that holds a dot or a bracket is written in brackets, so that the key
    ``a.b`` and the key ``b`` under ``a`` do not get one path.
    """
    if not key or any(c in key for c in ".[]"):
        return f"{path}[{json.dumps(key, ensure_ascii=False)}]"
    return f"{path}.{key}" if path else key


def _leaves(value: Any, path: str, out: Dict[str, Any]) -> None:
    if isinstance(value, dict) and value:
        for key in value:
            _leaves(value[key], _joined(path, str(key)), out)
    elif isinstance(value, list) and value:
        for i, item in enumerate(value):
            _leaves(item, f"{path}[{i}]", out)
    else:
        out[path] = value


def _shown(value: Any, quoted: bool) -> Optional[str]:
    """A value as the page shows it. Text is shown bare unless ``quoted``."""
    if value is _MISSING:
        return None
    if isinstance(value, str) and not quoted:
        return value
    if value is None or isinstance(value, (str, bool, int, float, dict, list)):
        return _canonical(value)
    return str(value)


def _values(old: Any, new: Any, section: str) -> List[Dict[str, Optional[str]]]:
    before: Dict[str, Any] = {}
    after: Dict[str, Any] = {}
    prefix = "" if section in (_FLAT_SECTION, _WHOLE_FILE) else section
    if section == _FLAT_SECTION:
        # A flat catalogue has plain values only, so its keys cannot collide
        # and are shown as written, dots included.
        before = dict(old) if old is not _MISSING else {}
        after = dict(new) if new is not _MISSING else {}
    else:
        if old is not _MISSING:
            _leaves(old, prefix, before)
        if new is not _MISSING:
            _leaves(new, prefix, after)
    changes = []
    for path in sorted(set(before) | set(after)):
        a, b = before.get(path, _MISSING), after.get(path, _MISSING)
        if (a is _MISSING) != (b is _MISSING) or (
            a is not _MISSING and _canonical(a) != _canonical(b)
        ):
            # `1` and `'1'` read the same: quote the text so the change shows.
            same = _shown(a, False) == _shown(b, False)
            changes.append(
                {"path": path, "old": _shown(a, same), "new": _shown(b, same)}
            )
    return changes


def _plain_keys(value: Any, budget: Optional[List[int]] = None) -> Any:
    """The same data with every mapping key as text.

    YAML reads the key ``on`` as a boolean and ``1`` as a number, so one mapping
    can hold keys of several types, which cannot be sorted or named in a path.

    The walk also counts values. A YAML alias names one value many times, so a
    few hundred bytes can stand for millions of values; past ``_MAX_NODES`` the
    file is refused instead of walked.
    """
    budget = [_MAX_NODES] if budget is None else budget
    budget[0] -= 1
    if budget[0] < 0:
        raise ParseFailure("too many values")
    if isinstance(value, dict):
        return {
            (k if isinstance(k, str) else json.dumps(k, default=str)): _plain_keys(
                v, budget
            )
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_plain_keys(v, budget) for v in value]
    if isinstance(value, (set, frozenset)):
        # A set has no order of its own, and Python's differs in every process.
        return sorted((_plain_keys(v, budget) for v in value), key=_canonical)
    return value


def _tagged(value: Any) -> Any:
    # A date, a time or bytes is not the text that prints the same.
    return {"!" + type(value).__name__: str(value)}


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=_tagged)


def diff_settings(
    path: str, base: Optional[bytes], head: Optional[bytes]
) -> List[Dict[str, Any]]:
    """The settings that differ between two versions of a configuration file.

    Raises :class:`ParseFailure` when either version does not parse.
    """
    fmt = format_for(path)
    if fmt is None:
        return []
    if base is None or head is None:
        # A new or a removed file is one thing to explain, not one per key.
        data = _load(head if head is not None else base, fmt)  # type: ignore[arg-type]
        old = {} if base is None else {_WHOLE_FILE: data}
        new = {} if head is None else {_WHOLE_FILE: data}
    else:
        old = _sections(_load(base, fmt))
        new = _sections(_load(head, fmt))
    settings = []
    for name in sorted(set(old) | set(new)):
        before = old.get(name, _MISSING)
        after = new.get(name, _MISSING)
        if name.endswith(_ORDER_SUFFIX):
            # A list's order is a change of its own only when the same items moved.
            if before is _MISSING or after is _MISSING:
                continue
            if sorted(map(str, before)) != sorted(map(str, after)):
                continue
        if before is not _MISSING and after is not _MISSING:
            if _canonical(before) == _canonical(after):
                continue
            change = "modified"
        else:
            change = "added" if before is _MISSING else "removed"
        values = _values(before, after, name)
        if not values:
            continue
        settings.append(
            {
                "id": f"{path}::{name}::setting",
                "name": name,
                "kind": "setting",
                "change": change,
                "visibility": "public",
                "hash": body_hash(_canonical([v for v in values])),
                "values": values[:MAX_VALUES],
                "moreValues": max(0, len(values) - MAX_VALUES),
            }
        )
    return settings
