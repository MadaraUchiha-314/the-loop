"""Declarations of one version of one file.

A *declaration* is anything a reviewer names when they talk about a change: a
function, a method, a class, an enum, an interface, a struct, a type alias or
a module-level constant. Each language has its own walk over the syntax tree;
all of them yield the same :class:`Declaration`.

Only declarations a reader can address are listed: the top level of the file
and the members of a class. A function nested in another function belongs to
its parent's text.
"""

from __future__ import annotations

import bisect
import hashlib
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Set

from tree_sitter import Node

from . import parser

__all__ = [
    "CALLABLE_KINDS",
    "CONTAINER_KINDS",
    "Declaration",
    "body_hash",
    "declaration_at",
    "extract",
    "LOOSE_REASON",
    "loose_statements",
]

CALLABLE_KINDS = ("function", "method")
CONTAINER_KINDS = ("class", "enum", "interface", "struct")

_SIGNATURE_LIMIT = 240
_SPACE_RE = re.compile(r"\s+")
_PY_ENUM_RE = re.compile(r"\b(?:Int|Str|Reprlib)?(?:Enum|Flag|IntFlag)\b")


def body_hash(text: str) -> str:
    """The hash that ties an explanation to the exact text it explains."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class Declaration:
    """One declaration of one file version."""

    path: str
    language: str
    kind: str
    name: str
    qualname: str
    signature: str
    text: str
    visibility: str  # "public" | "internal"
    start_line: int  # 1-based, inclusive
    end_line: int
    # The last line of a callable's interface: its header and, in Python, its
    # docstring. 0 for a declaration that has no body to tell apart.
    head_line: int
    start_byte: int
    end_byte: int
    ordinal: int = 1  # 2, 3… for a second declaration of the same name and kind

    @property
    def id(self) -> str:
        suffix = f"~{self.ordinal}" if self.ordinal > 1 else ""
        return f"{self.path}::{self.qualname}{suffix}::{self.kind}"

    @property
    def hash(self) -> str:
        return body_hash(self.text)


class _Collector:
    def __init__(self, path: str, language: str, source: bytes):
        self.path = path
        self.language = language
        self.source = source
        self.items: List[Declaration] = []
        self._seen: Dict[tuple, int] = {}

    def text(self, node: Node) -> str:
        return self.source[node.start_byte : node.end_byte].decode("utf-8", "replace")

    def add(
        self,
        node: Node,
        kind: str,
        name: str,
        prefix: str,
        public: bool,
        body: Optional[Node] = None,
    ) -> None:
        qualname = f"{prefix}.{name}" if prefix else name
        key = (qualname, kind)
        self._seen[key] = self._seen.get(key, 0) + 1
        text = self.text(node)
        head_line = 0
        if body is not None and body.start_byte > node.start_byte:
            # A comment between the header and the body is not the signature.
            end = min(
                [body.start_byte]
                + [
                    child.start_byte
                    for child in node.children
                    if child.type.endswith("comment")
                    and child.start_byte < body.start_byte
                ]
            )
            head = self.source[node.start_byte : end].decode("utf-8", "replace")
            if kind in ("function", "method"):
                head_line = node.start_point[0] + 1 + head.rstrip().count("\n")
                first = body.named_children[0] if body.named_children else None
                if (
                    self.language == "python"
                    and first is not None
                    and first.type == "expression_statement"
                    and first.named_children
                    and first.named_children[0].type == "string"
                ):
                    head_line = first.end_point[0] + 1
        else:
            head = text.split("\n", 1)[0]
        signature = _SPACE_RE.sub(" ", head).strip().rstrip("{:").rstrip()
        if len(signature) > _SIGNATURE_LIMIT:
            signature = signature[: _SIGNATURE_LIMIT - 1] + "…"
        self.items.append(
            Declaration(
                path=self.path,
                language=self.language,
                kind=kind,
                name=name,
                qualname=qualname,
                signature=signature,
                text=text,
                visibility="public" if public else "internal",
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                head_line=head_line,
                start_byte=node.start_byte,
                end_byte=node.end_byte,
                ordinal=self._seen[key],
            )
        )


def _field_text(c: _Collector, node: Node, field: str) -> Optional[str]:
    child = node.child_by_field_name(field)
    return c.text(child) if child is not None else None


# --------------------------------------------------------------------- python


def _py_exports(c: _Collector, root: Node) -> Optional[Set[str]]:
    for stmt in root.named_children:
        if stmt.type != "expression_statement" or not stmt.named_children:
            continue
        assign = stmt.named_children[0]
        if assign.type != "assignment":
            continue
        left = assign.child_by_field_name("left")
        right = assign.child_by_field_name("right")
        if left is None or right is None or c.text(left) != "__all__":
            continue
        return set(re.findall(r"""["']([A-Za-z_][\w]*)["']""", c.text(right)))
    return None


def _py_public(name: str) -> bool:
    return not name.startswith("_") or (name.startswith("__") and name.endswith("__"))


def _python(c: _Collector, root: Node) -> None:
    exports = _py_exports(c, root)

    def visit(block: Node, prefix: str, parent_public: bool, in_class: bool) -> None:
        for child in block.named_children:
            node = child
            if child.type == "decorated_definition":
                node = child.child_by_field_name("definition") or child
            name = _field_text(c, node, "name")
            if node.type == "function_definition" and name:
                public = parent_public and _py_public(name)
                if not in_class and exports is not None:
                    public = name in exports
                c.add(
                    child,
                    "method" if in_class else "function",
                    name,
                    prefix,
                    public,
                    node.child_by_field_name("body"),
                )
            elif node.type == "class_definition" and name:
                bases = _field_text(c, node, "superclasses") or ""
                public = parent_public and _py_public(name)
                if not in_class and exports is not None:
                    public = name in exports
                body = node.child_by_field_name("body")
                kind = "enum" if _PY_ENUM_RE.search(bases) else "class"
                c.add(child, kind, name, prefix, public, body)
                if body is not None:
                    visit(body, f"{prefix}.{name}" if prefix else name, public, True)
            elif node.type == "type_alias_statement" and not in_class:
                alias = node.named_children[0] if node.named_children else None
                if alias is not None:
                    alias_name = c.text(alias).split("[", 1)[0].strip()
                    public = _py_public(alias_name)
                    if exports is not None:
                        public = alias_name in exports
                    c.add(child, "type", alias_name, prefix, public)
            elif node.type == "expression_statement" and not in_class:
                if not node.named_children:
                    continue
                assign = node.named_children[0]
                if assign.type != "assignment":
                    continue
                left = assign.child_by_field_name("left")
                if left is None or left.type != "identifier":
                    continue
                const = c.text(left)
                if const == "__all__":
                    continue
                public = _py_public(const)
                if exports is not None:
                    public = const in exports
                c.add(child, "constant", const, prefix, public)

    visit(root, "", True, False)


# ------------------------------------------------------ typescript, javascript

_SCRIPT_FUNCTION_VALUES = ("arrow_function", "function_expression", "function")


def _script(c: _Collector, root: Node) -> None:
    named_exports: Set[str] = set()
    for child in root.named_children:
        if child.type == "export_statement" and (
            child.child_by_field_name("declaration") is None
        ):
            for clause in child.named_children:
                if clause.type == "export_clause":
                    for spec in clause.named_children:
                        name = _field_text(c, spec, "name")
                        if name:
                            named_exports.add(name)

    def members(body: Node, prefix: str, parent_public: bool) -> None:
        for member in body.named_children:
            name_node = member.child_by_field_name("name")
            if name_node is None:
                continue
            name = c.text(name_node)
            head = c.text(member).lstrip()
            private = name.startswith("#") or head.startswith(("private", "protected"))
            if member.type == "method_definition":
                c.add(
                    member,
                    "method",
                    name,
                    prefix,
                    parent_public and not private,
                    member.child_by_field_name("body"),
                )
            elif member.type in ("public_field_definition", "field_definition"):
                value = member.child_by_field_name("value")
                if value is not None and value.type in _SCRIPT_FUNCTION_VALUES:
                    c.add(
                        member,
                        "method",
                        name,
                        prefix,
                        parent_public and not private,
                        value.child_by_field_name("body"),
                    )

    def declare(node: Node, outer: Node, exported: bool) -> None:
        kind = {
            "function_declaration": "function",
            "generator_function_declaration": "function",
            "class_declaration": "class",
            "abstract_class_declaration": "class",
            "interface_declaration": "interface",
            "type_alias_declaration": "type",
            "enum_declaration": "enum",
        }.get(node.type)
        if kind:
            name = _field_text(c, node, "name") or "default"
            public = exported or name in named_exports
            body = node.child_by_field_name("body")
            c.add(outer, kind, name, "", public, body)
            if kind == "class" and body is not None:
                members(body, name, public)
            return
        if node.type in ("lexical_declaration", "variable_declaration"):
            declarators = [
                n for n in node.named_children if n.type == "variable_declarator"
            ]
            for declarator in declarators:
                name_node = declarator.child_by_field_name("name")
                if name_node is None or name_node.type != "identifier":
                    continue
                name = c.text(name_node)
                value = declarator.child_by_field_name("value")
                public = exported or name in named_exports
                text_node = outer if len(declarators) == 1 else declarator
                if value is not None and value.type in _SCRIPT_FUNCTION_VALUES:
                    c.add(
                        text_node,
                        "function",
                        name,
                        "",
                        public,
                        value.child_by_field_name("body"),
                    )
                else:
                    c.add(text_node, "constant", name, "", public)
            return
        if node.type in _SCRIPT_FUNCTION_VALUES or node.type == "class":
            # `export default function () {}` and `export default class {}`
            name = _field_text(c, node, "name") or "default"
            kind = "class" if node.type == "class" else "function"
            body = node.child_by_field_name("body")
            c.add(outer, kind, name, "", True, body)
            if kind == "class" and body is not None:
                members(body, name, True)

    for child in root.named_children:
        if child.type == "export_statement":
            inner = child.child_by_field_name(
                "declaration"
            ) or child.child_by_field_name("value")
            if inner is not None:
                declare(inner, child, True)
        else:
            declare(child, child, False)


# ----------------------------------------------------------------------- java

_JAVA_TYPES = {
    "class_declaration": "class",
    "record_declaration": "class",
    "interface_declaration": "interface",
    "annotation_type_declaration": "interface",
    "enum_declaration": "enum",
}


def _java(c: _Collector, root: Node) -> None:
    def modifiers(node: Node) -> Set[str]:
        for child in node.children:
            if child.type == "modifiers":
                return set(re.findall(r"[a-z]+", c.text(child)))
        return set()

    def visit(
        block: Node, prefix: str, parent_public: bool, in_interface: bool
    ) -> None:
        for node in block.named_children:
            if node.type == "enum_body_declarations":
                visit(node, prefix, parent_public, in_interface)
                continue
            mods = modifiers(node)
            if in_interface:
                public = parent_public and "private" not in mods
            else:
                public = parent_public and "public" in mods
            name = _field_text(c, node, "name")
            body = node.child_by_field_name("body")
            if node.type in _JAVA_TYPES and name:
                kind = _JAVA_TYPES[node.type]
                c.add(node, kind, name, prefix, public, body)
                if body is not None:
                    visit(
                        body,
                        f"{prefix}.{name}" if prefix else name,
                        public,
                        kind == "interface",
                    )
            elif (
                node.type in ("method_declaration", "constructor_declaration") and name
            ):
                c.add(node, "method", name, prefix, public, body)
            elif node.type == "field_declaration" and (
                in_interface or {"static", "final"} <= mods
            ):
                for declarator in node.named_children:
                    if declarator.type == "variable_declarator":
                        const = _field_text(c, declarator, "name")
                        if const:
                            c.add(node, "constant", const, prefix, public)
            elif node.type == "constant_declaration":
                for declarator in node.named_children:
                    if declarator.type == "variable_declarator":
                        const = _field_text(c, declarator, "name")
                        if const:
                            c.add(node, "constant", const, prefix, public)

    visit(root, "", True, False)


# ------------------------------------------------------------------------- go


def _go_public(name: str) -> bool:
    return name[:1].isupper()


def _go_receiver(c: _Collector, node: Node) -> str:
    receiver = node.child_by_field_name("receiver")
    if receiver is None:
        return ""
    found = re.search(
        r"\*?\s*([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*\)\s*$", c.text(receiver)
    )
    return found.group(1) if found else ""


def _go(c: _Collector, root: Node) -> None:
    for node in root.named_children:
        if node.type == "function_declaration":
            name = _field_text(c, node, "name")
            if name:
                c.add(
                    node,
                    "function",
                    name,
                    "",
                    _go_public(name),
                    node.child_by_field_name("body"),
                )
        elif node.type == "method_declaration":
            name = _field_text(c, node, "name")
            receiver = _go_receiver(c, node)
            if name:
                public = _go_public(name) and (not receiver or _go_public(receiver))
                c.add(
                    node,
                    "method",
                    name,
                    receiver,
                    public,
                    node.child_by_field_name("body"),
                )
        elif node.type == "type_declaration":
            specs = [
                n for n in node.named_children if n.type in ("type_spec", "type_alias")
            ]
            for spec in specs:
                name = _field_text(c, spec, "name")
                if not name:
                    continue
                shape = spec.child_by_field_name("type")
                kind = "type"
                if spec.type == "type_spec" and shape is not None:
                    kind = {"struct_type": "struct", "interface_type": "interface"}.get(
                        shape.type, "type"
                    )
                body = shape if kind != "type" else None
                if body is not None:
                    for part in body.children:
                        if part.type in ("field_declaration_list", "{"):
                            body = part
                            break
                c.add(
                    node if len(specs) == 1 else spec,
                    kind,
                    name,
                    "",
                    _go_public(name),
                    body,
                )
        elif node.type in ("const_declaration", "var_declaration"):
            specs = []
            stack = list(node.named_children)
            while stack:
                item = stack.pop(0)
                if item.type in ("const_spec", "var_spec"):
                    specs.append(item)
                elif item.type in ("var_spec_list", "const_spec_list"):
                    stack = list(item.named_children) + stack
            for spec in specs:
                names = [n for n in spec.children_by_field_name("name")]
                for name_node in names:
                    name = c.text(name_node)
                    if name == "_":
                        continue
                    whole = len(specs) == 1 and len(names) == 1
                    c.add(
                        node if whole else spec, "constant", name, "", _go_public(name)
                    )


_WALKS: Dict[str, Callable[[_Collector, Node], None]] = {
    "python": _python,
    "typescript": _script,
    "tsx": _script,
    "javascript": _script,
    "java": _java,
    "go": _go,
}


def extract(
    path: str, source: bytes, language: Optional[str] = None
) -> List[Declaration]:
    """Every declaration of ``source``, in source order. Empty when unparsable."""
    language = language or parser.language_for(path)
    if language is None:
        return []
    collector = _Collector(path, language, source)
    _WALKS[language](collector, parser.parse(source, language).root_node)
    collector.items.sort(key=lambda d: (d.start_byte, -d.end_byte))
    return collector.items


#: Why a parsed file is also listed: it changed code that is in no declaration.
LOOSE_REASON = "code changed outside any declaration"
_EXPORT_LIST_RE = re.compile(rb"__all__\s*(?::[^=\n]*)?\+?=")


def loose_statements(
    source: bytes, language: str, declarations: Sequence[Declaration]
) -> List[tuple]:
    """Line ranges of the top-level statements that belong to no declaration.

    A call at module level, a guarded block, a declaration nested under a
    condition: code the walks above give no card. Imports, comments, a package
    line and a docstring are left out, because they are not behaviour.
    """
    ordered = sorted(declarations, key=lambda d: d.start_byte)
    starts = [d.start_byte for d in ordered]
    furthest: List[int] = []
    for decl in ordered:
        furthest.append(max(decl.end_byte, furthest[-1] if furthest else 0))
    found = []
    for node in parser.parse(source, language).root_node.named_children:
        kind = node.type
        if "import" in kind or "comment" in kind or "package" in kind:
            continue
        if kind == "expression_statement" and all(
            child.type in ("string", "concatenated_string")
            for child in node.named_children
        ):
            continue
        if _EXPORT_LIST_RE.match(source, node.start_byte):
            # Python's export list: each card already says public or internal.
            continue
        # A declaration overlaps the statement when it starts before the
        # statement ends and one of those ends after the statement starts.
        before = bisect.bisect_left(starts, node.end_byte)
        if before and furthest[before - 1] > node.start_byte:
            continue
        found.append((node.start_point[0] + 1, node.end_point[0] + 1))
    return found


def declaration_at(
    declarations: List[Declaration], start_byte: int, end_byte: int
) -> Optional[Declaration]:
    """The innermost declaration that contains the byte range, if any."""
    best: Optional[Declaration] = None
    for decl in declarations:
        if decl.start_byte <= start_byte and end_byte <= decl.end_byte:
            if best is None or (decl.end_byte - decl.start_byte) <= (
                best.end_byte - best.start_byte
            ):
                best = decl
    return best
