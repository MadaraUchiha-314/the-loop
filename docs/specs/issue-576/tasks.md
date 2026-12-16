---
type: tasks
phase: tasks-breakdown
workItem: "issue-576"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Tasks: one repository, three names, on GitHub Enterprise

> The last spec artifact (bugfix → design → testing plan → tasks). Derived from
> [`design.md`](design.md) and [`testing-plan.md`](testing-plan.md).

## The short version

Nine tasks in one repository. Tasks 1 and 2 build the two shared steps (the repository
resolver and the folder lookup). Tasks 3 to 6 move each caller onto them: the runtime
that every `graph` verb and the daemon build, the `pr-spec-current` gate,
`await-inner-loops`, and the review scope. Task 7 fixes the smaller defects that the
shared steps do not fix by themselves. Tasks 8 and 9 are the documents and the whole
suite.

The risk is in tasks 1 and 5: task 1 is the trust boundary (a foreign host must be
refused), and task 5 decides when the outer gate releases. Every task writes its
failing test first.

All code lands in this repository, so no other repository is declared.

## Task list

- [x] 1. Repository resolver
  - One step that takes a name and the deployment's host and returns `owner/repo`, or
    refuses. Reuse the existing `[host/]owner/repo` grammar.
  - _Depends on:_ none
  - _Requirements:_ 1.1, 1.8, A1, A2, A3, A4
  - _Test:_ T1 and T8 — `tests/test_repo_names.py` resolver and abuse cases (red→green)
- [x] 2. Folder lookup
  - One step that lists the candidate folders for a pull request and returns the one
    that holds state, else the first. It replaces the gate's own two-folder list.
  - _Depends on:_ 1
  - _Requirements:_ 1.5, 2.1, 2.4
  - _Test:_ T1 — `tests/test_repo_names.py` lookup cases (red→green)
- [x] 3. Runtime build uses both steps
  - The runtime resolves `--pr-repo` and the origin name, treats an origin match as no
    qualifier, takes its state folder from the lookup, and builds the pull request's
    ref from the short name. The daemon's lock folder and the recorded state path use
    the same answer. `graph pr-spec` calls the API with the short name.
  - _Depends on:_ 2
  - _Requirements:_ 1.2, 1.3, 1.5, 4.3, 4.4, A1
  - _Test:_ T2 — scenarios "recorded with the host spelling", "origin's pull request
    named with --pr-repo", "every graph verb reaches the same folder", "graph skip
    posts its audit comment"; T8 — "a repository on another host is refused";
    T10 — "state written by 21.2.1 is still used" (red→green)
- [x] 4. `pr-spec-current` gate uses both steps
  - The gate resolves the repository from the pull request's ref, searches every
    candidate for the record and the declared skip, and prints the short spelling in
    its command.
  - _Depends on:_ 2
  - _Requirements:_ 1.4, 1.7
  - _Test:_ T2 — scenarios "recorded with the short spelling is found by its gate",
    "the command a gate message prints succeeds as printed" (red→green)
- [x] 5. `await-inner-loops` groups folders by pull request
  - Folders that name the same pull request are one loop. The loop is finished only
    when every state file in the group is. The message names every folder of an
    unfinished group. A declared repository is matched to its group.
  - _Depends on:_ 1
  - _Requirements:_ 1.6, 2.2, 2.3, A5
  - _Test:_ T2 — "a declared repository is matched to a loop the daemon started";
    T10 — "two folders for one pull request hold the gate and are both named";
    T8 — A5 cases (red→green)
- [x] 6. Review scope reads a host-qualified folder
  - The work-item review's pull-request suggestions name the right owner and
    repository for a `host__owner__repo` folder.
  - _Depends on:_ 1
  - _Requirements:_ 1.2
  - _Test:_ T2 — "the work-item review names the right repository for a
    host-qualified folder" (red→green)
- [x] 7. The smaller defects
  - `graph complete --pr` on a loop with no state names `graph advance` and writes
    nothing, the lock file included. The citation reader skips HTML comments. The
    `derive-pr-spec` command's last step names both commands. The messages are in
    `cli/the_loop/strings/en.json`.
  - _Depends on:_ 3
  - _Requirements:_ 4.1, 4.2, 4.5
  - _Test:_ T2 — "graph complete on a loop that has not started writes nothing",
    "a citation inside the template's comment is not read" (red→green)
- [x] 8. Documents
  - `docs/capabilities/process-graph.md` states the one-name rule, the candidate
    folders and the two-folder message, with a history row. A decision record under
    `docs/decisions/` logs the short spelling as the one written to disk.
  - _Depends on:_ 3, 4, 5
  - _Requirements:_ 1.1, 2.1
  - _Test:_ T12 — `make lint` (markdown)
- [x] 9. Whole suite
  - _Depends on:_ 1, 2, 3, 4, 5, 6, 7, 8
  - _Requirements:_ 1.8, 3.1, 3.2, 3.3
  - _Test:_ T12 — `make check`; the existing multi-repository tests pass with no edit
    to their assertions

## Dependency graph (DAG)

```mermaid
flowchart LR
  T1["1 resolver"] --> T2["2 folder lookup"]
  T2 --> T3["3 runtime build"]
  T2 --> T4["4 pr-spec-current"]
  T1 --> T5["5 await-inner-loops"]
  T1 --> T6["6 review scope"]
  T3 --> T7["7 smaller defects"]
  T3 --> T8["8 documents"]
  T4 --> T8
  T5 --> T8
  T6 --> T9["9 whole suite"]
  T7 --> T9
  T8 --> T9
```

## Checkpoints

- After task 2: `cd cli && uv run python -m pytest -q tests/test_repo_names.py`.
- After tasks 3, 4 and 5 each: the new integration file plus
  `tests/test_graph_multirepo_integration.py tests/test_pr_spec.py tests/test_pr_spec_integration.py tests/test_graph_repos.py tests/test_graph_loops.py`.
- After task 9: `make check`.

Each task's commit carries its test and records the red→green transition.

## Review comments
