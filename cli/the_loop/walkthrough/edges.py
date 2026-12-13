"""Who uses a changed declaration, and what it calls.

Edges are matched by *name*. An edge is ``resolved`` when the name leads to
exactly one declaration through the file's imports or its own scope, and
``approximate`` otherwise. The label keeps a guess honest (design: technology
choices); nothing here builds or type-checks the project.

Cost is bounded by reading only what can matter: git finds the files that
contain a name, and only those files are parsed.
"""

from __future__ import annotations

import bisect
import os
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from tree_sitter import Node

from . import parser
from .declarations import CALLABLE_KINDS, Declaration, declaration_at, extract
from .gitio import Git

__all__ = ["MAX_USERS", "Reference", "RepoIndex", "is_fixture_path", "is_test_path"]

#: More users than this are counted, not listed.
MAX_USERS = 40
_MAX_FILE_BYTES = 1_000_000

_IDENTIFIERS = {
    "identifier",
    "property_identifier",
    "type_identifier",
    "field_identifier",
    "shorthand_property_identifier",
    "private_property_identifier",
    "package_identifier",
}
_DEFINITIONS = {
    "function_definition",
    "class_definition",
    "function_declaration",
    "generator_function_declaration",
    "method_definition",
    "class_declaration",
    "abstract_class_declaration",
    "interface_declaration",
    "enum_declaration",
    "type_alias_declaration",
    "variable_declarator",
    "method_declaration",
    "constructor_declaration",
    "record_declaration",
    "annotation_type_declaration",
    "type_spec",
    "type_alias",
    "const_spec",
    "var_spec",
    "public_field_definition",
    "field_definition",
    "enum_constant",
    "type_alias_statement",
}
_IMPORTS = {
    "import_statement",
    "import_from_statement",
    "future_import_statement",
    "import_declaration",
    "import_spec",
}
_CALLS = {"call", "call_expression", "new_expression", "method_invocation"}
_MEMBER_ACCESS = {
    "attribute",
    "member_expression",
    "selector_expression",
    "field_access",
}
_SELF_NAMES = {"self", "cls", "this", "super"}
_WORD_RE = re.compile(r"[A-Za-z_$][\w$]*")
_PY_IMPORT_RE = re.compile(
    rb"^[ \t]+(?:from[ \t]+\S+[ \t]+import[ \t]+.+|import[ \t]+.+)$", re.MULTILINE
)

_TEST_PATTERNS = (
    re.compile(r"(^|/)tests?/"),
    re.compile(r"(^|/)__tests__/"),
    re.compile(r"(^|/)src/test/"),
    re.compile(r"(^|/)test_[^/]+\.py$"),
    re.compile(r"(^|/)[^/]+_test\.(py|go)$"),
    re.compile(r"(^|/)conftest\.py$"),
    re.compile(r"\.(test|spec)\.[cm]?[jt]sx?$"),
    re.compile(r"(^|/)[^/]+(Test|Tests|IT)\.java$"),
)
_FIXTURE_RE = re.compile(r"(^|/)(fixtures?|testdata|__fixtures__|__snapshots__)/")


def is_fixture_path(path: str) -> bool:
    """Whether ``path`` is data for a test, not code a reviewer walks through."""
    return bool(_FIXTURE_RE.search(path))


_TEST_DIR_RE = re.compile(r"(^|/)(tests?|__tests__|spec|e2e)/")


def is_test_data_path(path: str) -> bool:
    """Whether ``path`` is a data file kept with the tests (a scenario, a recording).

    Such a file is an input of a test, not a setting of the product: it is
    listed, and the test file that reads it is what gets explained.
    """
    return parser.language_for(path) is None and bool(_TEST_DIR_RE.search(path))


def is_test_path(path: str) -> bool:
    """Whether ``path`` is a test file by its language's convention."""
    if parser.language_for(path) is None:
        return False
    if path.endswith(".go"):
        return path.endswith("_test.go")
    return any(p.search(path) for p in _TEST_PATTERNS)


#: Method names too common to match by name alone: a call ``x.get()`` says
#: nothing about which ``get`` is meant.
_COMMON_METHODS = frozenset(
    """add append clear close copy count decode encode extend format get index insert
    items join keys load open pop push put read remove replace run save send set sort
    split start stop strip text update values write""".split()
)


def _receiver_hints(receiver: str, container: str) -> bool:
    """Whether a receiver's name suggests the class (``collector.add`` ~ ``_Collector``)."""
    words = _WORD_RE.findall(receiver)
    if not words or not container:
        return False
    r = words[-1].replace("_", "").lower()
    c = container.rsplit(".", 1)[-1].replace("_", "").lower()
    return len(r) >= 3 and len(c) >= 3 and (r in c or c in r)


def _initial_hints(receiver: str, container: str) -> bool:
    """A one- or two-letter receiver that abbreviates the class (``c`` ~ ``_Collector``)."""
    words = _WORD_RE.findall(receiver)
    leaf = container.rsplit(".", 1)[-1].replace("_", "").lower()
    return bool(words) and 0 < len(words[-1]) <= 2 and leaf.startswith(words[-1])


def _by_name_only(
    ref_receiver: str, container: str, name: str, same_file: bool
) -> Optional[str]:
    """The certainty of ``something.name`` when only the name ties it to a method.

    The receiver's type is unknown, so the name alone is weak evidence: another
    file's ``path.resolve()`` is not ``Git.resolve``. It counts only when the
    receiver's name suggests the class, or inside the class's own file.
    """
    if _receiver_hints(ref_receiver, container):
        return "approximate"
    if not same_file:
        return None
    if _initial_hints(ref_receiver, container):
        return "approximate"
    return None if name in _COMMON_METHODS else "approximate"


def _names_the_place(statement: str, name: str, path: str) -> bool:
    """Whether an import statement mentions a folder or file of ``path``.

    ``from tree_sitter import Node`` says nothing about ``graph/model.py``, so a
    ``Node`` declared there is not what was imported.
    """
    parts = {os.path.splitext(p)[0] for p in path.split("/")}
    return any(w in parts for w in _WORD_RE.findall(statement) if w != name)


def _module_stem(path: str) -> str:
    """The name another file would import this file by."""
    base = os.path.splitext(os.path.basename(path))[0]
    if base in ("__init__", "index") or path.endswith(".go"):
        return os.path.basename(os.path.dirname(path)) or base
    return base


@dataclass(frozen=True)
class Reference:
    """One use of a name in one file."""

    name: str
    path: str
    line: int
    byte: int
    owner: Optional[Declaration]  # the declaration the use sits in
    is_call: bool
    qualified_by_self: bool  # ``self.name`` / ``this.name``
    is_member: bool  # ``something.name``
    receiver: str = ""  # the ``something``


class _File:
    def __init__(self, path: str, source: bytes):
        self.path = path
        self.source = source
        self.language = parser.language_for(path) or ""
        self.family = parser.LANGUAGE_FAMILY.get(self.language, "")
        self.root = parser.parse(source, self.language).root_node
        self.declarations = extract(path, source, self.language)
        self._imports: Optional[Dict[str, str]] = None
        self._references: Dict[frozenset, List[Reference]] = {}
        self._by_start: Dict[frozenset, tuple] = {}

    @property
    def imports(self) -> Dict[str, str]:
        """Every word bound or named by an import statement -> that statement."""
        if self._imports is None:
            found: Dict[str, str] = {}
            stack = list(self.root.named_children)
            while stack:
                node = stack.pop()
                if node.type in _IMPORTS:
                    text = self.source[node.start_byte : node.end_byte].decode(
                        "utf-8", "replace"
                    )
                    for word in _WORD_RE.findall(text):
                        found.setdefault(word, text)
                elif node.type in (
                    "import_list",
                    "export_statement",
                    "import_spec_list",
                ):
                    stack.extend(node.named_children)
            if self.family == "python":
                # An import inside a function binds a name too.
                for line in _PY_IMPORT_RE.findall(self.source):
                    text = line.decode("utf-8", "replace")
                    for word in _WORD_RE.findall(text):
                        found.setdefault(word, text)
            self._imports = found
        return self._imports

    def defined(self, name: str) -> List[Declaration]:
        return [d for d in self.declarations if d.name == name]

    def references(self, names: Set[str]) -> List[Reference]:
        """Every use of one of ``names`` in the file. Kept per set of names."""
        if not names:
            return []
        key = frozenset(names)
        if key not in self._references:
            self._references[key] = self._find(key)
        return self._references[key]

    def inside(self, decl: Declaration, names: Set[str]) -> List[Reference]:
        """The uses of ``names`` inside ``decl``, found without a scan per call.

        Every changed declaration of a file asks this with the same names. One
        scan per declaration made a file of many small functions cost the cube
        of their number.
        """
        key = frozenset(names)
        if key not in self._by_start:
            refs = self.references(names)
            self._by_start[key] = ([r.byte for r in refs], refs)
        starts, refs = self._by_start[key]
        return refs[
            bisect.bisect_left(starts, decl.start_byte) : bisect.bisect_left(
                starts, decl.end_byte
            )
        ]

    def _find(self, names: Iterable[str]) -> List[Reference]:
        pattern = re.compile(
            rb"(?<![\w$])(?:"
            + b"|".join(re.escape(n.encode()) for n in sorted(names))
            + rb")(?![\w$])"
        )
        found = []
        for match in pattern.finditer(self.source):
            node = self.root.descendant_for_byte_range(match.start(), match.end())
            if node is None or node.type not in _IDENTIFIERS:
                continue
            if node.start_byte != match.start() or node.end_byte != match.end():
                continue
            parent = node.parent
            if parent is None or _is_definition_site(node, parent) or _in_import(node):
                continue
            is_member, receiver = _member_access(self.source, node, parent)
            found.append(
                Reference(
                    name=match.group().decode(),
                    path=self.path,
                    line=node.start_point[0] + 1,
                    byte=node.start_byte,
                    owner=declaration_at(
                        self.declarations, node.start_byte, node.end_byte
                    ),
                    is_call=_is_call(node, parent),
                    qualified_by_self=receiver in _SELF_NAMES,
                    is_member=is_member,
                    receiver=receiver,
                )
            )
        return found


def _is_definition_site(node: Node, parent: Node) -> bool:
    if parent.type in _DEFINITIONS and parent.child_by_field_name("name") == node:
        return True
    if parent.type == "assignment" and parent.child_by_field_name("left") == node:
        return True
    if parent.type in ("keyword_argument", "pair", "parameter", "default_parameter"):
        return parent.child_by_field_name("name") == node or (
            parent.child_by_field_name("key") == node
        )
    return False


def _in_import(node: Node) -> bool:
    current: Optional[Node] = node
    for _ in range(6):
        if current is None:
            return False
        if current.type in _IMPORTS:
            return True
        current = current.parent
    return False


def _member_access(source: bytes, node: Node, parent: Node) -> Tuple[bool, str]:
    """Whether ``node`` is the member of ``receiver.member``, and that receiver."""
    if parent.type not in _MEMBER_ACCESS:
        return False, ""
    target = parent.child_by_field_name("object") or parent.child_by_field_name(
        "operand"
    )
    if target is None or target == node:
        return False, ""
    return True, source[target.start_byte : target.end_byte].decode("utf-8", "replace")


def _is_call(node: Node, parent: Node) -> bool:
    if parent.type in _CALLS:
        return (
            parent.child_by_field_name("function") == node
            or parent.child_by_field_name("constructor") == node
            or parent.child_by_field_name("name") == node
        )
    if parent.type == "object_creation_expression":
        return parent.child_by_field_name("type") == node
    if parent.type in _MEMBER_ACCESS and parent.parent is not None:
        target = parent.child_by_field_name("object") or parent.child_by_field_name(
            "operand"
        )
        return (
            target != node
            and parent.parent.type in _CALLS
            and parent.parent.child_by_field_name("function") == parent
        )
    return False


#: A directory with more files is not read as one package.
_MAX_PACKAGE_FILES = 200


class RepoIndex:
    """The files of one commit, parsed on demand and kept."""

    def __init__(self, git: Git, commit: str):
        self.git = git
        self.commit = commit
        self._files: Dict[str, Optional[_File]] = {}
        self._by_dir: Optional[Dict[str, List[str]]] = None
        self._packages: Dict[Tuple[str, str], Dict[str, List[Declaration]]] = {}

    def package(self, file: _File) -> Dict[str, List[Declaration]]:
        """Top-level declarations of the other files of ``file``'s directory.

        In Go and Java a directory is a package: its files use each other's
        names with no import. A directory of more than ``_MAX_PACKAGE_FILES``
        files is not read.
        """
        folder = os.path.dirname(file.path)
        key = (folder, file.family)
        if key not in self._packages:
            if self._by_dir is None:
                self._by_dir = {}
                for path in self.git.tree_paths(self.commit):
                    self._by_dir.setdefault(os.path.dirname(path), []).append(path)
            extensions = parser.supported_extensions(file.family)
            paths = [p for p in self._by_dir.get(folder, []) if p.endswith(extensions)]
            names: Dict[str, List[Declaration]] = {}
            if len(paths) <= _MAX_PACKAGE_FILES:
                for other in self.load(sorted(paths)):
                    for decl in other.declarations:
                        if "." not in decl.qualname:
                            names.setdefault(decl.name, []).append(decl)
            self._packages[key] = names
        return {
            name: [d for d in found if d.path != file.path]
            for name, found in self._packages[key].items()
        }

    def preload(self, sources: Dict[str, bytes]) -> None:
        for path, source in sources.items():
            if path not in self._files:
                self._files[path] = _File(path, source)

    def load(self, paths: Iterable[str]) -> List[_File]:
        wanted = [p for p in paths if p not in self._files]
        if wanted:
            blobs = self.git.blobs([f"{self.commit}:{p}" for p in wanted])
            for path in wanted:
                source = blobs.get(f"{self.commit}:{path}")
                usable = (
                    source is not None
                    and len(source) <= _MAX_FILE_BYTES
                    and b"\0" not in source[:8000]
                )
                self._files[path] = (
                    _File(path, source) if usable and source is not None else None
                )
        return [f for f in (self._files.get(p) for p in paths) if f is not None]

    def file(self, path: str) -> Optional[_File]:
        found = self.load([path])
        return found[0] if found else None

    def mentioning(self, names: Iterable[str], family: str) -> List[_File]:
        names = set(names)
        if not names:
            return []
        paths = self.git.grep_files(
            self.commit, names, parser.supported_extensions(family)
        )
        return self.load(paths)

    # ------------------------------------------------------------- resolution

    def can_see(self, user: _File, target_path: str, name: str) -> bool:
        """Whether ``user`` reaches ``name`` of ``target_path`` by scope or import."""
        if user.path == target_path:
            return True
        same_dir = os.path.dirname(user.path) == os.path.dirname(target_path)
        if user.family in ("go", "java") and same_dir:
            return True
        imports = user.imports
        return name in imports or _module_stem(target_path) in imports

    def users_of(
        self, targets: Sequence[Declaration], family: str
    ) -> Dict[str, List[Tuple[Reference, str]]]:
        """For each target id: its references, each with a certainty."""
        by_name: Dict[str, List[Declaration]] = {}
        for target in targets:
            if target.name.startswith("__") and target.name.endswith("__"):
                continue  # a constructor's users are its class's users
            if target.name in ("constructor", "default"):
                continue
            by_name.setdefault(target.name, []).append(target)
        files = self.mentioning(by_name, family)
        # Every declaration of each name in the files that mention it: how many
        # things could a use of that name mean? Kept by name and then by file,
        # because each use asks only about its own file. One flat list per name
        # made a build's time grow with the square of the repository (measured:
        # 213 s for 200,000 lines).
        rivals: Dict[str, Dict[str, List[Declaration]]] = {}
        for file in files:
            for decl in file.declarations:
                if decl.name in by_name:
                    rivals.setdefault(decl.name, {}).setdefault(file.path, []).append(
                        decl
                    )
        result: Dict[str, List[Tuple[Reference, str]]] = {t.id: [] for t in targets}
        for file in files:
            for ref in file.references(set(by_name)):
                for target in by_name[ref.name]:
                    certainty = self._certainty(
                        file, ref, target, rivals.get(ref.name, {})
                    )
                    if certainty:
                        result[target.id].append((ref, certainty))
        return result

    def _imported_from(self, file: _File, name: str, target_path: str) -> bool:
        """Whether ``file`` imports ``name`` in a statement that names the target's module."""
        statement = file.imports.get(name)
        return statement is not None and _module_stem(target_path) in _WORD_RE.findall(
            statement
        )

    def _certainty(
        self,
        file: _File,
        ref: Reference,
        target: Declaration,
        rivals: Dict[str, List[Declaration]],
    ) -> Optional[str]:
        """``resolved``, ``approximate``, or ``None`` when the use is not the target's.

        ``rivals`` maps a file to its declarations of the name used.
        """
        target_id = target.id
        if ref.owner is not None and ref.owner.id == target_id:
            return None  # a declaration using its own name: recursion, not a user
        # The other declarations of that name in the file that uses it.
        here = [r for r in rivals.get(file.path, ()) if r.id != target_id]
        same_file = file.path == target.path
        stem = _module_stem(target.path)
        if target.kind == "method":
            container = (
                target.qualname.rsplit(".", 1)[0] if "." in target.qualname else ""
            )
            leaf = container.rsplit(".", 1)[-1]
            owner_container = ""
            if ref.owner is not None:
                owner_container = (
                    ref.owner.qualname.rsplit(".", 1)[0]
                    if ref.owner.kind == "method"
                    else ref.owner.qualname
                )
            in_own_class = same_file and owner_container == container
            if not ref.is_member or ref.qualified_by_self:
                # ``name()`` or ``self.name()``: the method only inside its own class.
                return "resolved" if in_own_class else None
            reach = same_file or (
                bool(leaf)
                and (
                    leaf in file.imports or self._imported_from(file, stem, target.path)
                )
            )
            if not reach:
                return None
            if ref.receiver.rsplit(".", 1)[-1] == leaf:
                return "resolved"  # ``Class.method``
            return _by_name_only(ref.receiver, container, target.name, same_file)
        if ref.is_member:
            # ``module.name``: ours only when the receiver is the target's module.
            receiver = ref.receiver.rsplit(".", 1)[-1]
            if same_file or ref.qualified_by_self or "." in target.qualname:
                return None
            if receiver == stem or self._imported_from(file, receiver, target.path):
                return "resolved"
            return None
        if same_file:
            if "." in target.qualname:
                return (
                    "resolved"
                    if ref.owner is not None
                    and ref.owner.qualname.startswith(target.qualname.rsplit(".", 1)[0])
                    else None
                )
            local = [r for r in here if "." not in r.qualname]
            return "approximate" if local else "resolved"
        if "." in target.qualname:
            return None  # a nested declaration is not reachable by its bare name
        if here:
            return None  # the file has its own declaration of that name
        if file.family in ("go", "java") and os.path.dirname(
            file.path
        ) == os.path.dirname(target.path):
            return "resolved"
        if target.name in file.imports:
            if self._imported_from(file, target.name, target.path):
                return "resolved"
            words = set(_WORD_RE.findall(file.imports[target.name]))
            if any(
                _module_stem(path) in words and any(r.id != target_id for r in declared)
                for path, declared in rivals.items()
            ):
                return None  # imported from another module that declares the name
            if _names_the_place(file.imports[target.name], target.name, target.path):
                return "approximate"  # imported from a package the target is in
            return None
        return None

    # ----------------------------------------------------------------- callees

    def callees_of(
        self, decl: Declaration, known: Dict[str, List[Declaration]]
    ) -> List[Tuple[Declaration, str]]:
        """What ``decl`` calls or uses, one level deep, with a certainty.

        ``known`` maps a simple name to the changed declarations of that name.
        """
        file = self.file(decl.path)
        if file is None:
            return []
        names: Dict[str, Reference] = {}
        local = {d.name for d in file.declarations}
        package = self.package(file) if file.family in ("go", "java") else {}
        wanted = local | set(file.imports) | set(known) | set(package)
        for ref in file.inside(decl, wanted):
            if ref.owner is None:
                continue
            if not ref.is_call and decl.kind in CALLABLE_KINDS:
                continue
            if ref.receiver.startswith("super"):
                continue  # a parent's method, which the change does not declare
            names.setdefault(ref.name, ref)
        result: List[Tuple[Declaration, str]] = []
        seen: Set[str] = set()
        imported = sorted(n for n in names if n in file.imports and n not in local)
        candidates = self.mentioning(imported, file.family) if imported else []
        own_class = (
            decl.qualname.rsplit(".", 1)[0] if decl.kind == "method" else decl.qualname
        )
        for name in sorted(names):
            ref = names[name]
            options: List[Tuple[Declaration, str]] = []
            here = [d for d in file.defined(name) if d.id != decl.id]
            member = ref.is_member and not ref.qualified_by_self
            if ref.qualified_by_self:
                mine = [d for d in here if d.qualname == f"{own_class}.{name}"]
                options = [(d, "resolved") for d in mine[:1]]
            elif member:
                # ``something.name()``: a method by name, or ``module.name``.
                module = ref.receiver.rsplit(".", 1)[-1]
                if module in file.imports:
                    defs = [
                        d
                        for f in self.mentioning([name], file.family)
                        for d in f.defined(name)
                        if "." not in d.qualname and _module_stem(d.path) == module
                    ]
                    options = [
                        (d, "resolved" if len(defs) == 1 else "approximate")
                        for d in defs[:3]
                    ]
                if not options:
                    methods = [d for d in here if d.kind == "method"] + [
                        d
                        for d in known.get(name, [])
                        if d.kind == "method"
                        and d.path != file.path
                        and d.qualname.split(".")[0] in file.imports
                    ]
                    for d in methods[:3]:
                        certainty = _by_name_only(
                            ref.receiver,
                            d.qualname.rsplit(".", 1)[0],
                            name,
                            d.path == file.path,
                        )
                        if certainty:
                            options.append((d, certainty))
            else:
                plain = [
                    d
                    for d in here
                    if "." not in d.qualname or d.qualname == f"{own_class}.{name}"
                ]
                if plain:
                    options = [
                        (d, "resolved" if len(plain) == 1 else "approximate")
                        for d in plain[:3]
                    ]
                elif name in file.imports:
                    statement = file.imports[name]
                    defs = [
                        d
                        for f in candidates
                        for d in f.defined(name)
                        if f.path != file.path and "." not in d.qualname
                    ]
                    close = [
                        d
                        for d in defs
                        if _module_stem(d.path) in _WORD_RE.findall(statement)
                    ]
                    if len(close) == 1:
                        options = [(close[0], "resolved")]
                    elif close:
                        options = [(d, "approximate") for d in close[:3]]
                    elif len(defs) == 1 and _names_the_place(
                        statement, name, defs[0].path
                    ):
                        options = [(defs[0], "approximate")]
                elif file.family in ("go", "java"):
                    options = [(d, "resolved") for d in package.get(name, [])[:3]]
            for target, certainty in options:
                if target.id not in seen and not _contains(decl, target):
                    seen.add(target.id)
                    result.append((target, certainty))
        return result


def _contains(outer: Declaration, inner: Declaration) -> bool:
    return (
        outer.path == inner.path
        and outer.start_byte <= inner.start_byte
        and inner.end_byte <= outer.end_byte
        and outer.id != inner.id
    )
