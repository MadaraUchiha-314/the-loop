"""Build one pull request's walkthrough: extract, check, render.

``build`` is the single path the verb, the turn-end check and the tests share.
It writes the model, the page and nothing else; it never commits.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .. import strings
from . import notes as notes_mod
from . import render
from .extract import code_digest, extract_model, is_code_path
from .gitio import Git, GitError

__all__ = [
    "BuildResult",
    "Stale",
    "build",
    "dump",
    "key_for",
    "load_json",
    "load_sources",
    "page_path",
    "status",
    "walkthrough_dir",
]

PAGE_NAME = "walkthrough.html"


def dump(data: Any) -> str:
    """Deterministic JSON: sorted keys, no timestamp, one trailing newline."""
    return json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def load_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def walkthrough_dir(spec_dir: Path) -> Path:
    return spec_dir / "walkthrough"


def page_path(spec_dir: Path) -> Path:
    return walkthrough_dir(spec_dir) / PAGE_NAME


def key_for(number: Optional[int], label: str = "") -> str:
    """The file stem of one pull request's model and notes."""
    if number is not None:
        return f"pr-{int(number)}"
    safe = "".join(c if c.isalnum() or c in "-_." else "-" for c in label).strip("-.")
    return safe or "change"


@dataclass
class BuildResult:
    key: str
    model_path: Path
    notes_path: Path
    page_path: Path
    code_digest: str
    missing: List[str] = field(default_factory=list)
    stale: List[str] = field(default_factory=list)
    no_code: bool = False
    wrote: List[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.missing and not self.stale

    def as_dict(self) -> Dict[str, Any]:
        return {
            "pullRequest": self.key,
            "model": str(self.model_path),
            "notes": str(self.notes_path),
            "page": str(self.page_path),
            "codeDigest": self.code_digest,
            "missing": self.missing,
            "stale": self.stale,
            "noCode": self.no_code,
            "complete": self.complete,
            "wrote": self.wrote,
        }


def _label(model: Mapping[str, Any], key: str) -> str:
    pr = model.get("pullRequest") or {}
    if pr.get("number") is not None:
        repo = pr.get("repository")
        return f"PR #{pr['number']}" + (
            f" ({repo})" if pr.get("foreign") and repo else ""
        )
    return str(pr.get("label") or key)


def load_sources(
    directory: Path, states: Optional[Mapping[str, str]] = None
) -> List[Dict[str, Any]]:
    """Every model of a work item with its notes, in a fixed order."""
    sources = []
    for model_path in sorted(directory.rglob("*.model.json")):
        model = load_json(model_path)
        if model is None:
            continue
        key = model_path.name[: -len(".model.json")]
        rel = model_path.parent.relative_to(directory).as_posix()
        full_key = key if rel == "." else f"{rel}/{key}"
        notes = (
            load_json(model_path.with_name(key + ".notes.json"))
            or notes_mod.empty_notes()
        )
        sources.append(
            {
                "key": full_key,
                "label": _label(model, key),
                "state": (states or {}).get(full_key, ""),
                "model": model,
                "notes": notes,
            }
        )
    sources.sort(
        key=lambda s: (s["model"].get("pullRequest", {}).get("number") or 0, s["key"])
    )
    return sources


def _write(path: Path, text: str, wrote: List[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except OSError:
        pass
    path.write_text(text, encoding="utf-8", newline="\n")
    wrote.append(str(path))


def build(
    repo: str,
    base: str,
    head: str,
    out_dir: Path,
    *,
    key: str,
    work_item: str = "",
    pull_request: Optional[Dict[str, Any]] = None,
    exclude: Sequence[str] = (),
    states: Optional[Mapping[str, str]] = None,
) -> BuildResult:
    """Extract the model of ``base..head``, check its notes, render the page.

    ``out_dir`` is the work item's ``walkthrough`` folder, or any folder for a
    standalone build. A pull request in another repository passes a ``key``
    with its ``<owner>__<repo>/`` prefix. Raises ``GitError``,
    ``notes.Refused`` or ``render.TemplateRefused``; then nothing is written.
    """
    git = Git(repo)
    head_sha = git.resolve(head)
    base_sha = git.merge_base(git.resolve(base), head_sha)
    model = extract_model(
        git,
        base_sha,
        head_sha,
        exclude=exclude,
        pull_request=pull_request,
        template_version=render.TEMPLATE_VERSION,
    )
    model_path = out_dir / f"{key}.model.json"
    notes_path = out_dir / f"{key}.notes.json"
    notes = load_json(notes_path) or notes_mod.empty_notes()
    wanted = sorted(
        {
            str(e["path"])
            for e in notes.get("entries") or []
            if isinstance(e, dict) and isinstance(e.get("path"), str)
        }
    )
    listed = {o["path"] for o in model["otherFiles"]}
    blobs = git.blobs([f"{head_sha}:{p}" for p in wanted if p in listed])
    head_text = {
        spec.split(":", 1)[1]: (
            data.decode("utf-8", "replace") if data is not None else None
        )
        for spec, data in blobs.items()
    }
    model["agentEntries"] = notes_mod.resolve_entries(model, notes, head_text)
    checked = notes_mod.check(model, notes)

    sources = [s for s in load_sources(out_dir, states) if s["key"] != key]
    current = {
        "key": key,
        "label": _label(model, key.rsplit("/", 1)[-1]),
        "state": (states or {}).get(key, ""),
        "model": model,
        "notes": notes,
    }
    sources.append(current)
    sources.sort(
        key=lambda s: (s["model"].get("pullRequest", {}).get("number") or 0, s["key"])
    )
    page = render.render_page(work_item, sources)

    result = BuildResult(
        key=key,
        model_path=model_path,
        notes_path=notes_path,
        page_path=out_dir / PAGE_NAME,
        code_digest=model["codeDigest"],
        missing=checked["missing"],
        stale=checked["stale"],
        no_code=checked["noCode"],
    )
    _write(model_path, dump(model), result.wrote)
    _write(result.page_path, page, result.wrote)
    return result


@dataclass
class Stale:
    """Why one pull request's page is not current. Empty reasons = current."""

    key: str
    reasons: List[str] = field(default_factory=list)
    #: Reasons that only count ``missing`` and ``stale``. Kept apart so that a
    #: reader which lists the ids does not say the count twice.
    counts: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    stale: List[str] = field(default_factory=list)
    no_code: bool = False
    built: bool = True

    @property
    def current(self) -> bool:
        return not self.reasons and not self.counts

    @property
    def all_reasons(self) -> List[str]:
        return self.reasons + self.counts

    def as_dict(self) -> Dict[str, Any]:
        return {
            "pullRequest": self.key,
            "current": self.current,
            "built": self.built,
            "noCode": self.no_code,
            "reasons": self.all_reasons,
            "missing": self.missing,
            "stale": self.stale,
        }


def status(
    repo: str,
    base: str,
    head: Optional[str],
    out_dir: Path,
    *,
    key: str,
    work_item: str = "",
    exclude: Sequence[str] = (),
    states: Optional[Mapping[str, str]] = None,
) -> Stale:
    """Whether the committed page of one pull request is current. Writes nothing.

    ``head=None`` is for a pull request whose code this checkout does not hold
    (another repository, or a merged branch): its files are checked against
    each other and the code digest is left to that pull request's own loop.

    Cheap: one digest of the changed files, the model and notes files, and one
    in-memory render. The repository is not parsed again. Every unreadable
    input is a reason (fail closed).
    """
    report = Stale(key=key)
    digest: Optional[str] = None
    if head is not None:
        try:
            git = Git(repo)
            head_sha = git.resolve(head)
            base_sha = git.merge_base(git.resolve(base), head_sha)
            changed = git.changed(base_sha, head_sha)
            digest = code_digest(changed, exclude)
        except GitError as exc:
            report.reasons.append(
                strings.t("walkthrough.reason.head-unreadable", error=exc)
            )
            return report
        if not any(is_code_path(f.path, exclude) for f in changed):
            # Nothing to walk through: no tab, the gate passes. Unless a model
            # says there was code: then this checkout is not the pull request's,
            # and passing here would pass a page nobody compared with anything.
            described = load_json(out_dir / f"{key}.model.json") or {}
            if any(described.get(k) for k in ("modules", "tests", "otherFiles")):
                report.reasons.append(strings.t("walkthrough.reason.other-checkout"))
                return report
            report.no_code = True
            return report
    model = load_json(out_dir / f"{key}.model.json")
    if model is None:
        report.built = False
        report.reasons.append(strings.t("walkthrough.reason.not-built"))
        return report
    if not model.get("codeDigest"):
        report.reasons.append(strings.t("walkthrough.reason.no-digest"))
        return report
    if digest is not None and model["codeDigest"] != digest:
        report.reasons.append(strings.t("walkthrough.reason.code-changed"))
    if model.get("templateVersion") != render.TEMPLATE_VERSION:
        report.reasons.append(strings.t("walkthrough.reason.old-template"))
    notes = load_json(out_dir / f"{key}.notes.json") or notes_mod.empty_notes()
    try:
        checked = notes_mod.check(model, notes)
    except notes_mod.Refused as exc:
        report.reasons.append(strings.t("walkthrough.reason.notes-refused", error=exc))
        return report
    report.missing, report.stale, report.no_code = (
        checked["missing"],
        checked["stale"],
        checked["noCode"],
    )
    if checked["missing"]:
        report.counts.append(
            strings.t("walkthrough.reason.missing", count=len(checked["missing"]))
        )
    if checked["stale"]:
        report.counts.append(
            strings.t("walkthrough.reason.stale", count=len(checked["stale"]))
        )
    if not report.current:
        return report
    page_file = out_dir / PAGE_NAME
    try:
        expected = render.render_page(work_item, load_sources(out_dir, states))
    except (notes_mod.Refused, render.TemplateRefused) as exc:
        report.reasons.append(strings.t("walkthrough.reason.unrenderable", error=exc))
        return report
    try:
        committed = page_file.read_text(encoding="utf-8")
    except (OSError, ValueError):
        report.reasons.append(strings.t("walkthrough.reason.page-missing"))
        return report
    if committed != expected:
        report.reasons.append(strings.t("walkthrough.reason.page-differs"))
    return report
