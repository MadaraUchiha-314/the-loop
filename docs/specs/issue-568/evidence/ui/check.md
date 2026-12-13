# Browser check of the walkthrough page (T5, T9, T8 cases 1 and 5)

Run during implementation (task 12), on macOS with Chrome through Playwright,
against the page `fixture.py` builds. Run again in the verification phase on
2026-12-13, commit `bde767f2`: the same 84 checks, all ok, and screenshots with the
same bytes as the committed ones. `guided-flow.gif` is assembled from the three frames
`flow-frame-1.png` to `flow-frame-3.png` that the check writes.

```text
ok   light: overview and one tab per pull request
ok   light: overview lists each pull request with its state
ok   light: overview lists the call that crosses pull requests
ok   light overview: no serious or critical axe violation
ok   light: the first stop is the briefing with its effort score
ok   light: hostile briefing text is visible as text
ok   light: the briefing counts the stale explanation
ok   light: a module stop opens each module
ok   light module stop: no serious or critical axe violation
ok   light: guided by module finishes a module before the next (4 modules)
ok   light: hostile signature is visible as text
ok   light: hostile explanation is visible as text
ok   light: a function card lists callers, callees and tests
ok   light: the diagram marks the current declaration
ok   light: the diagram highlights the call path
ok   light: the body opens as a diff, hostile comment as text
ok   light: the body switches to the new code only
ok   light function card, body open: no serious or critical axe violation
ok   light: an enum gets a card with its signature
ok   light: a stale explanation shows a notice, not its text
ok   light: hostile file name is visible as text
ok   light: a setting card shows old and new values
ok   light: a test card lists what it exercises
ok   light: other changed files are listed
ok   light: by code flow traces total down its calls, with no module stop (total › _round › rate_for › odd_name)
ok   light: arrow keys move the stop (Stop 1 of 15 → Stop 2 of 15)
ok   light: the keyboard reaches tab
ok   light: the keyboard reaches m-guided
ok   light: the keyboard reaches m-explore
ok   light: the keyboard reaches o-flow
ok   light: the keyboard reaches internal
ok   light: the keyboard reaches next
ok   light: the keyboard reaches bodybtn
ok   light: the keyboard reaches node
ok   light: the internal switch hides internal declarations and says how many
ok   light: explore mode shows every module at once, internal hidden
ok   light explore: no serious or critical axe violation
ok   light: no hostile string ran (abuse case 1)
ok   light: the page made no network request (abuse case 5)
ok   light: no page error
ok   dark: overview and one tab per pull request
ok   dark: overview lists each pull request with its state
ok   dark: overview lists the call that crosses pull requests
ok   dark overview: no serious or critical axe violation
ok   dark: the first stop is the briefing with its effort score
ok   dark: hostile briefing text is visible as text
ok   dark: the briefing counts the stale explanation
ok   dark: a module stop opens each module
ok   dark module stop: no serious or critical axe violation
ok   dark: guided by module finishes a module before the next (4 modules)
ok   dark: hostile signature is visible as text
ok   dark: hostile explanation is visible as text
ok   dark: a function card lists callers, callees and tests
ok   dark: the diagram marks the current declaration
ok   dark: the diagram highlights the call path
ok   dark: the body opens as a diff, hostile comment as text
ok   dark: the body switches to the new code only
ok   dark function card, body open: no serious or critical axe violation
ok   dark: an enum gets a card with its signature
ok   dark: a stale explanation shows a notice, not its text
ok   dark: hostile file name is visible as text
ok   dark: a setting card shows old and new values
ok   dark: a test card lists what it exercises
ok   dark: other changed files are listed
ok   dark: by code flow traces total down its calls, with no module stop (total › _round › rate_for › odd_name)
ok   dark: arrow keys move the stop (Stop 1 of 15 → Stop 2 of 15)
ok   dark: the keyboard reaches tab
ok   dark: the keyboard reaches m-guided
ok   dark: the keyboard reaches m-explore
ok   dark: the keyboard reaches o-flow
ok   dark: the keyboard reaches internal
ok   dark: the keyboard reaches next
ok   dark: the keyboard reaches bodybtn
ok   dark: the keyboard reaches node
ok   dark: the internal switch hides internal declarations and says how many
ok   dark: explore mode shows every module at once, internal hidden
ok   dark explore: no serious or critical axe violation
ok   dark: no hostile string ran (abuse case 1)
ok   dark: the page made no network request (abuse case 5)
ok   dark: no page error
ok   390 px: no horizontal scroll (0 px over)
ok   390 px guided: no serious or critical axe violation
ok   reduced motion: the card does not animate (none)
ok   default motion: the entering card animates (slide)

all checks passed
```
