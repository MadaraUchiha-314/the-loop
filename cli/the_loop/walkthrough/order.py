"""The two orders of guided mode.

* **By module** (the default): a module comes before the modules it calls
  into, and its declarations stay in source order. The reader finishes one
  module before the next one starts.
* **By code flow**: each entry point (a changed declaration nothing else in
  the change uses) is followed down its calls, so the stops cross modules.
  Whatever no flow reaches comes next, and settings come last.
"""

from __future__ import annotations

from typing import Any, Dict, List, Set

__all__ = ["orders"]


def _edges(model: Dict[str, Any]) -> Dict[str, List[str]]:
    """Changed declaration -> the changed declarations it uses, in a fixed order."""
    out: Dict[str, List[str]] = {}
    for module in model["modules"]:
        for decl in module["declarations"]:
            out[decl["id"]] = [u["id"] for u in decl["uses"] if "id" in u]
    return out


def orders(model: Dict[str, Any]) -> Dict[str, List[str]]:
    edges = _edges(model)
    module_of = {
        d["id"]: m["path"] for m in model["modules"] for d in m["declarations"]
    }
    code = [m["path"] for m in model["modules"] if m["declarations"]]
    config = [m["path"] for m in model["modules"] if not m["declarations"]]

    # Module A depends on module B when a declaration of A uses one of B.
    calls: Dict[str, Set[str]] = {path: set() for path in code}
    for source, targets in edges.items():
        for target in targets:
            a, b = module_of[source], module_of.get(target)
            if b is not None and a != b:
                calls[a].add(b)
    by_module: List[str] = []
    remaining = set(code)
    while remaining:
        # A module nothing remaining calls into goes first; a cycle falls back
        # to the path order.
        free = sorted(
            p for p in remaining if not any(p in calls[q] for q in remaining if q != p)
        )
        chosen = free[0] if free else sorted(remaining)[0]
        by_module.append(chosen)
        remaining.discard(chosen)
    by_module += config

    # A flow is a chain of calls, so only functions and methods carry it; what a
    # class uses would start a flow at every class.
    callable_ids = {
        d["id"]
        for m in model["modules"]
        for d in m["declarations"]
        if d["kind"] in ("function", "method")
    }
    edges = {
        source: [t for t in targets if t in callable_ids]
        for source, targets in edges.items()
        if source in callable_ids
    }
    used: Set[str] = {t for targets in edges.values() for t in targets}
    in_source_order = [
        d["id"]
        for path in by_module
        for m in model["modules"]
        if m["path"] == path
        for d in m["declarations"]
    ]
    by_flow: List[str] = []
    seen: Set[str] = set()

    def follow(decl_id: str) -> None:
        stack = [decl_id]
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            by_flow.append(current)
            stack.extend(reversed(edges.get(current, [])))

    for decl_id in in_source_order:
        if decl_id not in used and edges.get(decl_id):
            follow(decl_id)
    for decl_id in in_source_order:
        follow(decl_id)
    for module in model["modules"]:
        by_flow += [s["id"] for s in module["settings"]]
    return {"byModule": by_module, "byFlow": by_flow}
