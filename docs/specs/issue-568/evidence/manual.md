---
type: evidence
workItem: "issue-568"
---

# Manual check of this pull request's own walkthrough (T11)

Done on 2026-12-13, on commit `bde767f2`.

| Step | Result |
|---|---|
| `the-loop walkthrough build issue-568` | exit 0: "Every explanation is current." 271 changed declarations, 349 stops. |
| `the-loop walkthrough status issue-568` | `pr-571: current` |
| Publish the page as an artifact | <https://claude.ai/artifact/DbtvvMtSCuDZmq66uAttNE>, republished after each push from the committed file |
| Open the committed page in a browser, offline | It loads with no page error and no network request. One tab, `PR #571`. The first stop is the briefing. See `ui/pr-571-page-briefing.png` and `ui/pr-571-page-stop.png`. |
| `the-loop walkthrough link issue-568 --url <the link>` | The link is recorded in `code-walkthrough.md`. **The description was not written:** the service that runs on this machine is the released one and has no such route, so it answered `HTTP 404`. The verb printed the block, and the block is posted as a [comment on the pull request](https://github.com/MadaraUchiha-314/the-loop/pull/571#issuecomment-7668502151). |

## Not done

- **The artifact was not opened in a browser.** The artifact is private to its owner,
  and this session has no signed-in browser. The artifact was published from the
  committed file by the artifact tool, and the first lines read back through the tool
  are the generated page's. A byte comparison of the whole artifact was not made.
- **No screenshot of the description block** (`ui/pr-description.png`), because the
  block is not in the description yet. The write path is covered by tests against the
  service in-process (`tests/test_walkthrough_link.py`, `tests/test_walkthrough_prblock.py`,
  `tests/test_mcp_integration.py`). It needs one live run after the service is upgraded.

## Found by using it on this pull request

Each was fixed here, with a test.

| Found | Fix |
|---|---|
| A change to one method made its whole class's explanation stale. | A class's hash covers its own lines only. |
| A build of 200,000 lines took 213 s. | See `performance.md`: now 3.0 s. |
| `link` said only `HTTP 404` against an older service. | It says the description was not written and prints the block. |
| The build stopped on a YAML key that is not text (`on:`). | Non-text keys are handled. |
| A new JSON schema file gave 14 setting cards. | A new or removed data file is one card. |
| A refused build named only the first unknown note. | It names every one. |
