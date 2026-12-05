---
type: evidence
workItem: "issue-564"
---

# T8 — abuse cases

Run at commit `d49ac7f7`.

```sh
cd cli && uv run python -m pytest -v tests/test_respawn_checkout_integration.py tests/test_respawn_checkout.py -k "retried or another_repository or trust"
```

| Case | Test | Result |
|---|---|---|
| A1 — a comment flood on a cleaned-up item does not loop | `test_a_failed_respawn_is_not_retried_and_each_event_posts_one_comment`: a repeated delivery is handled once; a new event tries again; one comment per event | PASSED |
| A2 — a payload naming another repository does not redirect the clone | `test_a_payload_naming_another_repository_does_not_change_the_checkout`: the workspace is asked for `octo/repo`, no branch | PASSED |
| A3 — no trust entry for a path that does not exist | `test_trust_is_not_written_or_reported_for_a_missing_directory` (plus the unchanged existing-directory case) | PASSED |

```text
4 passed, 8 deselected in 0.23s
```
