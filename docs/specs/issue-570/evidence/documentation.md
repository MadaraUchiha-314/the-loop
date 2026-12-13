---
type: evidence
workItem: "issue-570"
---

# Documentation: the trust step also trusts the repository root of the spawn directory

## Capability docs

| Capability doc | What changed | History row |
|----------------|--------------|-------------|
| [`interactive-sessions.md`](../../../capabilities/interactive-sessions.md) | The pre-spawn rule now says the repository root of the spawn directory is trusted under both scopes, how it is found, and the two guards | issue-570 |
| [`webhook-triggers.md`](../../../capabilities/webhook-triggers.md) | The dispatcher's pre-seed rule names the repository root | issue-570 |
| [`standing-sessions.md`](../../../capabilities/standing-sessions.md) | A standing session whose `cwd` is a worktree or a subdirectory gets its repository root pre-trusted | issue-570 |

## Documentation

| Document | What changed |
|----------|--------------|
| `cli/the_loop/schemas/cli-config.schema.json` and its copy `.the-loop/cli-config.schema.json` | The description of `routing.harnessTrust.scope` says the repository root is trusted under both values |
| `skills/the-loop/templates/cli-config.yaml`, `.the-loop/cli-config.yaml` | The same, in the comment above `scope` |
| [`docs/decisions/decision-165.md`](../../../decisions/decision-165.md) and the index | New decision record; revises decision-052 |

The README and the operating-model skill do not describe which trust keys are written,
so they did not change.
