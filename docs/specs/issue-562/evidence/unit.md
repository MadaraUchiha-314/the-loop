---
type: evidence
workItem: "issue-562"
---

# Unit tests: the room-owner lookup, the proof and the message map

Run on commit `2d72ee49`.

## T1, T7: the lookup and its helpers

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG \
  uv run python -m pytest -q tests/test_channels_room_owner.py
```

```text
20 passed in 0.30s
```

The file covers the truth table of the lookup (a declared ref, a pull request proven to
deliver a work item, a session binding with no proof, a ledger entry with no proof, a
pull request bound to a work item without a room, a claim-only pull request, a plain
issue, an unparsable ref), the fail-closed paths (unreadable session records, a proof
that raises, a proof that answers anything but `True`, no proof, no configuration), the
"no declaration, no lookup" case of T7, the reply map (hit, miss, stale, unproven,
unreadable, cap) and `unbind`.

The label cases run in `tests/test_channels_pr_room_integration.py` (see
[`integration.md`](integration.md)).

## Order of writing

The first 13 lookup cases were written before `channels/roomowner.py` existed. The
cases added later were written with the code they cover, or with a review fix. Mutation
runs stand in for their red run:

| Mutation | Result |
|---|---|
| The reply map always answers "no pull request" | 3 scenarios fail: both "reply reaches" scenarios and "names another pull request" |
| The move and the label are removed from the posting path | 9 scenarios fail, among them the label, the move, the stall note and the question |
| The speaker check ignores the room work item's roster | 1 scenario fails: the collaborator on the work item is refused |
| The three critic fixes are reverted | 3 tests fail: the collaborator scenario, the stall note's text, unreadable session records |
| The proof is forced to "yes" | 6 tests fail: the claim-only scenario, the Jira scenario, and four unit cases of the proof |

Every mutation was reverted; the committed code is the unmutated code.
