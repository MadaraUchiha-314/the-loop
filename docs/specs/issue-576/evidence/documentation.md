---
type: evidence
workItem: "issue-576"
---

# Documentation: one repository, three names, on GitHub Enterprise

## Capability docs

| Capability doc | What changed | History row |
|----------------|--------------|-------------|
| [`process-graph.md`](../../../capabilities/process-graph.md) | Two rules under "The loops run in named places when the work spans repositories": one repository name resolves to one folder, and state an earlier version wrote is read where it is. One sentence on `graph complete --pr` for a loop that has not started | issue-576 |

## Documentation

| Document | What changed |
|----------|--------------|
| [`commands/derive-pr-spec.md`](../../../../commands/derive-pr-spec.md) | The last step names `graph advance` for a loop that has not started, and says `--pr-repo` takes either spelling |
| [`docs/decisions/decision-166.md`](../../../decisions/decision-166.md) and the index | New record: the short `owner/repo` is the spelling written under `pr-loops/` |
| README, docs site, operating-model skill | No change. They show `--pr-repo owner/repo`, which is still the spelling the-loop prints and writes |
