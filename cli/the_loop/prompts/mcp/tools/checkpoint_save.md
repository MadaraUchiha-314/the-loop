Save a work item so that another machine can resume it: pause its
sessions on this instance, commit unfinished work as a checkpoint
commit, push every branch, and set the ownership comment on the ticket
to `saved`. Give `work_item`, or `all_items` for every item this
instance owns and has a session for, never both. `wait_seconds` bounds
the wait for a running turn (default 120). The result has one entry per
item, with one row per checkout: repository, branch, pushed head,
whether a checkpoint commit was made, and the untracked files it added.
When any item fails, the call is an error whose text is that same
document, and the item is not saved.
