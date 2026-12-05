---
type: evidence
workItem: "issue-562"
---

# Red, then green: the regression scenarios

## Red: the scenarios on the unfixed code

Run on commit `f6cca12c` (the base) plus the test file alone, before any change to
`cli/the_loop/`.

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG \
  uv run python -m pytest -q tests/test_channels_pr_room_integration.py
```

```text
>       assert set(channels_posted(slack)) == {ROOM}
E       AssertionError: assert {'D123'} == {'C0ROOM764'}

FAILED tests/test_channels_pr_room_integration.py::test_a_comment_on_a_bound_pull_request_is_posted_in_the_work_items_room[human-poller]
FAILED tests/test_channels_pr_room_integration.py::test_a_comment_on_a_bound_pull_request_is_posted_in_the_work_items_room[human-webhook]
FAILED tests/test_channels_pr_room_integration.py::test_a_comment_on_a_bound_pull_request_is_posted_in_the_work_items_room[agent-poller]
FAILED tests/test_channels_pr_room_integration.py::test_a_comment_on_a_bound_pull_request_is_posted_in_the_work_items_room[agent-webhook]
4 failed, 2 passed in 0.86s
```

The four room scenarios fail: each comment is posted in the central channel (`D123`)
and not in the declared room. The two "no declaration" cases pass, which is the
behaviour criterion 2.1 keeps.
