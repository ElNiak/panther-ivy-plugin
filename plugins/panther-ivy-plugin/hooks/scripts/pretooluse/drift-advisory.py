#!/usr/bin/env python3
"""PreToolUse hook: state the drift situation immediately before a verdict is formed.

The third of the three surfaces ticket 11 R2 named, and the one R7 scoped: it fires only on the
**verdict-bearing** tools, `ivy_verify` and `ivy_compile`. Those are exactly the two that write
fingerprints (R5), so the advisory can never warn about a staleness the fingerprint ledger has no
way to describe. A read-only call like `ivy_rfc` forms no verdict and gets nothing.

`STALENESS_RULE` is one of the four iron laws and was delivered as prose only -- nothing computed
it. This computes it, at the moment it is about to matter.

**Warns, never denies** (R3). A run against a stale index or after a stale result is often exactly
the right thing to do -- it is how the staleness gets fixed -- so the advisory informs the run
rather than gating it. Exits 0 on every path.

**Deduped per session, per subject, re-announcing on a worsening** (D4). Saying the same thing
before every call in a session trains the reader to skip it; going quiet when `fresh` becomes
`stale_major` would lose the warning at the moment it carries most. The subject -> last-verdict
map is the ``DRIFT_ANNOUNCED`` side-state document, keyed by subject so one protocol's advisory can
never silence another's -- which is why `Freshness` carries a ``subject`` at all. The decision of
what is worth announcing runs *inside* that slot's update, under its lock: two PreToolUse fires in
one turn would otherwise both read "never announced" and both announce the same thing.

**The protocol graded is the one the call is about** (hook-review ticket 30, site 7): the
protocol of ``tool_input.relative_path``, read the way the engine places the call's fingerprint.
Until then it was always the active workspace group, so a compile of a quic file while the
workspace said bgp reported bgp's freshness -- the opposite of the rule
``posttooluse/drift/ivy-edit.py`` documents as load-bearing. The active group is the fallback only
for a call that names no file; a named file outside every protocol is graded against nothing.

**Grading happens before the lock, deciding under it** (sites 8-9). The two freshness walks stat
every closure file and used to run inside the slot's update, holding the lock under a 5 s
registration; they now run first, and the slot is not touched at all when neither verdict is
stale -- nothing can be worth announcing then, whatever the map says. A failed slot write still
announces, every time: the same repeat-rather-than-swallow policy as an unknown session, and the
store's ``[ivy-side-state]`` warning on the envelope says why it repeats.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.freshness import (  # noqa: E402
    ABSENT,
    FRESH,
    STALE_MAJOR,
    STALE_MINOR,
    Freshness,
    index_freshness,
    result_freshness,
)
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    launcher_workspace_root,
    read_stdin,
    run_hook_main,
    session_selection,
)
from lib.side_state import DRIFT_ANNOUNCED, side_state  # noqa: E402
from lib.workflow_state import protocol_from_path  # noqa: E402

_PROTOCOL_TESTING = "protocol-testing"

#: Worsening order. ``absent`` sits at the bottom rather than the top: it means "no verdict to be
#: stale", which is not a deterioration and must not fire a re-announcement on its own.
_SEVERITY = {ABSENT: 0, FRESH: 1, STALE_MINOR: 2, STALE_MAJOR: 3}


def worth_announcing(subject: str, verdict: str, announced: dict[str, str]) -> bool:
    """Whether this verdict should be said out loud now.

    Args:
        subject: What the verdict is about -- a protocol name or a verified file.
        verdict: One of the four vocabulary words (R8).
        announced: Subject -> last verdict announced this session.

    Returns:
        True when nothing has been said about this subject yet, or when the verdict has grown
        more severe since it was. A verdict that improved, or repeated, stays quiet: the reader
        already has it, and the improvement is visible in the run they are about to make.
    """
    if verdict in (FRESH, ABSENT):
        return False
    previous = announced.get(subject)
    if previous is None:
        return True
    return _SEVERITY.get(verdict, 0) > _SEVERITY.get(previous, 0)


def _named_protocol(relative_path: str, root: Path) -> str | None:
    """The protocol a call's ``relative_path`` belongs to, or None.

    Follows the engine's ``infer_protocol_from_path`` (ivy-lsp
    ``mcp/tools/_helpers.py``), because that is what places the call's
    fingerprint and so decides which ledger this advisory must read. Two
    steps, as there: the segment after ``protocol-testing/``
    (:func:`protocol_from_path`, the hooks' shared reading), else a leading
    segment that is itself a protocol (``bgp/bgp_stack/x.ivy``). The engine
    tests that segment against its list of known protocols; this tests for
    the directory, which is what the list names.
    """
    path = relative_path.replace("\\", "/")
    named = protocol_from_path(path)
    if named:
        return named
    parts = Path(path).parts
    head = parts[0] if parts else ""
    # An absolute path's first part is "/", and root / "/" is the filesystem root.
    if head and head != "/" and (root / _PROTOCOL_TESTING / head).is_dir():
        return head
    return None


def _protocol_dir(tool_input: dict, hook_input: dict) -> tuple[Path | None, str]:
    """The protocol directory this call is about, and why it was chosen.

    A call that names no ``relative_path`` is about the group this session has
    selected (``session_selection``), never another session's.

    Returns:
        ``(protocol_dir, reason)``; ``protocol_dir`` is None when nothing
        resolves, and ``reason`` then says what was missing.
    """
    root = launcher_workspace_root()
    if root is None:
        return None, "no workspace root to grade against"
    relative = tool_input.get("relative_path") if isinstance(tool_input, dict) else None
    if isinstance(relative, str) and relative.strip():
        protocol = _named_protocol(relative.strip(), root)
        if not protocol:
            return None, f"{relative} is in no {_PROTOCOL_TESTING}/<protocol>/ tree"
    else:
        protocol = session_selection(hook_input).group
        if not protocol:
            return None, "no active protocol directory to grade"
    candidate = root / _PROTOCOL_TESTING / protocol
    if not candidate.is_dir():
        return None, f"no {_PROTOCOL_TESTING}/{protocol}/ directory to grade"
    return candidate, ""


def _lines(
    protocol: str, index: Freshness, result: Freshness, announced: dict[str, str]
) -> tuple[list[str], list[tuple[str, str]]]:
    """Compose the advisory lines, and the (subject, verdict) pairs they announce.

    Pure: the two grades are computed by the caller, outside the slot's lock.

    Both halves of this ticket's title are reported -- verify staleness and index staleness --
    because they fail independently: a fresh index says nothing about whether the last verdict
    still holds, and a still-valid verdict says nothing about whether the index describes the
    tree you are about to verify.
    """
    lines: list[str] = []
    announcing: list[tuple[str, str]] = []

    index_subject = f"index:{protocol}"
    if worth_announcing(index_subject, index.verdict, announced):
        detail = f" ({index.detail})" if index.detail else ""
        # Only other excluded folders make an index stale of which no file changed.
        consequence = (
            "describe a tree that has moved"
            if index.changed
            else "count other folders than the workspace does now"
        )
        lines.append(
            f"Index for {protocol} is {index.verdict} -- {index.changed} of "
            f"{index.total} indexed files have changed{detail}. Results computed against it "
            f"{consequence}."
        )
        announcing.append((index_subject, index.verdict))

    # Deduped per file, named by scope: drift is about the bytes of the file's
    # closure, which do not depend on what was checked inside it, but a
    # per-action result must read as one (Engine Landing 67 R6).
    result_subject = f"result:{protocol}:{result.subject or '?'}"
    if worth_announcing(result_subject, result.verdict, announced):
        detail = f" ({result.detail})" if result.detail else ""
        lines.append(
            f"The last recorded result on {result.scoped_subject} is {result.verdict} -- "
            f"{result.changed} of {result.total} files in its closure have changed since"
            f"{detail}. It is not evidence about the files on disk; this run supersedes it."
        )
        announcing.append((result_subject, result.verdict))

    return lines, announcing


def main() -> None:
    """Announce any drift that has not already been announced at this severity."""
    data = read_stdin()
    protocol_dir, reason = _protocol_dir(data.get("tool_input") or {}, data)
    if protocol_dir is None:
        emit_noop("PreToolUse", reason)
        return
    protocol = protocol_dir.name

    # Graded BEFORE the lock: both walks stat every closure file.
    index, result = index_freshness(protocol_dir), result_freshness(protocol_dir)
    if not any(worth_announcing(protocol, g.verdict, {}) for g in (index, result)):
        # Neither verdict is stale, so no announced-map can make one worth
        # saying: the slot is not read, locked or written.
        emit_noop("PreToolUse", f"{protocol}: no new drift to report")
        return

    store = side_state(data)
    decided: dict[str, object] = {}

    def decide(announced):
        # Runs under the slot's lock: two PreToolUse fires in one turn cannot
        # both read "never announced" and both announce. A stale verdict never
        # announced is always worth announcing, so an empty ``announcing`` here
        # implies the map exists -- ``current`` is never a new empty document.
        current = dict(announced or {})
        lines, announcing = _lines(protocol, index, result, current)
        decided["lines"], decided["announcing"] = lines, announcing
        current.update(dict(announcing))
        return current

    change = store.update(DRIFT_ANNOUNCED, decide)
    if not change.applied and "lines" not in decided:
        # Unknown session: no dedupe available, so grade against nothing and
        # say it -- a repeated advisory costs a line, a swallowed one costs a
        # stale verdict cited as evidence.
        decided["lines"], decided["announcing"] = _lines(protocol, index, result, {})

    lines = decided.get("lines") or []
    announcing = decided.get("announcing") or []
    if not lines:
        emit_noop("PreToolUse", f"{protocol}: no new drift to report")
        return

    emit_hook_output(
        "PreToolUse",
        additional_context="[IVY-DRIFT] " + " ".join(lines),
        system_message=(
            f"[ivy-drift] {protocol}: "
            + ", ".join(f"{subject.split(':')[0]} {verdict}" for subject, verdict in announcing)
        ),
    )


if __name__ == "__main__":
    run_hook_main("PreToolUse", main)
