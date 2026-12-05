"""The channel contract: the event, the results, and loading from config.

Since issue-309 (decision-103) a channel is a **peer on one event bus**: it
``subscribes`` to the event types it receives, ``may_publish`` the ones a message on
it is granted to become, ``post``s an event it rendered itself — and one channel, the
**ledger**, additionally ``record``s every event that originated elsewhere. The bus
(:mod:`.bus`) is the only caller of a channel; nothing else in the-loop posts to one.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Mapping,
    Optional,
    Protocol,
    Tuple,
    runtime_checkable,
)

from .. import strings
from ..identity import Principal

logger = logging.getLogger("the-loop.channels")

__all__ = [
    "CHANNEL_PROVIDERS",
    "DEFAULT_EVENTS",
    "DEFAULT_PUBLISH",
    "LEDGERS",
    "Loader",
    "VERBOSITIES",
    "Channel",
    "ChannelError",
    "Conversational",
    "Event",
    "InboundReply",
    "Ledger",
    "OutboundEvent",
    "PostResult",
    "PublishResult",
    "RoutedLedger",
    "jira_configured",
    "ledger_name",
    "load_channels",
    "load_ledger",
    "new_event_id",
    "render",
]

#: The event types a channel subscribes to when its config names none: the two
#: that need a person. The ask is the one conversation-shaped event the loop
#: emitted first, and the stall notice says a session stopped with work still
#: to do. A channel that wants more opts in per event type.
DEFAULT_EVENTS: Tuple[str, ...] = ("session.awaiting_input", "session.stalled")

#: The grant a channel holds when its config names none: a message is input to
#: the waiting session and nothing more — 12.1.0's behaviour, exactly.
DEFAULT_PUBLISH: Tuple[str, ...] = ("work-item.reply",)

VERBOSITIES: Tuple[str, ...] = ("quiet", "normal", "verbose")

#: The ledgers this release ships. The key is the extension point the owner named;
#: a second value is a second provider (decision-103 D8) — Jira since issue-475.
LEDGERS: Tuple[str, ...] = ("github", "jira")


class ChannelError(RuntimeError):
    """A channel operation could not be performed. Callers record, never crash."""


@dataclass(frozen=True)
class Event:
    """One thing that happened, channel-neutral — the only currency of the bus.

    ``text`` is the message itself; ``url`` the human's link to where it lives on
    the ledger; ``detail`` context a verbose channel may render; ``source`` the
    channel (or ``loop``/``cli``) it came from — the bus never posts an event back
    to its source; ``actor`` the person who caused it, resolved from config.

    ``summary`` (issue-393 B1/R8) is the agent's own 2–3 sentence account of what
    it decided and what it is least sure of — what a reviewer on a phone actually
    wants from a gate, in place of the document's first 1,500 characters. It is
    optional and untrusted-adjacent (the session writes it): a renderer treats it
    as text, capped and with mentions neutralised, and builds a short form from
    the text when it is absent (issue-549 R3). No consumer requires it.

    ``event_id`` (issue-549) names this one occurrence. :func:`~the_loop.channels.bus.publish`
    mints it when the publisher left it empty, and the outbox keeps it across a
    replay, so a channel can recognise an event it has already delivered and a
    retry never posts twice. Empty only on an event that never went through the bus.
    """

    event_type: str
    work_item: str
    text: str
    url: str = ""
    detail: Mapping[str, str] = field(default_factory=dict)
    source: str = "loop"
    actor: Optional[Principal] = None
    summary: str = ""
    event_id: str = ""


def new_event_id() -> str:
    """A fresh event id: random, unique across the processes that publish."""
    return uuid.uuid4().hex


#: The pre-issue-309 name, kept so embedders and the standing-session module read on.
OutboundEvent = Event


@dataclass(frozen=True)
class PostResult:
    """What one channel did with one event."""

    channel: str
    ok: bool
    error: str = ""
    thread: str = ""  # provider-specific conversation handle (Slack: thread ts)
    url: str = ""  # where the record lives, when the channel can say (the ledger)
    ref: str = ""  # a work item the record created (`work-item.create`)


@dataclass(frozen=True)
class PublishResult:
    """What the bus did with one event: the ledger's record, then the fan-out."""

    record: Optional[PostResult] = None
    posts: List[PostResult] = field(default_factory=list)

    @property
    def recorded(self) -> bool:
        return bool(self.record and self.record.ok)

    @property
    def delivered(self) -> bool:
        return any(post.ok for post in self.posts)


@dataclass(frozen=True)
class InboundReply:
    """One message that arrived through a channel, normalized.

    ``work_item`` is resolved from the channel's own bindings — empty means the
    message could not be attributed to a conversation the-loop started, and the
    pipeline drops it as ``unmapped`` (unless it is a top-level message on a
    channel holding the ``work-item.create`` grant, which ``top_level`` marks).
    ``is_bot`` flags messages authored by any bot (the-loop's own included),
    dropped before authorization.
    """

    channel: str
    work_item: str
    author: str
    text: str
    thread: str
    ts: str
    is_bot: bool = False
    top_level: bool = False
    channel_id: str = ""
    #: Whether the member addressed the-loop (issue-389 R3.1): the event was an
    #: ``app_mention``, a message shortcut or the modal. The grammar after the
    #: mention is read only then; a plain message in a DM or an ``all`` room is
    #: the reply it always was, whatever its first word.
    addressed: bool = False
    #: The message's file objects, as Slack sent them (issue-416): read by the
    #: pipeline when the message is forwarded, so a screenshot or a voice note
    #: reaches the session beside the words. A message without files carries
    #: the empty tuple, and nothing downstream changes for it.
    files: Tuple[Mapping[str, Any], ...] = ()
    #: The work item whose declared room this message was typed in, when the
    #: message was attributed to a pull request that work item's room carries:
    #: a reply under a message about that pull request. The speaker check
    #: reads this work item's roster for such a reply, in place of the pull
    #: request's, so the room hears exactly the people it heard when every
    #: reply in it was the work item's. Empty everywhere else.
    room_work_item: str = ""


class Channel(Protocol):
    """Every conversation surface looks the same to the bus."""

    name: str

    def subscribes(self, event_type: str) -> bool: ...

    def may_publish(self, event_type: str) -> bool: ...

    def post(self, event: Event) -> PostResult: ...


@runtime_checkable
class Conversational(Protocol):
    """A channel with a conversation of its own to open (issue-317).

    The Slack bot is one — a thread per work item — so a start can open it
    before any event. The ledger is **not** one: the work item *is* its
    conversation, and the bus skips a channel that lacks ``open``. ``open`` is
    idempotent — a bound work item gets its thread back and nothing is posted —
    and raises :class:`ChannelError` where ``post`` would.
    """

    def open(self, work_item: str) -> PostResult: ...


class Ledger(Protocol):
    """The channel of record: a channel that also writes down what others said."""

    name: str

    def record(self, event: Event) -> PostResult: ...


def render(event: Event, verbosity: str) -> str:
    """``event`` as one plain-text message at ``verbosity`` (R2.2, issue-245).

    The levels are strict supersets — quiet ⊂ normal ⊂ verbose — so turning
    verbosity down never changes the words, only how many of them there are.
    An unknown verbosity renders ``normal``: the safe middle, never silence.
    """
    link = f" — {event.url}" if event.url else ""
    quiet = strings.t(
        "channels.base.render.quiet",
        event_type=event.event_type,
        work_item=event.work_item,
        link=link,
    )
    if verbosity == "quiet":
        return quiet
    normal = f"{quiet}\n\n{event.text}"
    if verbosity != "verbose":
        return normal
    detail = "\n".join(f"{key}: {value}" for key, value in event.detail.items())
    return f"{normal}\n\n{detail}" if detail else normal


def jira_configured(cli_config: Optional[Mapping[str, Any]]) -> bool:
    """Whether ``integrations.jira`` names a site and a deployment (issue-475)."""
    from ..jiraapi import JiraApiConfig

    return JiraApiConfig.from_cli_config(dict(cli_config or {})).configured


def ledger_name(cli_config: Optional[Mapping[str, Any]]) -> str:
    """The configured ledger — ``github`` by default; an unknown name resolves
    to ``github`` with an error logged (load refuses it; this is the runtime's
    belt and braces, and it never resolves to *no* ledger).

    Since issue-475 the value means one thing: the tracker ``work-item.create``
    opens tickets in. Every other event is recorded on its own work item's
    tracker (:class:`RoutedLedger`). ``jira`` without a configured
    ``integrations.jira`` has nowhere to open a ticket, and resolves to
    ``github`` the same loud way."""
    section = (dict(cli_config or {}).get("channels") or {}) if cli_config else {}
    name = (
        str((section or {}).get("ledger") or "github")
        if isinstance(section, Mapping)
        else "github"
    )
    if name not in LEDGERS or (name == "jira" and not jira_configured(cli_config)):
        logger.error(
            "channels.ledger %r is not one of %s (jira needs integrations.jira) "
            "— recording on 'github'",
            name,
            "/".join(LEDGERS),
        )
        return "github"
    return name


class RoutedLedger:
    """The ledger of a deployment with more than one tracker (issue-475, §C7).

    Each event is recorded on the tracker of **its own work item** — a Jira
    work item's events on its Jira ticket, a pull request's on GitHub — and
    ``work-item.create``, which has no work item yet, on ``default`` (the
    configured ``channels.ledger``). An event whose work item belongs to no
    configured tracker is a failed record, never a guess.
    """

    name = "ticket"

    def __init__(self, ledgers: Mapping[str, "Ledger"], default: str = "github"):
        self.ledgers: Dict[str, Ledger] = dict(ledgers)
        self.default = default if default in self.ledgers else "github"

    def subscribes(self, event_type: str) -> bool:
        return False

    def may_publish(self, event_type: str) -> bool:
        return False

    def post(self, event: Event) -> PostResult:
        return self.record(event)

    def route(self, event: Event) -> "Ledger":
        """The ledger ``event`` is recorded on; raises ``ValueError`` for none."""
        if event.event_type == "work-item.create":
            return self.ledgers[self.default]
        from ..sessions import WorkItemRef

        provider = WorkItemRef.parse(event.work_item).provider
        ledger = self.ledgers.get(provider)
        if ledger is None:
            raise ValueError(f"{event.work_item}: no {provider} ledger is configured")
        return ledger

    def name_for(self, event: Event) -> str:
        """The name of the ledger ``event`` lands on — what the bus compares
        with the event's source, so nothing is recorded back where it came from."""
        try:
            return self.route(event).name
        except ValueError:
            return self.name

    def record(self, event: Event) -> PostResult:
        try:
            ledger = self.route(event)
        except ValueError as exc:
            return PostResult(channel=self.name, ok=False, error=str(exc))
        return ledger.record(event)


def load_ledger(cli_config: Optional[Mapping[str, Any]]) -> Ledger:
    """The ledger channel. Always exists: GitHub needs no `channels` section.

    With ``integrations.jira`` configured it is a :class:`RoutedLedger` over the
    GitHub and the Jira ledgers (issue-475); without, the GitHub ledger itself,
    exactly as before.
    """
    from .github import GitHubLedger

    config = dict(cli_config or {})
    github = GitHubLedger(config)
    if not jira_configured(config):
        return github
    from .jira import JiraLedger

    return RoutedLedger(
        {"github": github, "jira": JiraLedger(config)}, default=ledger_name(config)
    )


#: ``(cli_config, client_factory) -> Channel | None`` — build one channel type
#: from the CLI config, or ``None`` when that type is absent, disabled or
#: malformed (loudly, in the malformed case). The loader's contract is the
#: bus's fail-closed one: config in, an enabled channel or nothing out.
Loader = Callable[[Mapping[str, Any], Optional[Callable]], Optional[Channel]]


def _load_slack(config: Mapping[str, Any], client_factory: Optional[Callable]):
    from .slack import SlackBotChannel, SlackChannelConfig, slack_state_path

    slack_config = SlackChannelConfig.from_mapping(config)
    if not slack_config.enabled:
        return None
    # the config rides along (issue-519): the channel's posting path reads the
    # `gateway` block from it, and the attachment directory its state layout
    return SlackBotChannel(
        slack_config,
        slack_state_path(config),
        client_factory=client_factory,
        cli_config=config,
    )


def _load_jira(config: Mapping[str, Any], client_factory: Optional[Callable]):
    from .jira import load_jira_channel

    return load_jira_channel(config, client_factory)


#: The channel types this process can load, ``name → loader`` (issue-378 R6.2).
#: **The extension point**: the next type — Jira, WhatsApp — is a row here plus
#: a module, and the bus, the runtime and the dispatcher never learn its name.
#: Module-level and mutable on purpose, so an embedder registers its own without
#: forking the loader. Walked in declaration order.
CHANNEL_PROVIDERS: Dict[str, Loader] = {"slack": _load_slack, "jira": _load_jira}


def load_channels(
    cli_config: Optional[Mapping[str, Any]], client_factory=None
) -> List[Channel]:
    """The enabled **subscriber** channels from the CLI config's ``channels``
    section — the ledger is loaded separately (:func:`load_ledger`).

    Fail closed at every step (R6.1): no section, a disabled channel or a
    malformed one yields nothing — a malformed one loudly, because silence
    here would read as "configured and quiet" to the operator who wrote it.
    Which types exist is :data:`CHANNEL_PROVIDERS`; this function names none.
    """
    config = dict(cli_config or {})
    section = config.get("channels")
    if not section:
        return []
    if not isinstance(section, Mapping):
        logger.error(
            "channels: the config section is not a mapping — every channel "
            "is disabled (fail closed)"
        )
        return []
    loaded: List[Channel] = []
    for name, load in CHANNEL_PROVIDERS.items():
        try:
            channel = load(config, client_factory)
        except Exception:  # noqa: BLE001 — one provider's fault never hides the rest
            logger.exception("channels: could not load the %s channel", name)
            continue
        if channel is not None:
            loaded.append(channel)
    return loaded
