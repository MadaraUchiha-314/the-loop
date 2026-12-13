"""Changed settings of YAML, JSON and TOML files (T1; design: settings)."""

import json

import pytest

from the_loop.walkthrough import settings
from walkthrough_support import model_of

YAML_BASE = "name: demo\nretries: 3\nnodes:\n  - id: a\n    actor: agent\n  - id: b\n    actor: human\n"
YAML_HEAD = "nodes:\n  - id: a\n    actor: agent\n    exit: [gate]\n  - id: b\n    actor: human\nretries: 5 # more\nname: demo\n"

CASES = {
    "c.yaml": (b"retries: 3\nname: x\n", b"name: x\nretries: 5\n"),
    "c.json": (b'{"retries": 3, "name": "x"}', b'{"name": "x", "retries": 5}'),
    "c.toml": (b'retries = 3\nname = "x"\n', b'name = "x"\nretries = 5\n'),
}


@pytest.mark.parametrize("path", sorted(CASES))
def test_a_changed_key_gives_a_setting_with_old_and_new_values(path):
    base, head = CASES[path]
    found = settings.diff_settings(path, base, head)
    assert [(s["name"], s["change"]) for s in found] == [("retries", "modified")]
    assert found[0]["values"] == [{"path": "retries", "old": "3", "new": "5"}]
    assert found[0]["id"] == f"{path}::retries::setting"


@pytest.mark.parametrize("path", sorted(CASES))
def test_reordered_keys_and_comments_give_no_setting(path):
    base, _ = CASES[path]
    reordered = {
        "c.yaml": b"# a comment\nname: x\nretries: 3\n",
        "c.json": b'{"name": "x",\n "retries": 3}',
        "c.toml": b'# a comment\nname = "x"\nretries = 3\n',
    }[path]
    assert settings.diff_settings(path, base, reordered) == []


def test_a_named_list_item_is_its_own_setting():
    found = settings.diff_settings("g.yaml", YAML_BASE.encode(), YAML_HEAD.encode())
    assert [(s["name"], s["change"]) for s in found] == [
        ("nodes[a]", "modified"),
        ("retries", "modified"),
    ]
    assert found[0]["values"] == [
        {"path": "nodes[a].exit[0]", "old": None, "new": "gate"}
    ]


def test_added_and_removed_sections():
    found = settings.diff_settings("c.yaml", b"a: 1\nb: 2\n", b"b: 2\nc: {x: 1}\n")
    assert [(s["name"], s["change"]) for s in found] == [
        ("a", "removed"),
        ("c", "added"),
    ]


def test_moved_list_items_are_one_order_setting():
    base = b"steps:\n  - id: a\n  - id: b\n"
    head = b"steps:\n  - id: b\n  - id: a\n"
    found = settings.diff_settings("c.yaml", base, head)
    assert [s["name"] for s in found] == ["steps (order)"]


def test_a_section_over_the_limit_is_cut_with_a_count():
    big = {"deps": dict({"x": 1}, **{f"k{i:03d}": i for i in range(80)})}
    found = settings.diff_settings(
        "c.json", b'{"deps": {"x": 1}}', json.dumps(big).encode()
    )
    assert len(found[0]["values"]) == settings.MAX_VALUES
    assert found[0]["moreValues"] == 30


def test_a_flat_catalogue_is_one_section():
    base = {f"msg.{i}": "x" for i in range(20)}
    head = dict(base, **{"msg.new": "y", "msg.3": "z"})
    found = settings.diff_settings(
        "en.json", json.dumps(base).encode(), json.dumps(head).encode()
    )
    assert [s["name"] for s in found] == ["(top-level values)"]
    assert [v["path"] for v in found[0]["values"]] == ["msg.3", "msg.new"]


def test_invalid_data_is_a_parse_failure():
    with pytest.raises(settings.ParseFailure):
        settings.diff_settings("c.yaml", None, b"a: b: c\n")


def test_lock_and_generated_files_are_listed_only():
    assert settings.listed_only("uv.lock") == "lock file"
    assert settings.listed_only("web/package-lock.json") == "lock file"
    assert settings.listed_only("dist/app.min.js") == "generated file"
    assert settings.listed_only("config.yaml") is None


def test_the_model_carries_settings_and_lists_a_lock_file(tmp_path):
    model = model_of(
        tmp_path,
        {"graph.yaml": YAML_BASE, "package-lock.json": '{"a": 1}'},
        {
            "graph.yaml": YAML_HEAD,
            "package-lock.json": '{"a": 2}',
            "bad.yaml": "a: b: c\n",
        },
    )
    (module,) = model["modules"]
    assert module["path"] == "graph.yaml" and module["declarations"] == []
    assert [s["name"] for s in module["settings"]] == ["nodes[a]", "retries"]
    assert {o["path"]: o["reason"] for o in model["otherFiles"]} == {
        "bad.yaml": "could not be parsed as data",
        "package-lock.json": "lock file",
    }
    assert model["order"]["byFlow"][-2:] == [s["id"] for s in module["settings"]]


def test_yaml_keys_that_are_not_text_are_compared_as_text():
    """`on:` is a boolean key in YAML; beside a text key it could not be sorted."""
    base = b"steps:\n  - {from: a, to: b, on: pass}\n"
    head = b"steps:\n  - {from: a, to: b, on: skipped}\n1: x\n"
    found = settings.diff_settings("g.yaml", base, head)
    assert [s["name"] for s in found] == ["1", "steps"]
    assert found[1]["values"] == [
        {"path": "steps[0].true", "old": "pass", "new": "skipped"}
    ]


def test_a_new_or_removed_file_is_one_setting():
    text = b"name: x\nretries: 3\nnodes:\n  - id: a\n"
    added = settings.diff_settings("c.yaml", None, text)
    assert [(s["name"], s["change"]) for s in added] == [("(whole file)", "added")]
    assert {"path": "retries", "old": None, "new": "3"} in added[0]["values"]
    removed = settings.diff_settings("c.yaml", text, None)
    assert [(s["name"], s["change"]) for s in removed] == [("(whole file)", "removed")]


def test_data_kept_with_the_tests_is_listed_not_explained(tmp_path):
    model = model_of(
        tmp_path,
        {
            "tests/scenarios/a/scenario.yaml": "steps: [a]\n",
            "app/config.yaml": "retries: 3\n",
        },
        {
            "tests/scenarios/a/scenario.yaml": "steps: [a, b]\n",
            "app/config.yaml": "retries: 5\n",
        },
    )
    assert [m["path"] for m in model["modules"]] == ["app/config.yaml"]
    assert {o["path"]: o["reason"] for o in model["otherFiles"]} == {
        "tests/scenarios/a/scenario.yaml": "test data"
    }


@pytest.mark.parametrize(
    "path, old, new, shown",
    [
        ("a.yaml", "version: 1\n", "version: '1'\n", ("1", '"1"')),
        ("a.yaml", "on_: 'true'\n", "on_: true\n", ('"true"', "true")),
        ("a.json", '{"n": "3"}', '{"n": 3}', ('"3"', "3")),
        ("a.yaml", "v: null\n", "v: 'null'\n", ("null", '"null"')),
    ],
)
def test_a_value_that_changes_only_its_type_is_a_change(path, old, new, shown):
    """`1` and `'1'` read the same and are not the same setting."""
    found = settings.diff_settings(path, old.encode(), new.encode())
    assert len(found) == 1
    (value,) = found[0]["values"]
    assert (value["old"], value["new"]) == shown


def test_a_text_value_is_still_shown_without_quotes():
    found = settings.diff_settings("a.yaml", b"name: old\n", b"name: new\n")
    assert found[0]["values"] == [{"path": "name", "old": "old", "new": "new"}]


def test_yaml_aliases_that_multiply_are_refused_not_walked():
    """Nine aliases at each of nine levels is 387 million values in 400 bytes."""
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x]"]
    for n in range(1, 10):
        refs = ", ".join([f"*a{n - 1}"] * 9)
        lines.append(f"a{n}: &a{n} [{refs}]")
    bomb = ("\n".join(lines) + "\n").encode()
    with pytest.raises(settings.ParseFailure):
        settings.diff_settings("a.yaml", b"a: 1\n", bomb)


def test_a_data_file_changed_only_in_a_comment_is_still_listed(tmp_path):
    model = model_of(
        tmp_path,
        {"conf.yaml": "a: 1\n"},
        {"conf.yaml": "# why a is 1\na: 1\n"},
    )
    assert model["modules"] == []
    assert [(o["path"], o["reason"]) for o in model["otherFiles"]] == [
        ("conf.yaml", "no setting changed")
    ]


@pytest.mark.parametrize(
    "path, old, new",
    [
        ("a.toml", "d = 2020-01-01\n", 'd = "2020-01-01"\n'),
        ("a.toml", "t = 07:32:00\n", 't = "07:32:00"\n'),
        ("a.yaml", "d: 2020-01-01\n", "d: '2020-01-01'\n"),
    ],
)
def test_a_date_that_becomes_text_is_a_change(path, old, new):
    found = settings.diff_settings(path, old.encode(), new.encode())
    (value,) = found[0]["values"]
    assert value["old"] != value["new"]
    assert value["new"].startswith('"')


def test_a_yaml_set_gives_the_same_model_in_every_process():
    """A set has no order of its own; the model must not take the process's."""
    import subprocess
    import sys

    code = (
        "import json;from the_loop.walkthrough import settings;"
        "print(json.dumps(settings.diff_settings('a.yaml',"
        "b'd: !!set {alpha, beta, gamma, delta}\\n',"
        "b'd: !!set {alpha, beta, gamma, delta, eps}\\n')))"
    )
    seen = {
        subprocess.run(
            [sys.executable, "-c", code],
            env={"PYTHONHASHSEED": seed, "PYTHONPATH": ":".join(sys.path)},
            capture_output=True,
            check=True,
        ).stdout
        for seed in ("1", "2", "3")
    }
    assert len(seen) == 1
    assert b"eps" in seen.pop()


def test_a_key_that_holds_a_dot_does_not_collide_with_a_nested_key():
    old = b'{"x": {"a.b": 1, "a": {"b": 2}}}'
    new = b'{"x": {"a.b": 3, "a": {"b": 2}}}'
    (found,) = settings.diff_settings("a.json", old, new)
    assert found["values"] == [{"path": 'x["a.b"]', "old": "1", "new": "3"}]
