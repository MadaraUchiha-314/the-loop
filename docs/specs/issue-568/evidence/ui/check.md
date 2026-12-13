# Browser check of the walkthrough page (T5, T9, T8 cases 1 and 5)

Run on 2026-12-13 on macOS with Chrome through Playwright, against the page
`fixture.py` builds, after the page was changed to one stop per source file
([decision-164](../../../../decisions/decision-164.md)). 146 checks, all ok.
The run was repeated after the bodies of new code were folded, and again after the
call diagrams and the new look; the output below is the last run.
`guided-flow.gif` is assembled from the three frames `flow-frame-1.png` to
`flow-frame-3.png` that the check writes.

The earlier runs (84 checks, on `bde767f2` and `7f59c1e2`) drove the page of one stop
per declaration. Their output is in this file's history.

```text
ok   light: overview and one tab per pull request
ok   light: overview lists each pull request with its state
ok   light: overview lists the call that crosses pull requests
ok   light overview: no serious or critical axe violation
ok   light: the first stop is the briefing with its effort score
ok   light: hostile briefing text is visible as text
ok   light: the briefing counts the stale explanation
ok   light: the briefing stop maps the three source files
ok   light: the map draws the call between files
ok   light: seven stops — briefing, three source files, settings, tests, other files (Stop 1 of 7)
ok   light briefing: no serious or critical axe violation
ok   light: each source file is one stop (shop/a<img src=x onerror=window.__pwned=1>.py | shop/cart.py | shop/tax.py | Settings | Changed test files | Listed, not explained)
ok   light: settings share one stop and tests share one stop
ok   light: the stop shows the whole diff of the file, code outside declarations included
ok   light: added and removed lines are marked
ok   light: the diff carries line numbers
ok   light: hostile comment in the diff is visible as text
ok   light: hostile signature in the diff is visible as text
ok   light: hostile explanation is visible as text
ok   light: keywords, strings, comments and numbers have their own colours
ok   light: the coloured keywords are the language's own (from import def return class )
ok   light: each explanation sits above the line its declaration starts on
ok   light: the stop carries a note for each changed declaration (5)
ok   light: callers, callees and tests fold under the note
ok   light: an opened note lists callers, callees and tests
ok   light: a stale explanation shows a notice, not its text
ok   light: an enum has its own note
ok   light source file stop: no serious or critical axe violation
ok   light: a callee link opens the stop of its file
ok   light: hostile file name is visible as text
ok   light: a setting shows old and new values
ok   light: the settings stop shows the file's diff with its keys coloured
ok   light settings stop: no serious or critical axe violation
ok   light: the tests stop lists each changed test file
ok   light: a test file lists what it exercises
ok   light: a test diff is not drawn until it is opened
ok   light: a test file's diff opens in place
ok   light tests stop: no serious or critical axe violation
ok   light: other changed files are listed
ok   light: by code flow starts at the file of the entry point (shop/cart.py › shop/tax.py › shop/a<img src=x onerror=window.__pwned=1>.py)
ok   light: by code flow keeps one stop per file
ok   light: arrow keys move the stop (Stop 1 of 7 → Stop 2 of 7)
ok   light: the keyboard reaches tab
ok   light: the keyboard reaches m-guided
ok   light: the keyboard reaches m-explore
ok   light: the keyboard reaches o-flow
ok   light: the keyboard reaches n-full
ok   light: the keyboard reaches internal
ok   light: the keyboard reaches next
ok   light: the keyboard reaches node
ok   light: the keyboard reaches link
ok   light: the keyboard reaches code
ok   light: the keyboard reaches SUMMARY
ok   light: a file stop draws the files it calls into
ok   light: a function's note draws what it calls, once it is in view
ok   light: each call is a line with a moving dot
ok   light: a function's note draws who calls it
ok   light: a node of the diagram opens the stop of that function
ok   light: an added function shows its header, and its body is folded
ok   light: a function that existed before keeps its changed lines open
ok   light: one click opens the body of one added function
ok   light: the switch opens every folded body
ok   light: the switch folds every body again
ok   light: the internal switch hides internal notes, says how many, and keeps the diff
ok   light: the body of a new internal function stays folded when internal notes are hidden
ok   light: explore mode lists every file, with no diff drawn until one is opened
ok   light: an opened file shows its diff and notes, internal hidden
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
ok   dark: the briefing stop maps the three source files
ok   dark: the map draws the call between files
ok   dark: seven stops — briefing, three source files, settings, tests, other files (Stop 1 of 7)
ok   dark briefing: no serious or critical axe violation
ok   dark: each source file is one stop (shop/a<img src=x onerror=window.__pwned=1>.py | shop/cart.py | shop/tax.py | Settings | Changed test files | Listed, not explained)
ok   dark: settings share one stop and tests share one stop
ok   dark: the stop shows the whole diff of the file, code outside declarations included
ok   dark: added and removed lines are marked
ok   dark: the diff carries line numbers
ok   dark: hostile comment in the diff is visible as text
ok   dark: hostile signature in the diff is visible as text
ok   dark: hostile explanation is visible as text
ok   dark: keywords, strings, comments and numbers have their own colours
ok   dark: the coloured keywords are the language's own (from import def return class )
ok   dark: each explanation sits above the line its declaration starts on
ok   dark: the stop carries a note for each changed declaration (5)
ok   dark: callers, callees and tests fold under the note
ok   dark: an opened note lists callers, callees and tests
ok   dark: a stale explanation shows a notice, not its text
ok   dark: an enum has its own note
ok   dark source file stop: no serious or critical axe violation
ok   dark: a callee link opens the stop of its file
ok   dark: hostile file name is visible as text
ok   dark: a setting shows old and new values
ok   dark: the settings stop shows the file's diff with its keys coloured
ok   dark settings stop: no serious or critical axe violation
ok   dark: the tests stop lists each changed test file
ok   dark: a test file lists what it exercises
ok   dark: a test diff is not drawn until it is opened
ok   dark: a test file's diff opens in place
ok   dark tests stop: no serious or critical axe violation
ok   dark: other changed files are listed
ok   dark: by code flow starts at the file of the entry point (shop/cart.py › shop/tax.py › shop/a<img src=x onerror=window.__pwned=1>.py)
ok   dark: by code flow keeps one stop per file
ok   dark: arrow keys move the stop (Stop 1 of 7 → Stop 2 of 7)
ok   dark: the keyboard reaches tab
ok   dark: the keyboard reaches m-guided
ok   dark: the keyboard reaches m-explore
ok   dark: the keyboard reaches o-flow
ok   dark: the keyboard reaches n-full
ok   dark: the keyboard reaches internal
ok   dark: the keyboard reaches next
ok   dark: the keyboard reaches node
ok   dark: the keyboard reaches link
ok   dark: the keyboard reaches code
ok   dark: the keyboard reaches SUMMARY
ok   dark: a file stop draws the files it calls into
ok   dark: a function's note draws what it calls, once it is in view
ok   dark: each call is a line with a moving dot
ok   dark: a function's note draws who calls it
ok   dark: a node of the diagram opens the stop of that function
ok   dark: an added function shows its header, and its body is folded
ok   dark: a function that existed before keeps its changed lines open
ok   dark: one click opens the body of one added function
ok   dark: the switch opens every folded body
ok   dark: the switch folds every body again
ok   dark: the internal switch hides internal notes, says how many, and keeps the diff
ok   dark: the body of a new internal function stays folded when internal notes are hidden
ok   dark: explore mode lists every file, with no diff drawn until one is opened
ok   dark: an opened file shows its diff and notes, internal hidden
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

## Pictures

| State | Light | Dark |
|-------|-------|------|
| Overview of two pull requests | `overview-light.png` | `overview-dark.png` |
| Briefing stop with the map of source files | `briefing-light.png` | `briefing-dark.png` |
| A source file stop: diff, line numbers, colours, notes | `module-stop-light.png` | `module-stop-dark.png` |
| A note with callers, callees and tests open | `note-open-light.png` | `note-open-dark.png` |
| The settings stop | `settings-stop-light.png` | `settings-stop-dark.png` |
| The tests stop with one diff open | `tests-light.png` | `tests-dark.png` |
| By code flow | `by-flow-light.png` | `by-flow-dark.png` |
| An added function: header shown, body folded | `new-code-interfaces-light.png` | `new-code-interfaces-dark.png` |
| A function's call diagram, drawn | `call-diagram-light.png` | `call-diagram-dark.png` |
| Explore mode, internal hidden | `explore-internal-hidden-light.png` | `explore-internal-hidden-dark.png` |
| Guided mode at 390 px | `guided-mobile.png` | |
| This pull request's own page | `pr-571-page-briefing.png`, `pr-571-page-stop.png` | |
