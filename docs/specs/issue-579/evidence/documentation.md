---
type: evidence
workItem: "github:MadaraUchiha-314/the-loop#579"
---

# Documentation: import-handoff keeps declared skips on a shape finding

## Capability docs

| Capability doc | What changed | History row |
|----------------|--------------|-------------|
| `docs/capabilities/process-graph.md` | The `import-handoff` rule now separates an integrity failure (demotes) from a missing or empty section (kept, recorded under `handoff.shapeFindings`, one comment). The `current-state.md` opt-in selection is stated for integrity failures only | issue-579 |
| `docs/capabilities/spec-workflow.md` | The handoff paragraph says an intact file short of a section is kept and reported | issue-579 |

## Documentation

| Document | What changed |
|----------|--------------|
| `skills/the-loop/reference/observability.md` | New event `handoff.shape_findings`; `handoff.demoted` no longer lists a failed section check |
| `cli/the_loop/strings/en.json` | The same two event descriptions, and the text of the new comment |

The README, the handoff skill and `docs/capabilities/cli.md` describe no shape
demotion, so they are unchanged: `handoff import` still refuses only a file whose
hash does not verify.
