"""The code walkthrough (issue-568): extract a model, check the notes, render a page.

Three stages with a file between each pair, so each can be tested alone and the
gate reads the same files the build wrote:

* the **extractor** (:mod:`.change`, :mod:`.declarations`, :mod:`.settings`,
  :mod:`.edges`, :mod:`.order`) turns a pull request's base and head into a
  deterministic model;
* the **validator** (:mod:`.notes`) pairs the agent's explanations with it;
* the **renderer** (:mod:`.render`) fills one fixed template.

Nothing here imports, builds or runs the code it reads: parsing is text only.
"""
