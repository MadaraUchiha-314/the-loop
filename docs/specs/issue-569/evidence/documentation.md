---
type: evidence
workItem: "issue-569"
---

# Documentation: concurrent spawns for one repository race on the shared clone

## Capability docs

| Capability doc | What changed | History row |
|----------------|--------------|-------------|
| `docs/capabilities/webhook-triggers.md` | History row for the clone lock, the staged clone and the shared-clone repair | issue-569 |

## Documentation

| Document | What changed |
|----------|--------------|
| `docs/config/cli/routing-options.md` | Under `workspace.strategy`: the lock file, the staging folder, the bounded wait and the in-place repair of a shared clone, and that both hidden directories are safe to delete while no spawn runs |
