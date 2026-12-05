---
type: evidence
workItem: "issue-562"
---

# Integration scenarios: both ingresses, the posting path, the move, replies, the Jira mirror

Run on commit `2d72ee49`.

## T2, T10: the run

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG \
  uv run python -m pytest -v tests/test_channels_pr_room_integration.py
```

```text
test_a_comment_on_a_bound_pull_request_is_posted_in_the_work_items_room[human-poller] PASSED
test_a_comment_on_a_bound_pull_request_is_posted_in_the_work_items_room[human-webhook] PASSED
test_a_comment_on_a_bound_pull_request_is_posted_in_the_work_items_room[agent-poller] PASSED
test_a_comment_on_a_bound_pull_request_is_posted_in_the_work_items_room[agent-webhook] PASSED
test_without_a_declared_room_a_pull_requests_comment_goes_to_the_central_channel[poller] PASSED
test_without_a_declared_room_a_pull_requests_comment_goes_to_the_central_channel[webhook] PASSED
test_a_pull_request_that_only_claims_a_work_item_does_not_post_in_its_room PASSED
test_a_pull_request_posts_only_in_the_room_of_the_other_work_item_it_is_bound_to PASSED
test_a_pull_requests_message_in_the_room_names_and_links_the_pull_request PASSED
test_the_label_is_built_from_the_ref_and_never_from_the_events_text PASSED
test_a_pull_requests_post_leaves_the_room_declared_by_its_work_item_only PASSED
test_the_full_text_of_a_pull_requests_comment_follows_in_the_same_room PASSED
test_a_pull_request_follows_its_work_item_when_the_declaration_is_cleared PASSED
test_a_pull_request_with_a_central_thread_says_once_where_its_conversation_went PASSED
test_a_pointer_that_fails_to_post_does_not_stop_the_event PASSED
test_a_reply_under_a_pull_requests_message_reaches_the_pull_requests_session PASSED
test_a_reply_under_a_pull_requests_message_reaches_the_work_items_session_when_the_pull_request_has_none PASSED
test_an_unauthorized_reply_under_a_pull_requests_message_is_refused PASSED
test_a_collaborator_on_the_work_item_is_still_heard_under_a_pull_requests_message PASSED
test_a_reply_that_names_another_pull_request_is_delivered_by_its_thread_alone PASSED
test_a_remembered_message_of_a_pull_request_no_longer_bound_goes_to_the_room PASSED
test_a_state_file_written_before_the_fix_loads_without_the_new_map PASSED
test_a_stall_note_of_a_pull_requests_session_is_posted_and_closed_in_the_room PASSED
test_a_question_from_a_pull_requests_session_is_posted_in_the_room PASSED
test_a_bound_pull_requests_comment_is_mirrored_to_the_work_items_jira_ticket PASSED
============================== 25 passed in 2.14s ==============================
```

## The scenario table

```sh
the-loop scenarios --root "$PWD" --glob 'cli/tests/test_channels_pr_room_integration.py' --format markdown
```

| # | Feature | Scenario | Requirement | Location |
|---|---|---|---|---|
| 1 | a pull request's events are posted in its work item's declared room | A human comment on a bound pull request is posted in the work item's room (poller) | — | cli/tests/test_channels_pr_room_integration.py:223 |
| 2 | a pull request's events are posted in its work item's declared room | An agent comment on a bound pull request is posted in the work item's room (poller) | — | cli/tests/test_channels_pr_room_integration.py:224 |
| 3 | a pull request's events are posted in its work item's declared room | A human comment on a bound pull request is posted in the work item's room (webhook) | — | cli/tests/test_channels_pr_room_integration.py:225 |
| 4 | a pull request's events are posted in its work item's declared room | An agent comment on a bound pull request is posted in the work item's room (webhook) | docs/specs/issue-562/bugfix.md R1.1, R1.2, R1.3, R1.4, R1.7 | cli/tests/test_channels_pr_room_integration.py:226 |
| 5 | a pull request's events are posted in its work item's declared room | Without a declared room a pull request's comment goes to the central channel | docs/specs/issue-562/bugfix.md R2.1 | cli/tests/test_channels_pr_room_integration.py:254 |
| 6 | a pull request's events are posted in its work item's declared room | A pull request that only claims a work item does not post in its room | docs/specs/issue-562/bugfix.md R2.3, abuse case S1 | cli/tests/test_channels_pr_room_integration.py:328 |
| 7 | a pull request's events are posted in its work item's declared room | A pull request posts only in the room of the work item it is bound to | docs/specs/issue-562/bugfix.md R1.1, abuse case S2 | cli/tests/test_channels_pr_room_integration.py:359 |
| 8 | a pull request's events are posted in its work item's declared room | A pull request's message in the room names and links the pull request | docs/specs/issue-562/bugfix.md R4.1, R4.2, R2.4 | cli/tests/test_channels_pr_room_integration.py:387 |
| 9 | a pull request's events are posted in its work item's declared room | A pull request's post leaves the room declared by its work item only | docs/specs/issue-562/bugfix.md R3.1, R3.2, R3.3, abuse case S3 | cli/tests/test_channels_pr_room_integration.py:430 |
| 10 | a pull request's events are posted in its work item's declared room | The full text of a pull request's comment follows in the same room | docs/specs/issue-562/bugfix.md R3.4 | cli/tests/test_channels_pr_room_integration.py:461 |
| 11 | a pull request's events are posted in its work item's declared room | A pull request follows its work item when the declaration is cleared | docs/specs/issue-562/bugfix.md R1.6, R3.5 | cli/tests/test_channels_pr_room_integration.py:501 |
| 12 | a pull request's events are posted in its work item's declared room | A pull request with a central thread says once where its conversation went | docs/specs/issue-562/bugfix.md R6.1, R6.2 | cli/tests/test_channels_pr_room_integration.py:545 |
| 13 | a pull request's events are posted in its work item's declared room | A reply under a pull request's message reaches the pull request's session | docs/specs/issue-562/bugfix.md R5.1, R5.4, R3.2 | cli/tests/test_channels_pr_room_integration.py:612 |
| 14 | a pull request's events are posted in its work item's declared room | A reply under a pull request's message reaches the work item's session when the pull request has none | docs/specs/issue-562/bugfix.md R5.2 | cli/tests/test_channels_pr_room_integration.py:643 |
| 15 | a pull request's events are posted in its work item's declared room | An unauthorized reply under a pull request's message is refused | docs/specs/issue-562/bugfix.md R5.3, abuse case S4 | cli/tests/test_channels_pr_room_integration.py:668 |
| 16 | a pull request's events are posted in its work item's declared room | A collaborator on the work item is still heard under a pull request's message | docs/specs/issue-562/bugfix.md R5.3 | cli/tests/test_channels_pr_room_integration.py:702 |
| 17 | a pull request's events are posted in its work item's declared room | A reply that names another pull request is delivered by its thread alone | docs/specs/issue-562/bugfix.md R5.4, abuse case S5 | cli/tests/test_channels_pr_room_integration.py:754 |
| 18 | a pull request's events are posted in its work item's declared room | A stall note of a pull request's session is posted and closed in the room | docs/specs/issue-562/bugfix.md R1.5, R3.4 | cli/tests/test_channels_pr_room_integration.py:820 |
| 19 | a pull request's events are posted in its work item's declared room | A question from a pull request's session is posted in the room | docs/specs/issue-562/bugfix.md R1.5 | cli/tests/test_channels_pr_room_integration.py:870 |
| 20 | a pull request's events are posted in its work item's declared room | A bound pull request's comment is mirrored to the work item's Jira ticket | docs/specs/issue-562/bugfix.md R2.5 | cli/tests/test_channels_pr_room_integration.py:906 |

## How the pull request is bound in these tests

Each test builds what `the-loop pr create` leaves behind: a session record for the work
item in a real `git init` checkout whose `origin` is the work item's repository, the
registry binding for the pull request, and the delivery row in the work item's
`work-item-state.json`, written by the same graph coupling the channel reads it with.
The claim-only pull request has the registry binding and no row.

## What the reply scenarios prove, and what they do not

The "reply reaches" scenarios stub the delivery seam, as the other inbound tests do.
They prove that the reply is attributed to the pull request's ref, recorded on it and
handed to delivery under it. They then ask the real session registry which session
serves that ref: the pull request's own endpoint, or the work item's record when
sessions are not split. They do not start a tmux session, so the last step, typing into
the pane, is covered by the existing delivery tests and not by this file.

## Changed from the plan

- Four cases were added: `a pointer that fails to post does not stop the event` (6.3),
  `a remembered message of a pull request no longer bound goes to the room` (fail
  closed), `a state file written before the fix loads without the new map` (T10) and
  `a collaborator on the work item is still heard under a pull request's message`
  (5.3, from the self-review and the critic round).
- The four regression scenarios are one parametrized test, so the run shows them as
  `[human-poller]`, `[human-webhook]`, `[agent-poller]` and `[agent-webhook]`.
