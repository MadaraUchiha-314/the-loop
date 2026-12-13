"""Scrub PII and environment data out of free text before it leaves the machine.

Built for self-diagnosis (issue-242), whose reports are composed from event-log
material and agent output and posted to a **public** repository. The primary
control there is a field *allow-list* (only named fields ever reach a report —
the ``webhook/excerpt.py`` argument); this module is the defense-in-depth
beneath it, cleaning the free text that legitimately survives: ``error``
strings and the diagnosis agent's prose.

Two rules shape the implementation:

* **Masks are visible.** Every replacement is a named placeholder
  (``<redacted:path>``, ``<redacted:token>``, …) so a reader can see *that*
  something was removed and *what kind* of thing it was — silent removal would
  make a redacted report indistinguishable from a complete one.
* **Only value-scan sensitive-NAMED environment variables.** Masking every
  environment value would eat the text (``LANG=C`` would censor the letter C);
  a variable is value-scanned only when its *name* says it holds a credential
  and its value is long enough to be one.

``defang_control_keywords`` is the second half of the issue-242 contract: a
composed issue body must never carry a control keyword (one that opens the
body or a line is a command to :func:`the_loop.control.parse_command`), but
the agent's prose may legitimately *mention* one. Defanging visibly breaks the
token instead of deleting the sentence.
"""

from __future__ import annotations

import getpass
import os
import re
import socket
from typing import List, Iterable, Mapping, Optional, Tuple

__all__ = [
    "defang_control_keywords",
    "private_key_lines",
    "scrub",
    "scrub_credentials",
]

#: Environment-variable NAMES that mark a value as a credential.
_SENSITIVE_ENV_RE = re.compile(
    r"TOKEN|SECRET|KEY|PASSWORD|PASSWD|CREDENTIAL|AUTH", re.IGNORECASE
)

#: A credential shorter than this is not maskable without eating ordinary text.
_ENV_VALUE_MIN_CHARS = 6

# An absolute POSIX path (or ~ path), only where a path can start: the start of
# the text or after whitespace/quote/=/(/:/, — so the slashes inside a URL
# (`https://host/path`) never match, each being preceded by `:`+`/` or a word
# character.
_POSIX_PATH_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s\"'`=(:,]))(?:~[\w@./+~-]*|/[\w@.+~-]+(?:/[\w@.+~-]+)*)"
)
_WINDOWS_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s\"']+")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

# Token-shaped: >= 20 chars of credential alphabet containing at least one
# digit — long hyphenated English words carry no digits and survive.
_TOKEN_RE = re.compile(r"(?<![\w/])(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{20,}(?![\w-])")

# The same token boundaries `control.parse_command` uses.
_KEYWORD_BOUNDARY_BEFORE = r"(?<![\w:-])"
_KEYWORD_BOUNDARY_AFTER = r"(?![\w:-])"


def scrub(
    text: str,
    *,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[str] = None,
    user: Optional[str] = None,
    host: Optional[str] = None,
) -> str:
    """``text`` with PII and environment data masked. Pure given its keywords.

    The keyword parameters exist for tests; the defaults read this machine's
    identity at call time.
    """
    env = os.environ if env is None else env
    home = os.path.expanduser("~") if home is None else home
    user = _local_user() if user is None else user
    host = socket.gethostname() if host is None else host

    values = [
        value
        for name, value in env.items()
        if _SENSITIVE_ENV_RE.search(name) and len(value) >= _ENV_VALUE_MIN_CHARS
    ]
    for value in sorted(values, key=len, reverse=True):
        text = text.replace(value, "<redacted:env>")

    if home and len(home) >= 4:
        text = text.replace(home, "<redacted:home>")
    text = _WINDOWS_PATH_RE.sub("<redacted:path>", text)
    text = _POSIX_PATH_RE.sub("<redacted:path>", text)
    if user and len(user) >= 3:
        text = re.sub(
            r"(?<![\w-])" + re.escape(user) + r"(?![\w-])", "<redacted:user>", text
        )
    if host and len(host) >= 4 and host != "localhost":
        text = text.replace(host, "<redacted:host>")
    text = _EMAIL_RE.sub("<redacted:email>", text)
    text = _TOKEN_RE.sub("<redacted:token>", text)
    return text


# Credential shapes that are safe to look for inside *source code*. ``scrub``
# above also masks paths, e-mail addresses and any long token-shaped word, which
# is right for a diagnostic report and would eat ordinary code (a long test
# name, an import path). The code walkthrough embeds source text in
# a page, so it uses this narrower rule set: only text that is a credential by
# its form.
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
    re.DOTALL,
)
_KNOWN_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    r"gh[pousr]_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{40,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|sk-[A-Za-z0-9_-]{20,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r")(?![A-Za-z0-9_])"
)
# name = "value": the value of a credential-NAMED assignment, when it is long
# enough and mixes letters with digits (so `token = "placeholder"` survives).
_NAMED_SECRET_RE = re.compile(
    r"(?i)((?:pass(?:word|wd)?|secret|token|api[_-]?key|access[_-]?key|private[_-]?key)"
    r"[\w-]*[\"']?\s*[:=]\s*[\"'])"
    r"(?=[^\"'\s]*[0-9])(?=[^\"'\s]*[A-Za-z])([^\"'\s]{16,})([\"'])"
)


def scrub_credentials(text: str, *, env: Optional[Mapping[str, str]] = None) -> str:
    """``text`` with credential-shaped values masked, and nothing else.

    Masks are visible, as everywhere in this module. Safe to apply to source
    code: identifiers, paths and e-mail addresses are left alone.
    """
    env = os.environ if env is None else env
    values = [
        value
        for name, value in env.items()
        if _SENSITIVE_ENV_RE.search(name) and len(value) >= 12
    ]
    for value in sorted(values, key=len, reverse=True):
        text = text.replace(value, "<redacted:env>")
    text = _PRIVATE_KEY_RE.sub("<redacted:private-key>", text)
    text = _KNOWN_TOKEN_RE.sub("<redacted:token>", text)
    return _NAMED_SECRET_RE.sub(r"\1<redacted:token>\3", text)


def private_key_lines(text: str) -> List[Tuple[int, int]]:
    """The first and last line (counted from 1) of each private key in ``text``.

    A reader that shows only part of a file cannot find a key by its form: the
    part may hold the middle of the key and not its first line. With the whole
    file, the lines to mask are known.
    """
    found = []
    for match in _PRIVATE_KEY_RE.finditer(text):
        first = text.count("\n", 0, match.start()) + 1
        found.append((first, first + text.count("\n", match.start(), match.end())))
    return found


def _local_user() -> str:
    try:
        return getpass.getuser()
    except OSError:  # no passwd entry (containers) — nothing to mask
        return ""


def defang_control_keywords(text: str, keywords: Iterable[str]) -> str:
    """``text`` with any whole-token control keyword visibly broken.

    After this, :func:`the_loop.control.parse_command` finds no command in the
    text, while a reader still sees which keyword was meant. Case-insensitive,
    longest keyword first (so a keyword embedding another is defanged whole).
    """
    for keyword in sorted({k for k in keywords if k}, key=len, reverse=True):
        if " " in keyword:
            replacement = keyword.replace(" ", " ‹defanged› ")
        else:
            replacement = keyword[:1] + "‹defanged›" + keyword[1:]
        pattern = (
            _KEYWORD_BOUNDARY_BEFORE + re.escape(keyword) + _KEYWORD_BOUNDARY_AFTER
        )
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    return text


def strip_html_comments(text: str) -> str:
    """Every ``<!-- … -->`` removed — the-loop's markers and envelopes, and any
    other. A forward scan: an unterminated opener is kept as text.

    Applied to another author's words before the-loop quotes them (issue-389
    A5): a pasted marker would make :func:`the_loop.authz.mark_self_authored`
    treat the composed body as already stamped, and a pasted envelope would be
    parsed as the record's own.
    """
    out: List[str] = []
    pos = 0
    while True:
        start = text.find("<!--", pos)
        if start < 0:
            out.append(text[pos:])
            break
        end = text.find("-->", start + 4)
        if end < 0:
            out.append(text[pos:])
            break
        out.append(text[pos:start])
        pos = end + 3
    return "".join(out)


#: `<!channel>`, `<!here>`, `<!everyone>`, `<!subteam^…>` — the one thing in a
#: message's text that ACTS on Slack. The lookahead spares an HTML comment's
#: opener, so the two rules compose in either order.
_BROADCAST_RE = re.compile(r"<!(?!--)")


def neutralise_broadcasts(text: str) -> str:
    """``text`` with every Slack broadcast sequence rewritten (``<!`` →
    ``&lt;!``) so it no longer pages anyone, wherever the text lands next."""
    return _BROADCAST_RE.sub("&lt;!", text)
