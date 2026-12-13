---
type: evidence
workItem: "issue-568"
---

# Documentation: the code walkthrough

Every document below was written or changed in this pull request. The capability doc
and the two references were corrected again after each review round, so they describe
the code as it is at the end of the rounds. No separate reader checked the documents
against the code; the docs and parity tests ran (102 passed) and markdownlint is clean.

## Capability docs

| Capability doc | What changed | History row |
|----------------|--------------|-------------|
| `docs/capabilities/code-walkthrough.md` | New capability: what the CLI extracts, what the agent writes, the page, how it stays current, the briefing, security rules, known limits | issue-568 row added |
| `docs/capabilities/process-graph.md` | The `code-walkthrough` node in both loops and the `walkthrough-current` hook on three nodes | issue-568 row added |
| `docs/capabilities/spec-workflow.md` | The reviewer briefing lives in the walkthrough when the phase is selected; the description keeps the card, the score and a link | issue-568 row added |
| `docs/capabilities/cli.md` | The `walkthrough` command group; the turn-end check of `sessions stop-check` | issue-568 row added |
| `docs/capabilities/interactive-sessions.md` | A stale page refuses the end of a turn | issue-568 row added |
| `docs/capabilities/control-plane.md` | The route and MCP tool that write the description block | issue-568 row added |
| `docs/capabilities/prompts-and-strings.md` | The `walkthrough/` prompt area and the new strings | issue-568 row added |
| `docs/capabilities/capabilities.md` | The new capability in the index | — |

## Documentation

| Document | What changed |
|----------|--------------|
| `docs/cli/commands/walkthrough.md` | New reference page for `walkthrough build`, `status` and `link` |
| `docs/cli/commands/sessions.md` | `stop-check` checks the walkthrough first |
| `docs/cli/commands/critic.md` | How long `critic run` waits for the service |
| `docs/cli/commands/index.md`, `docs/reference/commands.md`, `docs/.vitepress/config.mts` | The new command and capability in the indexes and the sidebar |
| `docs/api-specs/openapi/the-loop.v1.yaml` | The `walkthrough-block` operation |
| `docs/decisions/decision-161.md`, `decision-162.md`, `decision-163.md`, `decisions.md` | The parser as a required dependency; the digest that decides whether a page is current; the rebuild at the end of a turn |
| `commands/code-walkthrough.md` | New plugin command |
| `commands/execute-tasks.md`, `commands/work-on.md` | The briefing goes in the walkthrough when the phase is selected |
| `skills/the-loop/SKILL.md`, `skills/the-loop/reference/workflow.md`, `skills/the-loop/reference/walkthrough.md` | The phase in the operating model; the new reference for writing notes |
| `skills/the-loop/templates/pr-briefing.md` | Where the briefing goes with and without a walkthrough |
| `README.md` | The command in the CLI block |

## Not written

- No learning was recorded under `docs/learnings/`.
- The spec-chain Claude doc is behind the files: its `tasks.md` and `testing-plan.md`
  tabs do not show the ticks and results, and the status lines of three tabs do not say
  "approved". The markdown files are the source of truth.
