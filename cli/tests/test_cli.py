"""Unit tests for the the-loop CLI. Run with: pytest (from the cli/ directory)."""

import hashlib
import hmac
import json
from pathlib import Path

import pytest

from the_loop.cli import build_parser, main
from the_loop.commands import iter_commands
from the_loop.scenarios import collect_scenarios, extract_from_text
from the_loop.webhook import verify_signature, make_handler

FIXTURES = Path(__file__).parent / "fixtures"


def test_lifecycle_commands_are_registered():
    names = {c.name for c in iter_commands()}
    # The whole lifecycle is one surface (issue-228, owner review on PR #229):
    # the granular gh-webhook/service/poll commands are gone.
    assert {"start", "stop", "status", "restart"} <= names
    assert not {"gh-webhook", "service", "poll"} & names


def test_parser_builds_and_lists_subcommands():
    parser = build_parser()
    args = parser.parse_args(["status", "--format", "json"])
    assert args.command == "status"
    assert args.format == "json"
    assert hasattr(args, "_handler")


def test_version_exits_zero():
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0


def test_version_matches_installed_package_metadata():
    """Regression for issue #78: `--version` must report the installed package
    version derived from metadata, not a hardcoded string that silently froze
    at 0.1.0 while releases advanced."""
    from importlib.metadata import version

    import the_loop

    assert the_loop.__version__ == version("the-loopy-one")
    assert the_loop.__version__ != "0.1.0"


def test_pyyaml_is_a_required_runtime_dependency():
    """Regression for issue #97: PyYAML must be a REQUIRED dependency, not the
    `[config]` extra it used to be. As an extra, a plain `pip install
    the-loopy-one` produced a CLI whose every YAML read degraded to empty with
    the *cause* logged at debug or not at all, so `poll` exited with "no polling
    sources configured" pointing at a file that listed sources. See decision-038.

    The `config` extra is kept as a deprecated no-op so a pinned
    `pip install "the-loopy-one[config]"` does not start warning; it must not be
    what pulls PyYAML in.
    """
    from importlib.metadata import distribution, requires

    pyyaml = [r for r in (requires("the-loopy-one") or []) if r.startswith("pyyaml")]
    assert pyyaml, "the-loopy-one must declare a pyyaml requirement"
    assert len(pyyaml) == 1, f"pyyaml declared more than once: {pyyaml}"
    assert "extra ==" not in pyyaml[0], (
        f"pyyaml is still gated behind an extra: {pyyaml[0]!r}"
    )
    assert ">=6" in pyyaml[0], f"the pyyaml floor moved unintentionally: {pyyaml[0]!r}"
    # The extra survives (so the old install line keeps working) but is empty.
    assert "config" in (
        distribution("the-loopy-one").metadata.get_all("Provides-Extra") or []
    )


def test_version_output_carries_package_version(capsys):
    """The `--version` flag prints `the-loop <version>` using the derived
    version, so the reported string tracks the installed package."""
    import the_loop

    with pytest.raises(SystemExit):
        main(["--version"])
    out = capsys.readouterr().out
    assert out.strip() == f"the-loop {the_loop.__version__}"


def test_missing_command_errors():
    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code != 0


def test_verify_signature_none_without_secret():
    assert verify_signature(None, b"body", "sha256=whatever") is None


def test_verify_signature_roundtrip():
    secret = "s3cret"
    body = b'{"hello":"world"}'
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    good = "sha256=" + digest
    assert verify_signature(secret, body, good) is True
    assert verify_signature(secret, body, "sha256=deadbeef") is False
    assert verify_signature(secret, body, None) is False


def test_make_handler_returns_class():
    handler = make_handler(path="/gh-webhook", secret=None)
    assert isinstance(handler, type)


# -- scenarios command -------------------------------------------------------


def test_scenarios_is_registered():
    names = {c.name for c in iter_commands()}
    assert "scenarios" in names


def test_extract_python_docstring_scenarios():
    text = (
        '"""\n'
        "Feature: Checkout pricing\n"
        "Requirement: docs/specs/issue-11/requirements.md#R2\n"
        "\n"
        "Scenario: Cart total includes regional tax\n"
        "    Given a cart with one $10.00 item\n"
        "    When priced in a 10% tax region\n"
        "    Then the total is $11.00\n"
        '"""\n'
    )
    scenarios = extract_from_text(text, file="t.py")
    assert len(scenarios) == 1
    s = scenarios[0]
    assert s.feature == "Checkout pricing"
    assert s.scenario == "Cart total includes regional tax"
    assert s.requirement == "docs/specs/issue-11/requirements.md#R2"
    assert len(s.steps) == 3


def test_extract_js_block_comment_and_requirement_after_scenario():
    text = (
        "/*\n"
        " * Feature: Auth\n"
        " * Scenario: Login with a valid token\n"
        " *   Requirement: docs/specs/issue-11/requirements.md#R1\n"
        " *   Given a valid token\n"
        " *   Then access is granted\n"
        " */\n"
    )
    scenarios = extract_from_text(text)
    assert len(scenarios) == 1
    assert scenarios[0].feature == "Auth"
    assert scenarios[0].requirement.endswith("#R1")


def test_feature_carries_across_scenarios():
    text = "Feature: Wallet\nScenario: A\n  Given x\nScenario: B\n  Then y\n"
    scenarios = extract_from_text(text)
    assert [s.scenario for s in scenarios] == ["A", "B"]
    assert all(s.feature == "Wallet" for s in scenarios)


def test_python_code_after_a_docstring_is_not_a_step():
    text = (
        "def test_retry():\n"
        '    """\n'
        "    Feature: Retry\n"
        "    Scenario: a failed event is retried\n"
        "        Given a failed event\n"
        "        Then it is retried\n"
        '    """\n'
        "    assert (ready\n"
        "        and event_id in failed\n"
        '        and record["status"] == "pending")\n'
        "    when = 1\n"
        "    then = 2\n"
    )
    [s] = extract_from_text(text)
    assert s.steps == ["Given a failed event", "Then it is retried"]


def test_a_closer_on_the_last_step_line_keeps_that_step():
    text = (
        'def test_x():\n    """Feature: F\n    Scenario: S\n'
        '        Then it holds"""\n    and_more = x\n    and y\n'
    )
    [s] = extract_from_text(text)
    assert s.steps == ["Then it holds"]


def test_a_one_line_docstring_scenario_takes_no_steps_from_code():
    text = 'def test_x():\n    """Scenario: S"""\n    then = 1\n'
    [s] = extract_from_text(text)
    assert s.steps == []


def test_js_code_after_a_block_comment_is_not_a_step():
    text = (
        "/**\n"
        " * Feature: Auth\n"
        " * Scenario: Login with a valid token\n"
        " *   Given a valid token\n"
        " *   Then access is granted\n"
        " */\n"
        "it('logs in', () => {\n"
        "  const ok = valid\n"
        "    and granted;\n"
        "  then(done);\n"
        "});\n"
    )
    [s] = extract_from_text(text)
    assert s.steps == ["Given a valid token", "Then access is granted"]


def test_go_code_after_a_line_comment_run_is_not_a_step():
    text = (
        "// Feature: Ledger\n"
        "// Scenario: a posted entry balances\n"
        "//   Given an empty ledger\n"
        "//   When an entry is posted\n"
        "//   Then debits equal credits\n"
        "func TestLedger(t *testing.T) {\n"
        "\twhen := time.Now()\n"
        "\tthen := when.Add(1)\n"
        "}\n"
    )
    [s] = extract_from_text(text)
    assert s.steps == [
        "Given an empty ledger",
        "When an entry is posted",
        "Then debits equal credits",
    ]


def test_python_code_after_a_hash_comment_run_is_not_a_step():
    text = "# Feature: F\n# Scenario: S\n#   Given g\ndef test_s():\n    then = 1\n"
    [s] = extract_from_text(text)
    assert s.steps == ["Given g"]


def test_failure_mode_before_a_scenario_carries_to_it_beside_its_requirement():
    text = (
        '"""\n'
        "Feature: Assignment\n"
        "Requirement: docs/specs/issue-11/requirements.md#R3\n"
        "FailureMode: obs/fmea.yaml#assignment-rejected-4xx\n"
        "\n"
        "Scenario: a deterministic rejection is attempted once, then escalated\n"
        "    Given the assignment service answers 400, 404 or 422\n"
        "    When the workflow requests an assignment\n"
        "    Then the request is sent exactly once\n"
        '"""\n'
    )
    [s] = extract_from_text(text)
    assert s.failure_mode == "obs/fmea.yaml#assignment-rejected-4xx"
    assert s.requirement == "docs/specs/issue-11/requirements.md#R3"
    assert len(s.steps) == 3


def test_failure_mode_inside_a_scenario_attaches_to_the_open_one():
    text = (
        "// Feature: Queue\n"
        "// Scenario: A\n"
        "//   failure mode: obs/fmea.yaml#queue-full\n"
        "//   Given x\n"
        "// Scenario: B\n"
        "//   Then y\n"
    )
    a, b = extract_from_text(text)
    assert a.failure_mode == "obs/fmea.yaml#queue-full"
    assert b.failure_mode == ""


def test_failure_mode_keyword_is_case_insensitive():
    text = "Feature: F\nFAILUREMODE: r.yaml#x\nScenario: S\n  Given g\n"
    [s] = extract_from_text(text)
    assert s.failure_mode == "r.yaml#x"


def test_a_feature_resets_a_carried_failure_mode():
    text = "FailureMode: r.yaml#x\nFeature: F\nScenario: S\n  Given g\n"
    [s] = extract_from_text(text)
    assert s.failure_mode == ""


def test_scenario_dict_carries_its_failure_mode():
    [s] = extract_from_text("Feature: F\nFailureMode: r.yaml#x\nScenario: S\n")
    assert s.as_dict()["failure_mode"] == "r.yaml#x"


def _scenario_row(**over):
    row = {
        "feature": "F",
        "scenario": "S",
        "requirement": "",
        "failure_mode": "",
        "steps": [],
        "file": "t.py",
        "line": 3,
    }
    row.update(over)
    return row


def test_table_and_markdown_omit_the_failure_mode_column_when_none_has_one():
    from the_loop.commands.scenarios import render_markdown, render_table

    rows = [_scenario_row()]
    assert "Failure mode" not in render_table(rows)
    header = render_markdown(rows).splitlines()[0]
    assert header == "| # | Feature | Scenario | Requirement | Location |"


def test_table_and_markdown_show_the_failure_mode_column_when_any_has_one():
    from the_loop.commands.scenarios import render_markdown, render_table

    rows = [_scenario_row(failure_mode="r.yaml#x"), _scenario_row(scenario="T")]
    table = render_table(rows)
    assert "Failure mode" in table and "r.yaml#x" in table
    lines = render_markdown(rows).splitlines()
    assert lines[0] == (
        "| # | Feature | Scenario | Requirement | Failure mode | Location |"
    )
    assert lines[2] == "| 1 | F | S | — | r.yaml#x | t.py:3 |"
    assert lines[3] == "| 2 | F | T | — | — | t.py:3 |"


def test_scenarios_command_json_names_each_failure_mode(tmp_path, capsys):
    (tmp_path / "x_integration.py").write_text(
        '"""\nFeature: F\nFailureMode: r.yaml#x\nScenario: S\n  Given g\n"""\n'
    )
    rc = main(
        ["scenarios", "--root", str(tmp_path), "--glob", "*.py", "--format", "json"]
    )
    assert rc == 0
    [item] = json.loads(capsys.readouterr().out)
    assert item["failure_mode"] == "r.yaml#x"


def test_collect_scenarios_from_fixture():
    scenarios = collect_scenarios(FIXTURES, ["*integration*.py"], display_root=FIXTURES)
    titles = {s.scenario for s in scenarios}
    assert "Cart total includes regional tax" in titles
    assert "Free shipping over the threshold" in titles


def test_scenarios_command_json_output(capsys):
    rc = main(
        [
            "scenarios",
            "--root",
            str(FIXTURES),
            "--glob",
            "*integration*.py",
            "--format",
            "json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert any(
        item["scenario"] == "Cart total includes regional tax" for item in payload
    )


def test_scenarios_command_table_output(capsys):
    rc = main(["scenarios", "--root", str(FIXTURES), "--glob", "*integration*.py"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Feature" in out and "Scenario" in out
    assert "Checkout pricing" in out


def test_scenario_globs_are_the_callers_or_the_defaults(tmp_path):
    """The CLI reads no harness config (issue-352): a repository's
    `testing.integrationTestGlobs` is the agent's to read and pass as `--glob`.

    Glob resolution lives in the core facade (issue-161), so the report names the
    globs it searched and every surface reads the same answer.
    """
    from the_loop.core import repo as core_repo
    from the_loop.scenarios import DEFAULT_GLOBS

    cfg_dir = tmp_path / ".the-loop"
    cfg_dir.mkdir()
    (cfg_dir / "harness-config.yaml").write_text(
        "testing:\n  integrationTestGlobs: [ignored/**/*.py]\n"
    )

    # nothing passed -> the built-in set, whatever the checkout's config says
    assert core_repo.scenarios(str(tmp_path))["globs"] == list(DEFAULT_GLOBS)

    # an explicit list is used verbatim
    assert core_repo.scenarios(str(tmp_path), globs=["cli/**/*.py"])["globs"] == [
        "cli/**/*.py"
    ]
