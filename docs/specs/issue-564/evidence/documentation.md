---
type: evidence
workItem: "issue-564"
---

# Documentation: a respawn re-prepares a missing checkout

## Capability docs

| Capability doc | What changed | History row |
|----------------|--------------|-------------|
| [`docs/capabilities/interactive-sessions.md`](../../../capabilities/interactive-sessions.md) | Two new rules under *Current behaviour*: a respawn whose recorded checkout is gone prepares it again (same repository and slug, the session's own ref, the pull request's branch when the event is in that repository) or fails visibly (`session.respawn_failed`, one comment, no retry); the tmux runner refuses a missing working directory. One sentence in the trust rule: a missing directory is never trusted and never reported as `workspace.trusted` | `issue-564` row added |

## Documentation

| Document | What changed |
|----------|--------------|
| [`skills/the-loop/reference/observability.md`](../../../../skills/the-loop/reference/observability.md) | *Why did nothing get respawned?* names `session.respawn_failed` and `workspace.prepared` with `respawn: true` |
| `cli/the_loop/strings/en.json` | The event-type descriptions of `session.respawn_failed` (new) and `workspace.prepared` (`respawn` field), and the comment text, added with the code |

`README.md` and the guides are unchanged: neither describes the respawn path. The
`routing.tmux.resumeOnRespawn` option's reference is unchanged: the option's meaning
did not change. No decision record is added: the change applies issue-80/issue-89
(respawn) and issue-76 (the workspace) and decides nothing new about either. The
ticket's suggestion to refuse `sessions cleanup` while a pull request is open is out of
scope (`bugfix.md` § Out of scope).
