"""Execution control: the keywords an authorized user steers the-loop with.

Before issue-106 the daemon had two gates and no *verb*. ``authorizedUsers``
(:mod:`the_loop.authz`) answers **who** may be an input, and the auto-execute
label answers **which** work items may run autonomously — but nothing answered
*when*, so adding the label was itself an irreversible trigger, and a comment
could only ever become **harness input** (text the agent reads), never an
instruction to the-loop itself.

This module is that missing vocabulary: the session commands — ``start``,
``stop``, ``pause``, ``resume``, plus ``contribute`` (issue-185: start's
sibling that selects the contribution loop), ``do`` (issue-225: the same
sibling one loop over — it selects the ad-hoc loop), ``review`` (issue-279:
the sibling that selects the REVIEW loop — the-loop as the reviewer of a pull
request, not its author) and ``cleanup`` (issue-186: the other end of the life
cycle — reclaim the local resources of a work item that has ended) — declared
in the CLI config (``routing.control.keywords``), recognised in a comment on
the work item or its PR, and *executed by the-loop* rather than forwarded to
the agent. All but ``execute``, ``contribute``, ``do`` and ``review`` are also
available from the CLI (``the-loop sessions start|stop|pause|resume|cleanup``),
which posts the same keyword back to the ticket so the thread stays a complete
record of who asked for what.

Since issue-307 the vocabulary also carries two words that touch neither the
session nor the graph: ``add-collaborator`` and ``remove-collaborator`` grant and
revoke **work-item collaborator** status — a per-work-item allow-list whose
members' comments become agent input on that item, and nothing more (see
:mod:`the_loop.collaborators`). They are the first commands to take an argument,
and they too have a CLI form (``the-loop add-collaborator @login --work-item …``)
that posts the same keyword back to the ticket.

## Why the parser is this narrow

Recognising a command in a comment opens a new trust boundary: comment text can
now cause a *daemon action* (spawn/pause/resume/close), not just agent input.
The boundary is kept narrow by construction rather than by review:

* the vocabulary is **fixed and configured** — :func:`parse_command` returns one
  of the declared constants or nothing, never a substring of the body, so no
  payload-derived text can reach an argv, a path, a prompt or a work-item ref
  (the item acted on comes from the router's own extraction);
* the one **argument** any command takes (issue-307's ``@login``) is not an
  exception to that: it is matched against GitHub's login grammar
  (:data:`the_loop.collaborators.LOGIN_RE`) and refused if it does not fit, so
  what reaches a caller is still a fixed-shape token rather than body text;
* a command is what a comment **opens with** (issue-498): the body's first text
  must be the keyword, and a further command counts only when it opens a line of
  its own. A keyword mentioned in prose, in backticks, in a quote or in a code
  block is conversation, never a command;
* a comment that opens two lines with **two different** commands is refused
  rather than resolved by precedence — a half-"stop" must not be read as a
  "start" — and is then routed as conversation, so nothing it said is lost;
* it is only ever reached **after** the guards that already exist: the
  self-authored marker check (issue-104) and the authorized-actor check
  (issue-63), both upstream in the router/poller.

The anchor is what keeps markdown out of the parser: inline code, a quote, a list
item or an indented block all put something other than the keyword at the start
of the line, so no markdown has to be understood to exclude them.

## The durable record

:class:`ControlStore` keeps the last command per work item in the ``control``
section of ``<state.root>/portable/<slug>.json`` (issue-128) — the portable half
of that work item's state, beside what the poller has seen and away from the
machine-local session handle. It answers one question for the dispatcher and the
poller — *did an authorized user ask for this work item to be running?* — which
is what makes a start request survive a daemon restart, and what lets
pause/stop land on a work item that has no session yet.

Spec: docs/specs/issue-106/design.md §1.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from . import strings
from .authz import mark_self_authored
from .collaborators import SLACK_TOKEN_PREFIX, parse_subjects
from .ghapi import GitHubApiConfig
from .sessions import WorkItemRef
from .state import LegacyLayout
from .workitem import CONTROL, ENDED, GRAPH, LIFECYCLE, WorkItemStore

logger = logging.getLogger("the-loop.control")

__all__ = [
    "ARGUMENT_COMMANDS",
    "CHANNEL_COMMANDS",
    "COLLABORATOR_COMMANDS",
    "COMMANDS",
    "GRAPH_COMMANDS",
    "SPAWN_COMMANDS",
    "TEARDOWN_COMMANDS",
    "DEFAULT_KEYWORDS",
    "DEFAULT_OPEN_KEYWORDS",
    "OPEN_COMMANDS",
    "QUIZ_TAKEN",
    "ControlConfig",
    "ControlRecord",
    "ControlResult",
    "ControlStore",
    "CONTROL_DELIVERIES_FILE",
    "ControlDeliveries",
    "command_comment",
    "open_command",
    "parse_command",
]

# The nine commands, in the order they are documented. `start`, `resume`,
# `contribute`, `do` and `review` mean "execution should be running"; `pause`
# and `stop` mean it should not. `execute` is different in kind (issue-177): it
# does not touch the session at all — it answers the graph's `phase-selection`
# gate, freezing the set of phases this work item will walk. `contribute`
# (issue-185) arms exactly as `start` does, and additionally selects the
# CONTRIBUTION loop for the work item's outer walk: the-loop joins an existing,
# in-progress item as a contributor rather than owning it from scratch. `do`
# (issue-225) is the same shape one loop over: it arms as `start` does and
# selects the AD-HOC loop — a tactical task that runs no PDLC process at all,
# worked until the requester says it is done. `review` (issue-279) is the shape
# a third time: it arms as `start` does and selects the REVIEW loop — the-loop
# reviews the pull request it was typed on, against an authorized reviewer's
# brief, and changes no code. `cleanup` (issue-186) is the other end of the life
# cycle: the work is over, so reclaim the LOCAL resources the work item
# accumulated — the tmux sessions, the checkout, the machine-local session
# record — and nothing else. All live here because they are **control** words an
# authorized human types on the ticket, so they belong to the same configurable
# vocabulary and the same named-actor authorization.
START, STOP, PAUSE, RESUME, EXECUTE, CONTRIBUTE, CLEANUP, DO, REVIEW = (
    "start",
    "stop",
    "pause",
    "resume",
    "execute",
    "contribute",
    "cleanup",
    "do",
    "review",
)
# The tenth and eleventh (issue-307): the only commands that act on NEITHER the session
# registry nor the graph, and the first to carry an argument. They grant and revoke
# **work-item collaborator** status — a per-work-item allow-list whose members' comments
# become agent input on that item and nothing else. See :mod:`the_loop.collaborators`.
ADD_COLLABORATOR, REMOVE_COLLABORATOR = ("add-collaborator", "remove-collaborator")
# The twelfth and thirteenth (issue-375): the other pair that acts on neither the session
# nor the graph, and the other pair to carry an argument. They declare and undeclare a
# work item's **collaboration channel** — the room its conversation is carried in, and
# whose messages are about it. See :mod:`the_loop.workchannels`.
ADD_CHANNEL, REMOVE_CHANNEL = ("add-channel", "remove-channel")
COMMANDS = (
    START,
    STOP,
    PAUSE,
    RESUME,
    EXECUTE,
    CONTRIBUTE,
    CLEANUP,
    DO,
    REVIEW,
    ADD_COLLABORATOR,
    REMOVE_COLLABORATOR,
    ADD_CHANNEL,
    REMOVE_CHANNEL,
)

#: The one **open** command (issue-557): a keyword accepted from ANY account
#: that can comment, where every command above is refused for anyone outside
#: ``routing.authorizedUsers``. A reviewer replies it on a pull request to say
#: they took the work item's code quiz.
#:
#: It is deliberately NOT in :data:`COMMANDS`. That tuple is "what an authorized
#: user may make the-loop do" — it feeds :func:`parse_command`, the dispatcher's
#: executor, the Slack command surface and the operator's command bindings — and
#: an open word must be unable to reach any of them. It has its own parser
#: (:func:`open_command`) and its own, far smaller, executor: record one login,
#: refresh one table. See :mod:`the_loop.quiztaken`.
QUIZ_TAKEN = "quiz-taken"
OPEN_COMMANDS = (QUIZ_TAKEN,)
DEFAULT_OPEN_KEYWORDS: Dict[str, str] = {QUIZ_TAKEN: "the-loop quiz-taken"}

#: Commands the *graph* acts on rather than the session registry. The
#: dispatcher records them and then lets the event through, because the thing
#: that must see the comment is the phase-selection gate.
GRAPH_COMMANDS = (EXECUTE,)

#: Commands that act on the work item's **collaborator roster** (issue-307) rather than
#: on its session or its graph. Named as a set for the same reason as the two above: the
#: dispatcher branches on a constant, and the one class of command that carries an
#: argument should be recognisable as such wherever it is handled.
COLLABORATOR_COMMANDS = (ADD_COLLABORATOR, REMOVE_COLLABORATOR)

#: Commands that act on the work item's **collaboration channels** (issue-375). The
#: second argument-carrying family, named as a set for the same reason as the first:
#: the dispatcher branches on a constant, and a reader of `parse_command` can see at a
#: glance which commands put something other than a command in `subjects`.
CHANNEL_COMMANDS = (ADD_CHANNEL, REMOVE_CHANNEL)

#: Every command whose keyword may be followed by an argument. One rule, one
#: check: a command outside this set has an empty `subjects` by construction.
ARGUMENT_COMMANDS = COLLABORATOR_COMMANDS + CHANNEL_COMMANDS

#: Commands whose effect is **destruction of local state** rather than a
#: session transition (issue-186). Named as a set so the dispatcher and the
#: control-plane core branch on a constant rather than a string literal — the
#: one command that removes things should be recognisable as such wherever it
#: is handled.
TEARDOWN_COMMANDS = (CLEANUP,)

# Commands whose effect is "this work item should be running" — what
# ControlStore.start_requested reports on. `contribute` (issue-185), `do`
# (issue-225) and `review` (issue-279) arm like `start`: the loop each selects
# differs, the request to be running does not. `cleanup` is deliberately
# absent, so recording one DISARMS the item exactly as a `stop` does: nothing
# may re-spawn a session for work whose resources have gone.
_ARMING_COMMANDS = (START, RESUME, CONTRIBUTE, DO, REVIEW)

#: The arming commands that may SPAWN a session where none exists — what the
#: dispatcher's spawn seams check. `resume` is deliberately absent: it can only
#: wake something that was paused, never conjure a session (issue-106).
SPAWN_COMMANDS = (START, CONTRIBUTE, DO, REVIEW)

DEFAULT_KEYWORDS: Dict[str, str] = {
    START: "the-loop start",
    STOP: "the-loop stop",
    PAUSE: "the-loop pause",
    RESUME: "the-loop resume",
    EXECUTE: "the-loop execute",
    CONTRIBUTE: "the-loop contribute",
    CLEANUP: "the-loop cleanup",
    # Two words, like every other keyword, and safe against prose by the SAME
    # boundary rule rather than by a special case: `the-loop does`,
    # `the-loop done` and `the-loop docs` all put a `\w` directly after `do`,
    # so none of them matches (issue-225).
    DO: "the-loop do",
    # Same boundary story (issue-279): `the-loop reviews`, `reviewed` and
    # `reviewer` all put a `\w` directly after `review`, so none of them
    # matches.
    REVIEW: "the-loop review",
    # Two words like the rest, and the hyphen inside the second is one of the
    # characters the boundary rule excludes on either side — so `the-loop
    # add-collaborators` does not match `the-loop add-collaborator` (issue-307).
    ADD_COLLABORATOR: "the-loop add-collaborator",
    REMOVE_COLLABORATOR: "the-loop remove-collaborator",
    # Same boundary story again (issue-375): the hyphen inside the second word is
    # one of the characters the boundary rule excludes on either side, so
    # `the-loop add-channels` does not match `the-loop add-channel`.
    ADD_CHANNEL: "the-loop add-channel",
    REMOVE_CHANNEL: "the-loop remove-channel",
}

# What may NOT sit directly after a keyword for it to count as a whole token.
# `\w`, `-` and `:` are the characters the keywords themselves are made of (plus
# the space between the two words), so excluding them means `the-loop start.`
# (trailing punctuation, end of a sentence, end of a line) matches while
# `the-loop startlater` does not. Before a keyword there is nothing to exclude:
# it must open the body or a line (issue-498), which `^` already says.
_BOUNDARY_AFTER = r"(?![\w:-])"


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class ControlConfig:
    """Mirror of ``routing.control`` (see the config schema).

    ``require_start_command`` is the issue-106 headline: the auto-execute label
    becomes *necessary but not sufficient*, so a labelled work item waits for an
    authorized user's explicit start instead of spawning on the label alone. It
    defaults to true (fail closed); false restores the pre-issue-106 behaviour.
    """

    enabled: bool = True
    require_start_command: bool = True
    keywords: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_KEYWORDS))
    #: The open commands' keywords (issue-557) — configured under the same
    #: ``routing.control.keywords`` map, held apart because they are parsed and
    #: executed apart. An empty string disables the word.
    open_keywords: Dict[str, str] = field(
        default_factory=lambda: dict(DEFAULT_OPEN_KEYWORDS)
    )
    #: Where the daemon's GitHub token is (issue-442): `integrations.github.api`,
    #: fanned in under the private `_github` key by `cli_config.apply_integrations`.
    github: GitHubApiConfig = GitHubApiConfig()
    #: Command word → the loop it selects (issue-343, ``routing.control.commands``):
    #: an arming command re-pointed, or a new word, which then arms exactly as
    #: ``start`` does. The loop may be a shipped one or the operator's own.
    bindings: Dict[str, str] = field(default_factory=dict)
    #: Every loop name the operator declared — what a recorded loop may be
    #: resolved against (:func:`the_loop.graph.model.resolve_outer_loop`).
    loops: Tuple[str, ...] = ()

    @classmethod
    def from_mapping(
        cls, data: Optional[dict], graphs: Optional[Any] = None
    ) -> "ControlConfig":
        """``routing.control`` — its keywords, and the command bindings its
        ``commands`` block declares (issue-343).

        ``graphs`` is the top-level ``graphs`` list (the loader also fans it into
        ``routing._graphs``, which is where the dispatcher reads it from): a
        binding may name one of those, or a shipped loop. Parsed strictly: a
        malformed binding, or one naming a graph nobody declared, raises rather
        than reading as "no commands".
        """
        data = data or {}
        configured = data.get("keywords") or {}
        keywords = dict(DEFAULT_KEYWORDS)
        for command in COMMANDS:
            if command in configured:
                # An empty string disables that ONE command (documented), which
                # is why this is not a truthiness filter.
                keywords[command] = str(configured[command] or "").strip()
        open_keywords = dict(DEFAULT_OPEN_KEYWORDS)
        for command in OPEN_COMMANDS:
            if command in configured:
                open_keywords[command] = str(configured[command] or "").strip()
        for command, keyword in open_keywords.items():
            clash = next(
                (c for c, k in keywords.items() if k and k.lower() == keyword.lower()),
                None,
            )
            if keyword and clash is not None:
                # An open word spelled like a control word would let anyone who
                # can comment type the control word's keyword and have it read
                # as theirs to use. Refused at load.
                from .graph.model import GraphConfigError

                raise GraphConfigError(
                    f"CLI config: `routing.control.keywords.{command}` is "
                    f"{keyword!r}, which `{clash}` already uses"
                )
        bindings: Dict[str, str] = {}
        # Imported here, not at the top: this module is below the graph package,
        # which imports it back (the catalog validates words against COMMANDS).
        from .graph.catalog import parse_catalog, read_bindings

        catalog = parse_catalog(graphs)
        loops: Tuple[str, ...] = catalog.names
        for word, binding in read_bindings(data.get("commands"), catalog).items():
            bindings[word] = binding.graph
            if word in COMMANDS:
                continue
            # A new command's keyword: the operator's, else the shipped family's
            # prefix plus the word.
            keyword = binding.keyword or f"the-loop {word}"
            clash = next(
                (c for c, k in keywords.items() if k and k.lower() == keyword.lower()),
                None,
            )
            if clash is not None:
                # Two commands on one keyword would make every comment carrying
                # it ambiguous — refused now, not at 2am.
                from .graph.model import GraphConfigError

                raise GraphConfigError(
                    f"CLI config: the new command {word!r} would use the keyword "
                    f"{keyword!r}, which `{clash}` already uses"
                )
            keywords[word] = keyword
        return cls(
            enabled=bool(data.get("enabled", True)),
            require_start_command=bool(data.get("requireStartCommand", True)),
            keywords=keywords,
            open_keywords=open_keywords,
            github=GitHubApiConfig.from_mapping(data.get("_github")),
            bindings=bindings,
            loops=loops,
        )

    def keyword(self, command: str) -> str:
        return self.keywords.get(command, "")

    def open_keyword(self, command: str) -> str:
        """An open command's keyword, or ``""`` when it — or all of control — is off."""
        return self.open_keywords.get(command, "") if self.enabled else ""

    @property
    def custom_commands(self) -> Tuple[str, ...]:
        """The operator's NEW command words — bound, and not a built-in command."""
        return tuple(word for word in self.bindings if word not in COMMANDS)


@dataclass(frozen=True)
class ControlResult:
    """What a comment body asked for: one command, ambiguity, or nothing.

    ``command`` is one of :data:`COMMANDS` or ``None``. ``ambiguous`` is set when
    the body opened two lines with two or more *different* commands — the caller
    must execute none of them, and routes the comment as conversation
    (issue-498).

    ``subjects`` carries the command's argument for the two classes of command that
    have one (:data:`ARGUMENT_COMMANDS`): the ``@login`` tokens that followed a
    collaborator keyword (issue-307), canonicalised by
    :func:`the_loop.collaborators.parse_subjects`, or the ``<type>@<target>`` tokens
    that followed a channel keyword (issue-375), canonicalised by
    :func:`the_loop.workchannels.parse_channel_refs`. Either way each entry is a
    token that matched a fixed grammar, never body text. Empty for every other
    command, and empty for an argument command whose body named nothing — which
    the caller refuses rather than guessing at.

    ``slack`` is the collaborator commands' second argument list (issue-389): the
    member ids the ``slack:U…`` tokens named, canonicalised by the same parser. A
    collaborator command with both lists empty named nobody.

    ``listen`` is the channel commands' option (issue-389 R2.1): the mode one
    ``--listen <mode>`` token on the keyword's line named, or ``""`` when there was
    none — the caller's default applies. ``refusal`` is set, and ``subjects``
    emptied, when that token named a mode that is not one: the whole command is
    refused rather than declared with a default the person did not ask for, and
    the text names the two modes for the person who typed it.

    A NEW command the operator declared (issue-343) is reported as ``start``
    with :attr:`loop` set and the word in :attr:`matched`: it arms exactly as
    ``start`` does, so every seam that handles ``start`` handles it unchanged.
    """

    command: Optional[str] = None
    ambiguous: bool = False
    matched: List[str] = field(default_factory=list)
    subjects: List[str] = field(default_factory=list)
    slack: List[str] = field(default_factory=list)
    listen: str = ""
    refusal: str = ""
    #: The operator's own loop this arming command selects (issue-343), looked
    #: up from :attr:`ControlConfig.bindings` by the matched word — never body
    #: text. ``""`` when the command selects what it always did.
    loop: str = ""

    def __bool__(self) -> bool:
        return self.command is not None or self.ambiguous


#: The channel commands' one option (issue-389): ``--listen <mode>``.
LISTEN_FLAG = "--listen"

#: Trailing characters the mode's token may collect from prose ("…--listen all.").
_TRAILING_PUNCTUATION = ".,;:!?)]}>\"'`"


def _parse_channels(text: str) -> Tuple[List[str], str, str]:
    """``(refs, listen, refusal)`` for the text after a channel keyword.

    ``refs`` is :func:`the_loop.workchannels.parse_channel_refs`'s run, as
    canonical strings. ``listen`` is the mode one ``--listen <mode>`` token names
    — read anywhere on the **keyword's line**, either side of the refs, and
    removed before the refs are scanned so the order does not matter — or ``""``.
    A ``--listen`` whose mode is not one of the two refuses the whole command:
    ``refs`` is empty and ``refusal`` says why, naming both modes (A12).
    """
    from .workchannels import LISTEN_MODES, parse_channel_refs

    line, _, rest = str(text or "").partition("\n")
    tokens = [token for token in re.split(r"[\s,]+", line.strip()) if token]
    listen = ""
    flag = next(
        (index for index, token in enumerate(tokens) if token.lower() == LISTEN_FLAG),
        None,
    )
    if flag is not None:
        mode = (
            tokens[flag + 1].rstrip(_TRAILING_PUNCTUATION).lower()
            if flag + 1 < len(tokens)
            else ""
        )
        if mode not in LISTEN_MODES:
            return (
                [],
                "",
                strings.t(
                    "control.listen.refusal",
                    flag=LISTEN_FLAG,
                    modes=" | ".join(LISTEN_MODES),
                )
                + (strings.t("control.listen.refusal-not", mode=mode) if mode else ""),
            )
        listen = mode
        del tokens[flag : flag + 2]
    refs = [
        channel.ref for channel in parse_channel_refs(" ".join(tokens) + "\n" + rest)
    ]
    return refs, listen, ""


def parse_command(body: Optional[str], config: ControlConfig) -> ControlResult:
    """The control command ``body`` carries, if any (pure, side-effect free).

    Whole-token, case-insensitive matching of the configured keywords, anchored
    (issue-498): the body must **open** with a keyword, and a further keyword
    counts only when it opens a line — anything else is prose. A body with the
    *same* command repeated is that command; a body with two different ones is
    :attr:`ControlResult.ambiguous` and must not be acted on.
    """
    if not config.enabled or not body:
        return ControlResult()
    body = body.lstrip()
    found: List[str] = []
    patterns: Dict[str, str] = {}
    opens = False
    for command in (*COMMANDS, *config.custom_commands):
        keyword = config.keyword(command)
        if not keyword:
            continue
        pattern = "^" + re.escape(keyword) + _BOUNDARY_AFTER
        patterns[command] = pattern
        if re.search(pattern, body, re.IGNORECASE | re.MULTILINE):
            found.append(command)
            opens = opens or bool(re.match(pattern, body, re.IGNORECASE))
    if not opens:
        return ControlResult()
    if len(found) > 1:
        return ControlResult(ambiguous=True, matched=found)
    command = found[0]
    if command not in COMMANDS:
        # One of the operator's own words (issue-343): `start`, onto its loop.
        return ControlResult(
            command=START, matched=found, loop=config.bindings[command]
        )
    subjects: List[str] = []
    slack: List[str] = []
    listen = ""
    if command in ARGUMENT_COMMANDS:
        # Every occurrence, not just the first: two lines each naming one subject is
        # the natural way to write this, and honouring only the first would silently
        # drop the second. What each contributes is the argument parser's output — a
        # run of valid tokens, ending at the first that is not one — so the prose
        # around them reaches nothing. Which parser is the command's: a login or a
        # Slack id for the collaborator pair (issue-307, issue-389), a channel ref
        # for the channel pair (issue-375).
        for match in re.finditer(patterns[command], body, re.IGNORECASE | re.MULTILINE):
            rest = body[match.end() :]
            if command in COLLABORATOR_COMMANDS:
                parsed = parse_subjects(rest)
                found_subjects = parsed.logins
                slack.extend(member for member in parsed.slack if member not in slack)
            else:
                found_subjects, mode, refusal = _parse_channels(rest)
                if refusal:
                    # One bad option refuses every occurrence: a body that says
                    # `--listen everything` on one line and names a room on the
                    # next did not ask for that room with the default.
                    return ControlResult(
                        command=command, matched=found, refusal=refusal
                    )
                listen = mode or listen
            for subject in found_subjects:
                if subject not in subjects:
                    subjects.append(subject)
    return ControlResult(
        command=command,
        matched=found,
        subjects=subjects,
        slack=slack,
        listen=listen,
        # An overridden arming command (issue-343); bindings only ever hold a
        # spawn command or a new word, so nothing else can pick up a loop here.
        loop=config.bindings.get(command, "") if command in SPAWN_COMMANDS else "",
    )


def open_command(body: Optional[str], config: ControlConfig) -> str:
    """The OPEN command ``body`` is, or ``""`` (issue-557; pure, side-effect free).

    The same anchor as :func:`parse_command` — the body must open with the
    keyword, as a whole token — and one rule more: no line of the body may open
    with any OTHER configured keyword. A comment that says `the-loop quiz-taken`
    and `the-loop stop` is not an open command with a control command attached;
    it is not an open command at all, and takes the ordinary path, where an
    unauthorized author's comment is dropped as it always was.

    Returns a constant from :data:`OPEN_COMMANDS`, never a piece of the body.
    """
    if not config.enabled or not body:
        return ""
    text = body.lstrip()
    found = ""
    for command in OPEN_COMMANDS:
        keyword = config.open_keyword(command)
        if keyword and re.match(
            re.escape(keyword) + _BOUNDARY_AFTER, text, re.IGNORECASE
        ):
            found = command
    if not found:
        return ""
    others = [config.keyword(c) for c in (*COMMANDS, *config.custom_commands)]
    others += [config.open_keyword(c) for c in OPEN_COMMANDS if c != found]
    for keyword in others:
        if keyword and re.search(
            "^" + re.escape(keyword) + _BOUNDARY_AFTER,
            text,
            re.IGNORECASE | re.MULTILINE,
        ):
            return ""
    return found


def command_comment(
    command: str,
    config: ControlConfig,
    actor: str = "",
    subject: str = "",
    invocation: str = "",
    address: str = "",
    listen: str = "",
) -> str:
    """The comment body the CLI posts for a control action (issue-106 R4.2).

    Carries the **same keyword** an authorized user would have typed, so the
    ticket reads identically however the command was issued, plus a line saying
    it came from the CLI. Marked with the loop-prevention marker
    (:func:`the_loop.authz.mark_self_authored`) because the action has *already*
    been applied locally — without it, both ingress paths would read the-loop's
    own comment back and apply it again (the issue-104 contract).

    Built only from the configured keyword, the local ``actor`` name and — for the
    two classes of command that take an argument — a ``subject`` the caller has
    already validated: a GitHub login (``dana`` or ``@dana``), a Slack member id
    spelled as the keyword reads it (``slack:U0456GHIJ``, issue-389) or a channel
    ref (issue-375). No payload-derived text reaches it.

    ``invocation`` names the CLI form to quote; it defaults to
    ``the-loop sessions <command>``, which is right for the session verbs and
    wrong for the two top-level collaborator ones.

    ``address`` is the posting **instance's** name (issue-322): a named instance
    adds ``instance:<name>`` to the keyword line so the thread says which
    instance acted. Every instance — this one included — ignores the comment
    through the self-authored marker; the token is for the humans and for a
    future manager reading the thread. Like ``subject``, it is a value the
    caller validated (``instance.NAME_RE``), never text from an event.

    ``listen`` is a channel command's mode (issue-389): when given, the line
    carries ``--listen <mode>`` so the thread says how the room listens and
    :func:`parse_command` reads the same command back.
    """
    keyword = config.keyword(command) or command
    # How the argument is spelled is the COMMAND's, never the caller's: a login
    # is `@dana`, a Slack id is `slack:U…` and a channel ref is `slack@C0123ABCD`,
    # and a second parameter saying which would be a way for the two to disagree
    # (issue-375).
    if subject:
        if command in CHANNEL_COMMANDS or subject.startswith(SLACK_TOKEN_PREFIX):
            line = f"{keyword} {subject}"
        else:
            line = f"{keyword} @{subject.lstrip('@')}"
    else:
        line = keyword
    if listen and command in CHANNEL_COMMANDS:
        line = f"{line} {LISTEN_FLAG} {listen}"
    if address:
        line = f"{line} instance:{address}"
    who = strings.t("control.cli-mirror.by-actor", actor=actor) if actor else ""
    invocation = invocation or f"the-loop sessions {command}"
    return mark_self_authored(
        f"{line}\n\n"
        + strings.t("control.cli-mirror.footer", who=who, invocation=invocation)
    )


@dataclass
class ControlRecord:
    """The last control command recorded for a work item."""

    ref: str
    command: str
    source: str = "comment"  # comment | cli
    actor: str = ""
    requested_at: str = ""
    note: str = ""  # e.g. the comment url
    # Which instance of the-loop recorded it (issue-322) — "" for an unnamed
    # instance and for every record written before the field existed. The
    # portable record travels; this is how a reader elsewhere (a future manager)
    # learns who took the work item.
    instance: str = ""
    # The operator's own loop the arming command selected (issue-343) — "" when
    # it selected what its command always does, and in every older record.
    # Resolved against the operator's CURRENT declaration when read, never
    # trusted as written: a portable record is a file like any other.
    loop: str = ""
    # The spawn command that armed the work item (issue-524) — `review`,
    # `contribute`, … — carried through a later `pause` or `resume`, which
    # would otherwise overwrite the only record of which loop the session
    # walks. "" on a record its own command armed, and in every older record.
    armed_by: str = ""

    def to_dict(self) -> dict:
        data = {
            "ref": self.ref,
            "command": self.command,
            "source": self.source,
            "actor": self.actor,
            "requestedAt": self.requested_at,
            "note": self.note,
            "instance": self.instance,
        }
        if self.loop:
            data["loop"] = self.loop
        if self.armed_by:
            data["armedBy"] = self.armed_by
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "ControlRecord":
        return cls(
            ref=str(data["ref"]),
            command=str(data["command"]),
            source=str(data.get("source") or "comment"),
            actor=str(data.get("actor") or ""),
            requested_at=str(data.get("requestedAt") or ""),
            note=str(data.get("note") or ""),
            instance=str(data.get("instance") or ""),
            loop=str(data.get("loop") or ""),
            armed_by=str(data.get("armedBy") or ""),
        )


def _as_ref(work_item: Union[str, WorkItemRef]) -> WorkItemRef:
    if isinstance(work_item, WorkItemRef):
        return work_item
    return WorkItemRef.parse(work_item)


class ControlStore:
    """The ``control`` section of each work item's portable record.

    Storage moved in issue-128: the last command per work item is now a section
    of ``<state.root>/portable/<slug>.json`` (:class:`the_loop.workitem.WorkItemStore`)
    rather than its own file under ``<registry dir>/control/``. The reason is
    portability, not tidiness — "an authorized user asked for this to be running"
    is true on any machine, so it belongs beside the other portable half (what
    the poller has seen) and away from the session handle, which is not. The
    public API here is unchanged, and a pre-issue-128 control record is still
    read (once) so an upgrade never forgets what was armed.

    A store whose directory cannot be read degrades to "nothing recorded": the
    daemon then simply refuses to spawn on its own (fail closed), rather than
    failing an event.
    """

    def __init__(self, root: Union[str, Path], legacy: Optional[LegacyLayout] = None):
        self.store = WorkItemStore(root, legacy=legacy)

    @property
    def root(self) -> Path:
        return self.store.root

    def frozen_graph(
        self, work_item: Union[str, WorkItemRef]
    ) -> Optional[Dict[str, Any]]:
        """The `graph` section of a work item frozen **before issue-368**.

        A legacy reader, and only that. Which phases a work item walks, the
        surface it is iterated on, how many sessions its pull requests get and
        what it runs on are all recorded in the work item's own checked-in
        `work-item-state.json`; nothing writes this section any more. The
        dispatcher consults it when the state file says nothing, so a work item
        in flight across the upgrade keeps the routing it froze — and it is
        never rewritten. ``None`` for every work item frozen since.
        """
        return self.store.section(work_item, GRAPH)

    # -- closure (issue-329) ------------------------------------------------------

    def record_ended(
        self, work_item: Union[str, WorkItemRef], ended: Dict[str, Any]
    ) -> None:
        """Stamp the work item as ended upstream (issue-329).

        Beside `control` and `graph` in the same **portable** record, for the same
        reason: "this work item is over — closed or merged, when, by whom" is true
        on any machine. Written by the dispatcher's one close path, whichever
        ingress delivered the closure; the two attention surfaces read it to
        demote the item instead of asking a human about it (decision-113).
        """
        stamp = dict(ended)
        stamp.setdefault("at", _utcnow())
        self.store.write_section(work_item, ENDED, stamp)

    def ended(self, work_item: Union[str, WorkItemRef]) -> Optional[Dict[str, Any]]:
        """What :meth:`record_ended` wrote, or ``None`` while the item is open.

        Only a mapping counts: a malformed stamp reads as *not ended*, which fails
        towards showing the item — the safe direction for an attention surface.
        """
        section = self.store.section(work_item, ENDED)
        return section if isinstance(section, dict) else None

    def mark_started(self, work_item: Union[str, WorkItemRef]) -> bool:
        """Record that the ``work_item_start`` lifecycle hooks ran for this arming
        (issue-344). True when this call made the mark — the caller runs the hooks
        exactly then; False when the arming was already marked, so a spawn path
        re-entered after a deferral asks nothing twice."""
        if isinstance(self.store.section(work_item, LIFECYCLE), dict):
            return False
        self.store.write_section(work_item, LIFECYCLE, {"startedAt": _utcnow()})
        return True

    def clear_started(self, work_item: Union[str, WorkItemRef]) -> bool:
        """Forget the ``work_item_start`` mark — the item ended, or a hook refused the
        start — so the next arming asks the hooks again. False if there was none."""
        if self.store.section(work_item, LIFECYCLE) is None:
            return False
        self.store.write_section(work_item, LIFECYCLE, None)
        return True

    def clear_ended(self, work_item: Union[str, WorkItemRef]) -> bool:
        """Forget the closure stamp (the item was reopened). False if there was none.

        Reads the raw section rather than :meth:`ended`, so a malformed stamp is
        cleared too rather than left behind as an unreadable husk.
        """
        if self.store.section(work_item, ENDED) is None:
            return False
        self.store.write_section(work_item, ENDED, None)
        return True

    def record(
        self,
        work_item: Union[str, WorkItemRef],
        command: str,
        source: str = "comment",
        actor: str = "",
        note: str = "",
        instance: str = "",
        loop: str = "",
    ) -> ControlRecord:
        """Persist ``command`` as the work item's current control state.

        ``loop`` is the operator's own loop an arming command selected
        (issue-343), carried from :attr:`ControlResult.loop`. A ``pause`` or
        ``resume`` keeps the loop the item was armed with — its spawn command
        and selected loop — because neither command selects one (issue-524).
        """
        if command not in COMMANDS:
            raise ValueError(f"unknown control command {command!r}")
        item = _as_ref(work_item)
        armed_by = ""
        if command in (PAUSE, RESUME):
            previous = self.get(item)
            if previous is not None:
                armed_by = previous.armed_by or (
                    previous.command if previous.command in SPAWN_COMMANDS else ""
                )
                loop = loop or previous.loop
        record = ControlRecord(
            ref=item.ref,
            command=command,
            source=source,
            actor=actor,
            requested_at=_utcnow(),
            note=note,
            instance=instance,
            loop=loop,
            armed_by=armed_by,
        )
        self.store.write_section(item, CONTROL, record.to_dict())
        logger.info(
            "recorded control command %s for %s (source=%s)", command, item.ref, source
        )
        return record

    def get(self, work_item: Union[str, WorkItemRef]) -> Optional[ControlRecord]:
        section = self.store.section(work_item, CONTROL)
        if not section:
            return None
        try:
            return ControlRecord.from_dict(section)
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning(
                "skipping unreadable control record for %s: %s", work_item, exc
            )
            return None

    def start_requested(self, work_item: Union[str, WorkItemRef]) -> bool:
        """Whether an authorized user asked for this work item to be running.

        True when the **last** recorded command was ``start`` or ``resume``, so
        a later ``pause``/``stop`` durably disarms the item: a labelled work item
        that was stopped does not quietly re-spawn on the next event.
        """
        record = self.get(work_item)
        return record is not None and record.command in _ARMING_COMMANDS

    def clear(self, work_item: Union[str, WorkItemRef]) -> bool:
        """Forget a work item's control state (it ended). False if there was none.

        Only the control section goes: the poll section of the same record is the
        poller's to drop, and it does so on the same closure path.
        """
        if self.get(work_item) is None:
            return False
        self.store.write_section(work_item, CONTROL, None)
        return True


#: The file's name under ``<state.root>/local/``.
CONTROL_DELIVERIES_FILE = "control-deliveries.json"


class ControlDeliveries:
    """The control comments this machine already executed, by delivery id
    (issue-475, R6.4) — ``<state.root>/local/control-deliveries.json``.

    A Jira comment reaches the dispatcher twice when both ingresses run: once by
    the webhook doorbell, once by the poller, two processes with two in-memory
    dedupers. A delivery is deduplicated at the session (``recent_deliveries``),
    but a control command is executed BEFORE that — so it needs its own
    persisted, cross-process answer to "already executed?". :meth:`claim` is that
    answer, check and record in one step under a ``flock`` on ``<file>.lock``.

    Bounded: the newest :attr:`limit` ids are kept, enough to span the window in
    which both ingresses can see one comment. Best-effort like every local
    file: an unreadable file reads as empty, and a write that fails is logged
    and the claim granted — a lost record can only cost a repeat, never a drop.
    """

    limit = 256

    def __init__(self, path: Union[str, Path]):
        self.path = Path(path)

    @classmethod
    def beside(cls, portable_dir: Union[str, Path]) -> "ControlDeliveries":
        """The file for the state root holding ``portable_dir``
        (:attr:`the_loop.state.StateLayout.control_deliveries`)."""
        return cls(Path(portable_dir).parent / "local" / CONTROL_DELIVERIES_FILE)

    @contextmanager
    def _locked(self):
        from . import runlock

        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not runlock.HAVE_FLOCK:
            yield
            return
        fd = os.open(
            str(self.path) + ".lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600
        )
        try:
            runlock.fcntl.flock(fd, runlock.fcntl.LOCK_EX)
            yield
        finally:
            try:
                runlock.fcntl.flock(fd, runlock.fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _read(self) -> List[str]:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            return []
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("could not read %s: %s", self.path, exc)
            return []
        ids = (data or {}).get("deliveries") if isinstance(data, dict) else None
        return (
            [str(i) for i in ids if isinstance(i, str)] if isinstance(ids, list) else []
        )

    def _write(self, ids: List[str]) -> None:
        handle = tempfile.NamedTemporaryFile(
            "w", dir=str(self.path.parent), delete=False, encoding="utf-8"
        )
        with handle:
            json.dump({"deliveries": ids}, handle, indent=2)
            handle.write("\n")
        os.replace(handle.name, self.path)

    def release(self, delivery_id: str) -> bool:
        """Forget ``delivery_id``'s claim, so its re-forward executes again.

        For a delivery the dispatcher hands back for a retry (``deduper.discard``)
        after its command failed — a spawn whose workspace prep raised. Left
        held, the retry would settle ``already-processed`` and the command would
        never run (self-review R2-2). ``False`` when nothing was held; a failed
        write is logged, as :meth:`claim`'s is.
        """
        try:
            with self._locked():
                ids = self._read()
                if delivery_id not in ids:
                    return False
                self._write([i for i in ids if i != delivery_id])
        except OSError as exc:
            logger.warning(
                "could not release control delivery %s in %s: %s",
                delivery_id,
                self.path,
                exc,
            )
            return False
        return True

    def claim(self, delivery_id: str) -> bool:
        """Record ``delivery_id``; ``False`` when it was already recorded."""
        try:
            with self._locked():
                ids = self._read()
                if delivery_id in ids:
                    return False
                ids.append(delivery_id)
                self._write(ids[-self.limit :])
        except OSError as exc:
            logger.warning(
                "could not record control delivery %s in %s: %s",
                delivery_id,
                self.path,
                exc,
            )
        return True
