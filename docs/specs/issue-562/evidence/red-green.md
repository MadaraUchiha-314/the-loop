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

## Green: the same scenarios on the fix

Run on commit `ca5d2928`.

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG \
  uv run python -m pytest -v tests/test_channels_pr_room_integration.py \
  -k "bound_pull_request_is_posted or without_a_declared_room"
```

```text
test_a_comment_on_a_bound_pull_request_is_posted_in_the_work_items_room[human-poller] PASSED
test_a_comment_on_a_bound_pull_request_is_posted_in_the_work_items_room[human-webhook] PASSED
test_a_comment_on_a_bound_pull_request_is_posted_in_the_work_items_room[agent-poller] PASSED
test_a_comment_on_a_bound_pull_request_is_posted_in_the_work_items_room[agent-webhook] PASSED
test_without_a_declared_room_a_pull_requests_comment_goes_to_the_central_channel[poller] PASSED
test_without_a_declared_room_a_pull_requests_comment_goes_to_the_central_channel[webhook] PASSED
```

The four room scenarios pass, and the two "no declaration" cases still pass with the
same assertions as before the fix: the root and the reply in the central channel, a
binding for the pull request there, none for the work item.
