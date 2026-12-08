Resume a saved work item on this instance: read the ownership comment
on the ticket, prepare the checkouts, start or un-pause every session,
tell each one it was resumed, and set the ownership comment to
`working`. Give `work_item`, or `all_items`, never both. This tool
cannot take an item from an instance that is still marked `working`:
it has no take-over input, and a call that carries one is refused. A
person does that with `the-loop checkpoint resume --take-over`. The
result has one entry per item, with one row per session. When any item
fails, the call is an error whose text is that same document.
