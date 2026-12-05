---
type: evidence
workItem: "issue-562"
---

# Unit tests: the room-owner lookup, the label and the message map

Run on commit `ca5d2928`.

## T1, T7: the lookup and its helpers

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG \
  uv run python -m pytest -q tests/test_channels_room_owner.py
```

```text
17 passed in 0.25s
```

The file covers the truth table of the lookup (a declared ref, a pull request bound by
the session records, one bound by the ledger only, one bound to a work item without a
room, a claim-only pull request, a plain issue, an unparsable ref), the fail-closed
paths (unreadable session records, unreadable portable records), the "no declaration,
no lookup" case of T7, the reply map (hit, miss, stale, unreadable, cap) and `unbind`.

The label cases run in `tests/test_channels_pr_room_integration.py` (see
[`integration.md`](integration.md)).

## Order of writing

The 13 lookup cases were written before `channels/roomowner.py` existed. The four
helper cases added later (the reply map and `unbind`) were written after the code they
cover. Two mutation runs stand in for their red run:

| Mutation | Result |
|---|---|
| The reply map always answers "no pull request" | 3 scenarios fail: both "reply reaches" scenarios and "names another pull request" |
| The move and the label are removed from the posting path | 9 scenarios fail, among them the label, the move, the stall note and the question |

Both mutations were reverted; the committed code is the unmutated code.
