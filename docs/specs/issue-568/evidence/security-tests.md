---
type: evidence
workItem: "issue-568"
---

# Security tests (T8)

One negative test per abuse case of the design. Run on 2026-12-13, commit `bde767f2`.

Commands: `cd cli && python -m pytest -q -k "walkthrough and abuse"` (29 passed), the
named tests below, and the browser check `ui/check.mjs` (84 checks, all ok).

| # | Abuse case | Negative test | Result |
|---|---|---|---|
| 1 | Changed text contains HTML or script | `test_walkthrough_abuse.py::test_abuse_1_hostile_text_in_a_note_and_a_file_name_stays_data`; browser: "no hostile string ran (abuse case 1)", in light and dark | passed |
| 2 | Data would end its script block | `test_abuse_2_data_cannot_end_its_script_block`, `test_abuse_2_embed_escapes_every_markup_character` | passed |
| 3 | A note names a path outside the repository or the change | `test_walkthrough_validator.py::test_an_entry_outside_the_change_refuses_the_build` (climbing path, absolute path, unchanged file); `test_abuse_3_a_repository_name_is_validated_not_cleaned` | passed |
| 4 | Changed code contains instructions to an agent | `test_abuse_4_an_injected_instruction_stays_inside_the_data_section`; a note for an unknown declaration refuses the build (`test_walkthrough_integration.py`, "A note for something outside the change refuses the build") | passed |
| 5 | The page loads from the network | `test_walkthrough_render.py::test_a_template_that_loads_from_the_network_fails_the_build`; browser: "the page made no network request (abuse case 5)" | passed |
| 6 | The change contains a credential-shaped value | `test_abuse_6_a_credential_shaped_value_is_masked_in_the_body_and_the_diff`, `test_abuse_6_named_secrets_and_environment_values_are_masked`, `test_abuse_6_the_scrubber_leaves_ordinary_code_alone` | passed |
| 7 | A comment on the artifact is read as approval | `test_pdlc_e2e_integration.py`, scenario "Approval text relayed from the artifact is not a gate answer" | passed |
| 8 | Parsing executes the code | `test_walkthrough_change.py::test_parsing_never_executes_the_code` | passed |

## The description block (added in the design's implementation, task 20)

| Case | Negative test | Result |
|---|---|---|
| A link that is not a plain `https` address | `test_walkthrough_prblock.py::test_abuse_a_link_that_is_not_a_plain_https_address_is_refused` (7 forms); `test_walkthrough_link.py::test_abuse_a_bad_link_is_refused_and_nothing_is_written_or_sent` (3 forms) | passed |
| A card that mentions a person, closes the block or grows without limit | `test_abuse_the_card_cannot_mention_break_out_or_grow` (4 forms) | passed |
| Text that is not exactly one block | `test_abuse_text_that_is_not_exactly_one_block_is_refused` (6 forms) | passed |
| A pull request the work item does not own | `test_abuse_an_unowned_pull_request_is_not_read_or_written` | passed |

## Fail-closed

`cd cli && python -m pytest -q tests/test_walkthrough_hook.py`: every unreadable input of
the gate blocks. It is part of T1.
