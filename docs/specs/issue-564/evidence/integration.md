---
type: evidence
workItem: "issue-564"
---

# T2 — integration: the respawn path

Run at commit `d49ac7f7` with `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and
`THE_LOOP_CLI_CONFIG` unset. The first scenario clones a real local bare repository
through a real `Workspace` (git `insteadOf` maps `https://github.com/octo/repo.git` to
it); the others use a recording workspace stub. The tmux double records whether each
spawn's directory existed.

```sh
cd cli && uv run python -m pytest -v tests/test_respawn_checkout_integration.py
```

| Scenario | Requirement | Result |
|---|---|---|
| A respawn after cleanup prepares the checkout again before the harness starts | 1.1, 1.4, 5.1 | PASSED |
| A pull request event in the session's own repository checks out its head branch | 1.2, 1.3 | PASSED |
| A payload naming another repository does not change the checkout | 1.2, A2 | PASSED |
| A prepared directory that differs from the record is used and recorded | 1.5 | PASSED |
| A respawn whose checkout exists runs exactly as before | 1.6 | PASSED |
| Without a workspace root a respawn with no checkout fails visibly | 2.1–2.4 | PASSED |
| A workspace failure fails the respawn visibly | 2.1–2.4 | PASSED |
| A session whose repository cannot be named fails visibly | 2.1–2.4 | PASSED |
| A failed respawn is not retried and each event posts one comment | 2.4, A1 | PASSED |
| A pull request's own session that cannot respawn tells the work item's session | 2.5 | PASSED |

```text
10 passed in 0.56s
```

**Changed from the plan:** the plan said a real `Workspace` over a bare repository for
the integration scenarios. Only the reported scenario uses it; the rest use a stub
that records its arguments or raises, because they test what the dispatcher asks
for, and the git work is covered by the workspace's own tests. The "another
repository" and "pull request endpoint" scenarios call the respawn directly: the
router would not deliver such a payload to that session, but the respawn must not
trust it if one did.

## Added by the reviews

Three scenarios were added after the run above, each red without its fix (checked by
mutation) and green at `4b959a2e`:

| Scenario | From | Result |
|---|---|---|
| A pull request's own session in its work item's repository requires its branch | self-review R1-2 | PASSED |
| A filesystem error while preparing the checkout fails the respawn visibly | critic C1 | PASSED |
| Text from git in the comment cannot render as a mention or a link | security SEC1 | PASSED |

```text
tests/test_respawn_checkout_integration.py tests/test_respawn_checkout.py: 15 passed
```
