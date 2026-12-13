"""Callers, callees, tests and the two guided orders (T1; R1.4-R1.7, R3.1, R3.11)."""

from the_loop.walkthrough.edges import is_fixture_path, is_test_path
from walkthrough_support import decls, model_of

BASE = {
    "pkg/__init__.py": "",
    "pkg/core.py": "def helper():\n    return 1\n\n\ndef entry():\n    return helper()\n",
    "pkg/cli.py": "from pkg.core import entry\n\n\ndef main():\n    return entry()\n",
    "pkg/other.py": "def entry():\n    return 'another entry'\n\n\ndef unrelated():\n    return entry()\n",
    "pkg/loose.py": "from pkg import entry\n\n\ndef guess():\n    return entry()\n",
    "tests/test_core.py": "from pkg.core import entry\n\n\ndef test_entry():\n    assert entry() == 1\n",
}
HEAD = {
    "pkg/core.py": (
        "from pkg.deep import leaf\n\n\n"
        "def helper():\n    return leaf() + 1\n\n\n"
        "def entry():\n    return helper() + 0\n\n\n"
        "class Box:\n    def open(self):\n        return self._lift()\n\n    def _lift(self):\n        return entry()\n"
    ),
    "pkg/deep.py": "def leaf():\n    return bottom()\n\n\ndef bottom():\n    return 0\n",
    "tests/test_core.py": "from pkg.core import entry, helper\n\n\ndef test_entry():\n    assert entry() == 1\n\n\ndef test_helper():\n    assert helper() == 1\n",
}


def _users(decl):
    return {(u["name"], u["file"]): u["certainty"] for u in decl["usedBy"]}


def test_a_caller_in_an_unchanged_file_is_found(tmp_path):
    entry = decls(model_of(tmp_path, BASE, HEAD))["entry"]
    assert _users(entry)[("main", "pkg/cli.py")] == "resolved"


def test_a_file_with_its_own_declaration_of_the_name_is_not_a_caller(tmp_path):
    entry = decls(model_of(tmp_path, BASE, HEAD))["entry"]
    assert ("unrelated", "pkg/other.py") not in _users(entry)


def test_a_name_imported_from_elsewhere_is_an_approximate_edge(tmp_path):
    entry = decls(model_of(tmp_path, BASE, HEAD))["entry"]
    assert _users(entry)[("guess", "pkg/loose.py")] == "approximate"


def test_a_caller_inside_the_change_carries_its_id(tmp_path):
    found = decls(model_of(tmp_path, BASE, HEAD))
    (inside,) = [u for u in found["entry"]["usedBy"] if u["name"] == "Box._lift"]
    assert inside["id"] == found["Box._lift"]["id"]
    assert inside["certainty"] == "resolved"


def test_callees_stop_at_one_level(tmp_path):
    found = decls(model_of(tmp_path, BASE, HEAD))
    assert [u["name"] for u in found["entry"]["uses"]] == ["helper"]
    assert [u["name"] for u in found["helper"]["uses"]] == ["leaf"]
    assert [u["name"] for u in found["leaf"]["uses"]] == ["bottom"]
    assert found["helper"]["uses"][0]["certainty"] == "resolved"


def test_a_method_called_through_self_is_resolved(tmp_path):
    found = decls(model_of(tmp_path, BASE, HEAD))
    assert [u["name"] for u in found["Box.open"]["uses"]] == ["Box._lift"]
    assert _users(found["Box._lift"]) == {("Box.open", "pkg/core.py"): "resolved"}


def test_a_class_lists_its_changed_members(tmp_path):
    found = decls(model_of(tmp_path, BASE, HEAD))
    assert found["Box"]["members"] == sorted(
        [found["Box.open"]["id"], found["Box._lift"]["id"]]
    )


def test_tests_are_linked_and_kept_out_of_the_callers(tmp_path):
    model = model_of(tmp_path, BASE, HEAD)
    found = decls(model)
    assert [t["name"] for t in found["entry"]["tests"]] == ["test_entry"]
    assert [t["name"] for t in found["helper"]["tests"]] == ["test_helper"]
    assert all(u["file"] != "tests/test_core.py" for u in found["entry"]["usedBy"])
    (test,) = model["tests"]
    assert test["path"] == "tests/test_core.py"
    assert test["functions"] == [{"name": "test_helper", "change": "added"}]
    assert test["covers"] == sorted([found["entry"]["id"], found["helper"]["id"]])


def test_test_files_follow_each_languages_convention():
    for path in (
        "tests/test_a.py",
        "pkg/a_test.py",
        "web/a.test.ts",
        "web/a.spec.jsx",
        "web/__tests__/a.ts",
        "src/test/java/FooTest.java",
        "pkg/a_test.go",
    ):
        assert is_test_path(path), path
    for path in (
        "pkg/a.py",
        "web/a.ts",
        "src/main/java/Foo.java",
        "pkg/a.go",
        "tests/data.json",
    ):
        assert not is_test_path(path), path
    assert is_fixture_path("cli/tests/fixtures/x/sample.py")
    assert not is_fixture_path("cli/tests/test_x.py")


def test_by_module_puts_a_module_before_the_modules_it_calls_into(tmp_path):
    model = model_of(tmp_path, BASE, HEAD)
    assert model["order"]["byModule"] == ["pkg/core.py", "pkg/deep.py"]


def test_by_code_flow_follows_each_entry_point_down_its_calls(tmp_path):
    model = model_of(tmp_path, BASE, HEAD)
    names = [i.split("::")[1] for i in model["order"]["byFlow"]]
    assert names == [
        "Box.open",
        "Box._lift",
        "entry",
        "helper",
        "leaf",
        "bottom",
        "Box",
    ]


def test_go_files_of_one_package_see_each_other(tmp_path):
    model = model_of(
        tmp_path,
        {
            "p/a.go": "package p\n\nfunc Run() int {\n\treturn helper()\n}\n",
            "p/b.go": "package p\n\nfunc helper() int {\n\treturn 1\n}\n",
        },
        {"p/b.go": "package p\n\nfunc helper() int {\n\treturn 2\n}\n"},
    )
    assert _users(decls(model)["helper"]) == {("Run", "p/a.go"): "resolved"}


def test_typescript_import_gives_a_resolved_edge(tmp_path):
    model = model_of(
        tmp_path,
        {
            "web/util.ts": "export function total(n: number): number {\n  return n;\n}\n",
            "web/app.ts": "import { total } from './util';\n\nexport function run(): number {\n  return total(1);\n}\n",
        },
        {
            "web/util.ts": "export function total(n: number): number {\n  return n + 1;\n}\n"
        },
    )
    assert _users(decls(model)["total"]) == {("run", "web/app.ts"): "resolved"}


def test_java_method_called_in_its_own_class(tmp_path):
    base = (
        "class A {\n  int run() { return helper(); }\n  int helper() { return 1; }\n}\n"
    )
    head = base.replace("return 1", "return 2")
    model = model_of(tmp_path, {"src/A.java": base}, {"src/A.java": head})
    assert _users(decls(model)["A.helper"]) == {("A.run", "src/A.java"): "resolved"}


NOISE_BASE = {
    "pkg/__init__.py": "",
    "pkg/store.py": "class Store:\n    def resolve(self, ref):\n        return ref\n\n    def key(self):\n        return 1\n",
    "pkg/model.py": "class Node:\n    pass\n",
    "pkg/use.py": (
        "from pathlib import Path\n\nfrom pkg.store import Store\nfrom tree_sitter import Node\n\n\n"
        "def far(path: Path, report):\n    return path.resolve(), report.key()\n\n\n"
        "def near(store: Store):\n    return store.resolve('x')\n\n\n"
        "def walk(node: Node):\n    return Node\n"
    ),
}
NOISE_HEAD = {
    "pkg/store.py": (
        "class Base:\n    def __init__(self):\n        self.n = 0\n\n\n"
        "class Store(Base):\n    def __init__(self):\n        super().__init__()\n\n"
        "    def resolve(self, ref):\n        return [ref]\n\n    def key(self):\n        return 2\n\n\n"
        "def fill(s):\n    c = Store()\n    return c.key()\n"
    ),
    "pkg/model.py": "class Node:\n    size = 1\n",
    "pkg/use.py": NOISE_BASE["pkg/use.py"] + "\n\nEXTRA = 1\n",
}


def test_another_files_method_of_the_same_name_is_not_a_caller(tmp_path):
    found = decls(model_of(tmp_path, NOISE_BASE, NOISE_HEAD))
    assert _users(found["Store.resolve"]) == {("near", "pkg/use.py"): "approximate"}
    assert ("far", "pkg/use.py") not in _users(found["Store.key"])


def test_a_short_receiver_in_the_class_own_file_is_an_approximate_caller(tmp_path):
    found = decls(model_of(tmp_path, NOISE_BASE, NOISE_HEAD))
    assert _users(found["Store.key"]) == {("fill", "pkg/store.py"): "approximate"}


def test_a_call_to_super_is_not_a_call_into_the_change(tmp_path):
    found = decls(model_of(tmp_path, NOISE_BASE, NOISE_HEAD))
    assert found["Store.__init__"]["uses"] == []


def test_a_name_imported_from_another_package_is_not_ours(tmp_path):
    found = decls(model_of(tmp_path, NOISE_BASE, NOISE_HEAD))
    assert found["Node"]["usedBy"] == []


def test_a_go_call_to_an_unchanged_function_of_the_same_package_is_a_callee(tmp_path):
    """A Go package is a directory: its files see each other without an import."""
    base = {
        "pkg/a.go": "package pkg\n\nfunc Entry() int {\n\treturn 1\n}\n",
        "pkg/b.go": "package pkg\n\nfunc helper() int {\n\treturn 1\n}\n",
        "other/c.go": "package other\n\nfunc helper() int {\n\treturn 2\n}\n",
    }
    head = {"pkg/a.go": "package pkg\n\nfunc Entry() int {\n\treturn helper()\n}\n"}
    model = model_of(tmp_path, base, head)
    uses = decls(model)["Entry"]["uses"]
    assert [(u["name"], u["file"], u["certainty"]) for u in uses] == [
        ("helper", "pkg/b.go", "resolved")
    ]
