<!-- Written per the `the-loop:writing` skill. -->

# Decision 161: The code walkthrough's parser is a required dependency

- **Status:** accepted
- **Date:** 2026-12-12
- **Deciders:** MadaraUchiha-314 (filed the issue, answered the brainstorm's questions
  and approved the requirements and the design on PR #571), the-loop (the design)
- **Work item:** [issue-568](https://github.com/MadaraUchiha-314/the-loop/issues/568)
  (PR #571)
- **Spec:** [`docs/specs/issue-568/`](../specs/issue-568/)
- **Related:** [decision-162](decision-162.md), [decision-163](decision-163.md)

## The short version

`the-loop walkthrough` reads source code with tree-sitter and one grammar per language
(Python, TypeScript, JavaScript, Java, Go). All six packages are required dependencies
of the CLI. They are not an optional extra.

The cost is six more packages in every install. A CI job proves they install from
prebuilt wheels, with no compiler, on every platform the CLI supports.

## Context

The walkthrough's structure — which declarations changed, who calls them — must come
from code, not from an agent's reading of it. That needs a real parser for each
language. The brainstorm proposed an optional extra, so that an install without the
walkthrough stayed small. The author answered on PR #571: "Don't make it an optional
install, that creates complications, just make it a required install."

## Decision

- tree-sitter and the five grammars are listed under `dependencies` in
  `cli/pyproject.toml`.
- The CI job `install` runs `pip install --only-binary ":all:" ./cli` on Linux x86-64,
  Linux arm64, macOS and Windows, with the oldest and the newest supported Python. The
  job fails when one platform would need a compiler.
- On every platform the job then parses one file per language. On the POSIX platforms it
  also runs the walkthrough tests, which include the test that the golden page has the
  same bytes everywhere.

## Alternatives considered

- **An optional extra.** Rejected by the author. Every code path and every gate would
  need a second behaviour for "the parser is absent", and a work item could pass on one
  machine and fail on another.
- **Each language's own tooling** (Python's `ast`, the TypeScript compiler, `go/parser`).
  Rejected: four runtimes to install, and four different tree shapes to walk.
- **Regular expressions.** Rejected: they cannot tell a declaration from text that looks
  like one, and a wrong edge misleads the reviewer.

## Consequences

- A language is added by adding one grammar package and one walk in `declarations.py`.
- A platform without wheels for these packages cannot install the CLI. The `install`
  job is what tells us before a release does.
