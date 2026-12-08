---
type: evidence
workItem: issue-566
---

# Final validation: save a work item on one machine and resume it on another

Summarised from the executed verification in
[`testing-plan.md`](../testing-plan.md) § Verification results, run at commit
`66650a97` after the review rounds. Every activity passed. The whole suite gave 8941
passed, 2 skipped, 0 failed.

Two things in the proof are fakes, in every automated row and in the manual move: the
ticket provider (an in-memory or file-backed store of comments with authors, editors and
change times) and tmux with the harness. Git is real, with a local bare repository as
the remote. Nothing was run against live GitHub or Jira, or with a real harness.

## Final validation evidence

| Acceptance criterion | How it was proved | Where |
|----------------------|-------------------|-------|
| R1 — the `checkpoint` command group, `--all`, usage errors, exit codes, GitHub and Jira refs | Unit tests of selection, usage errors and per-item results; the manual move ran each verb through the real CLI entry point | [unit.md](unit.md), [manual-move.md](manual-move.md) |
| R2 — `save` pauses, commits, pushes, never forces, is repeatable, and reports per checkout | Scenarios "save then resume on a machine that has never seen the item", "save is repeated after a rejected push", "the harness writes after the turn wait ran out, and save reports the checkout" | [integration.md](integration.md) |
| R3 — the checkpoint commit is ordinary, attributed and recognised by its trailer alone | Unit tests of the trailer; the manual move shows the commit and both trailers on the two machines | [unit.md](unit.md), [manual-move.md](manual-move.md) |
| R4 — one ownership comment, edited in place, trusted by author and editor, on both providers | Unit tests of the format on GitHub and Jira; scenarios "the first session start creates the ownership comment and later changes edit it in place" and "a second ownership comment by an authorized user is seen at the next event" | [unit.md](unit.md), [integration.md](integration.md) |
| R5 — a saved item takes no event, shows as saved, survives a restart, and replays nothing | Scenario "a saved item drops events and survives a daemon restart"; `sessions list` in the manual move | [integration.md](integration.md), [manual-move.md](manual-move.md) |
| R6 — `resume` on a new machine and on the same one, per pull request, with no local work lost | Nine `resume` scenarios, among them "resume fails at one checkout and no session receives a prompt" and "resume refuses a local checkout with work the remote lacks" | [integration.md](integration.md) |
| R7 — take-over, and the old machine stands down at its next event and at daemon start | Scenarios "take-over, then the old machine starts its daemon and stands down", "the old machine stays up and stands down at its next event", "ownership cannot be read, so nothing is delivered"; the take-over leg of the manual move | [integration.md](integration.md), [manual-move.md](manual-move.md) |
| R8 — `show` reports and changes nothing | Scenario "show reports the lease and the local state and changes nothing", which compares the state file's bytes and counts provider writes | [integration.md](integration.md) |
| R9 — the documentation | The docs and writing parity tests in `make check`; the list of changed documents | [verification.md](verification.md), [documentation.md](documentation.md) |
| R10 — the same verbs over the HTTP API, as MCP tools and in the SDK | Contract and SDK parity tests; scenarios "save and resume over the HTTP API give the result of the CLI verbs", "the MCP tools save, show and resume, and refuse a take-over", "the CLI verb runs through a running service and in-process without one" | [contract.md](contract.md), [integration.md](integration.md) |
| Security — abuse cases 1 to 10 and the fail-closed rules | One negative test or more per case, and 163 further tests added by the review rounds | [security-tests.md](security-tests.md), [security-review.md](security-review.md) |
| Migration — an item from before this change | The two migration cases: an item with no ownership comment gets one and keeps working; an old local state file is checked, not refused | [integration.md](integration.md) |
| Non-functional — the repository gate | `make check`: lint, format, types, config validation, markdownlint and the whole suite | [verification.md](verification.md) |

## What the proof does not cover

- No run against live GitHub or Jira. The GitHub editor lookup, the Jira comment edit
  and the comment listing by change time are exercised against fakes only.
- No run with a real harness. Starting Claude Code or Codex with no first prompt, which
  `resume` relies on, is tested at the level of the command line that is built.
- `the-loop scenarios` could not render the scenario table for these test files, so the
  table in `integration.md` was built from the tests' docstrings.
