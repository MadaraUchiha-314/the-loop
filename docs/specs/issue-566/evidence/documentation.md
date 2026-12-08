---
type: evidence
workItem: issue-566
---

# Documentation: save a work item on one machine and resume it on another

Every document below was checked against the code after the review rounds, by a reader
who compared each statement with the implementation, and corrected where it was stale.

## Capability docs

| Capability doc | What changed | History row |
|----------------|--------------|-------------|
| `docs/capabilities/interactive-sessions.md` | New section on ownership, the saved state and standing down: the ownership comment, who is trusted to write it, when an instance checks it, and what a saved or stood-down instance does | issue-566 row added |
| `docs/capabilities/instances.md` | New section on ownership of a work item: the instance name in the lease, the `default` name of an unnamed instance, the refusal of an untrusted host, take-over | issue-566 row added |
| `docs/capabilities/cli.md` | The `checkpoint` command group; the session verbs' refusal for a saved or stood-down item | issue-566 row added |
| `docs/capabilities/control-plane.md` | Three routes, three MCP tools and three SDK methods; their statuses; why the MCP tool cannot take an item over | issue-566 row added |
| `docs/capabilities/prompts-and-strings.md` | The prompt files and catalogue strings this work item added | issue-566 row added |

## Documentation

| Document | What changed |
|----------|--------------|
| `docs/cli/commands/checkpoint.md` | New reference page for `checkpoint save`, `resume` and `show` |
| `docs/cli/commands/sessions.md` | The Ownership column of `sessions list`; `reply`, `restart`, `start` and `resume` confirm ownership first |
| `docs/cli/commands/index.md`, `docs/.vitepress/config.mts` | The new command in the index and the sidebar |
| `docs/cli/state.md` | § Carrying state to another machine now describes the `checkpoint` verbs and what still travels only by the manual recipe; the local ownership record is classed as machine-local |
| `docs/sdk/reference.md` | `loop.checkpoint.save`, `resume` and `show` |
| `docs/api-specs/openapi/the-loop.v1.yaml` | The three operations, authored before the routes |
| `docs/decisions/decision-160.md`, `docs/decisions/decisions.md` | The decisions of this work item, the accepted risks, and the relation to decision-046 and decision-141 |

The README and the operating-model skill are unchanged: neither describes moving a work
item between machines, and no rule of the loop changed.
