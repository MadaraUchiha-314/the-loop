# `scenarios`

The table of Gherkin scenarios the integration tests cover — so "what is actually tested?"
is a question you can answer without running anything.

```bash
the-loop scenarios [--root .] [--glob PATTERN ...] [--format table|markdown|json]
```

## What it reads

the-loop requires every integration test to carry a Gherkin-syntax docstring naming the
scenario under test:

```python
def test_unauthorized_comment_is_dropped():
    """
    Feature: Authorized-actor guard
    Scenario: A comment from an unlisted login is dropped before dispatch
      Given a receiver with authorizedUsers: [maintainer]
      When a comment authored by stranger arrives
      Then no dispatch happens and the drop reason is unauthorized-actor
    Requirement: docs/specs/issue-15/requirements.md#R4
    """
```

`scenarios` scans for those docstrings and presents them as a table. The optional
`Requirement:` line links the scenario back to the `requirements.md` it proves.

The optional `FailureMode:` line (or `Failure mode:`, any case) links the scenario to a
row of a failure-mode register — the register's path and the row's `id`:

```text
Feature: Assignment
FailureMode: obs/fmea.yaml#assignment-rejected-4xx

Scenario: a deterministic rejection is attempted once, then escalated
    Given the assignment service answers 400, 404 or 422
    When the workflow requests an assignment
    Then the request is sent exactly once
```

Both lines attach the same way: before a `Scenario:` they carry to it, inside a scenario
they attach to the open one, and a `Feature:` clears them. A scenario can carry both.

**Language-agnostic**: Python docstrings, JS/TS block comments and Go comments all work.
A scenario's steps are read only from the block its `Scenario:` line sits in: a docstring
or block comment ends at its closer, and a run of `#` or `//` line comments ends at the
first line that is not one, so test code that starts with `and`, `when` or `then` is never
taken for a step.

## Flags

| Flag | Default | Meaning |
|------|---------|---------|
| `--root` | `.` | Project root to scan. |
| `--glob PATTERN` | see below | Glob for integration-test files. Repeatable. |
| `--format` | `table` | `table`, `markdown` or `json`. |

### Glob resolution order

1. `--glob` (repeatable), else
2. built-in defaults covering common layouts.

The repository's `testing.integrationTestGlobs` (in its
[harness config](/config/harness-config)) is the **agent's** to read and pass as
`--glob`: the CLI reads no harness config
([issue #352](https://github.com/MadaraUchiha-314/the-loop/issues/352)).

## Formats

- **`table`** — for a human at a terminal.
- **`markdown`** — a GitHub-flavoured table, for pasting into a PR briefing.
- **`json`** — machine-readable; includes each scenario's steps and its `file:line`.
  Every item carries `requirement` and `failure_mode` (empty strings when absent).

`table` and `markdown` add a **Failure mode** column only when at least one scenario
carries a `FailureMode:` line, so a repository that uses none sees the same columns as
before.

```bash
the-loop scenarios --format markdown >> pr-briefing.md
```

When no scenarios are found, `table` and `markdown` warn with the root and globs they
searched — an empty table and a bad glob look identical otherwise. `json` stays silent, so
it remains parseable.

## Why it exists

A coding-agent harness needs to know what is covered before it decides what to write. Making
that queryable — rather than something you learn by reading every test file — is what keeps
"add a test for this" from meaning "add a duplicate test for this".

## See also

- [testing reference](/operating-model/reference/testing) — the docstring convention.
- [testing & contracts](/capabilities/testing-and-contracts) — the capability doc.
