#!/usr/bin/env python3
"""PreToolUse hook: BLOCK MCP tools while ivy-lsp is still indexing.

**This hook owns exactly one question: is the index READY to serve?** It is the third link of the
*ivy-tools preflight chain* — see the contract below, ruled by ticket 15 of the hook-tool-contract
map (2026-09-12).

## The ivy-tools preflight chain

Three of the four hooks on the PreToolUse matcher ``mcp__plugin_panther-ivy-plugin_ivy-tools__.*``
form the chain; the fourth, ``mcp/plan-approved-watermark.py``, only records an ownership watermark
and never gates a call, so it is not part of it. (This said "Three hooks share the matcher" until
2026-09-22, hook-review ticket 21.) The three are
not redundant: each answers a different question, and they form an **escalating-severity ladder**.
A fourth concern, the *startup wait*, lives on SessionStart and is deliberately NOT part of this
chain -- it is a different event with different failure semantics (it never denies).

| hook | question | on failure |
|---|---|---|
| ``mcp/unknown-params.py`` | is the call **well-formed**? | warns, NEVER denies (ticket 07) |
| ``mcp/health.py`` | is this session's server **alive**? (its PID files; this workspace's sidecar port as fallback) | denies hard after 3 |
| ``mcp/indexing-ready.py`` (this file) | is the index **READY**? | denies, then degrades after 6 |
| ``mcp/indexing-wait.py`` (SessionStart) | *startup wait* -- block once at entry | never denies |

Why the split is load-bearing rather than duplication: **a live-but-not-ready server is a real
state**, and one verdict cannot express it. Measured 2026-09-12 across six real server starts, the
MCP server logs "tools registered" **10.1 s before** the semantic model is warm on a cold start
(19-82 ms warm). Collapsing liveness into readiness would allow calls in that window; collapsing
the two deny paths would force a single failure philosophy, losing either this hook's
anti-deadlock degrade or health.py's hard circuit breaker.

Uses ``permissionDecision: "deny"`` to actually prevent the tool call when indexing is incomplete.
After 6 consecutive denials (~60 s), degrades to a non-blocking advisory so the user isn't trapped
in a stuck-indexing loop. **That counter is per-session** (ticket 15 R4): it is the
``INDEXING_DENY`` side-state slot, so the session key and the directory are the store's business
and not this hook's -- see ``_increment_deny``.

## Readiness protocol -- THREE signals, any ONE allows the call

  Signal 1: LSP log "Indexed N files"   -- Phase 1 indexing complete
  Signal 2: a usable offline .ivy-index/ -- graded by freshness, not mere existence (ticket 11 R4)
  Signal 3: MCP log model-ready sentinel -- the semantic model is warm

**``[MCP-READY]`` was Signal 4 and is deliberately GONE** (ticket 15 R2/R18). It is written by
``ivy_lsp.mcp.startup`` and means only "server initialized, tools registered" -- liveness, not
readiness, and measurably ~10 s early on a cold start. Because the signals were flat-OR'd it fired
first and made Signals 1-3 decorative. It gained **no new consumer here**: ``health.py``'s PID +
TCP checks are stronger, more direct liveness evidence than a historical log line. ``indexing-wait.py``
still reads it, as a liveness *precondition* for its wait rather than as a finish line.

**Signals 1 and 3 are this session's own** (Statusline Repair ticket 20, from ticket 10's ruling
Q6): its LSP and MCP logs in its observability directory, named by the payload's session id. Until
20 they read the machine-wide ``/tmp/ivy-*-latest.log`` symlinks, which named whichever server
started last -- so a peer's warm model allowed this session's call, and a peer's cold start denied
it. Signal 2 is the on-disk index, which belongs to no session.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_dedup,
    emit_hook_output,
    emit_noop,
    launcher_workspace_root,
    push_warning,
    read_stdin,
    run_hook_main,
    session_selection,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib import freshness, server_evidence  # noqa: E402
from lib.side_state import DELETE, INDEXING_DENY, side_state  # noqa: E402
from lib.statusline_cache import (  # noqa: E402
    WriteOutcome,
    update_session_sections_from_hook as _session_update_sections,
)

# Both logs, where they are and every read of what they say, are owned by ``lib/server_evidence.py``
# since hook-to-tool-contract ticket 21, owner-gated there once and this session's own since
# Statusline Repair ticket 20.

_DENY_THRESHOLD = 6

_STARTING_GRACE_S = 30
_INDEXING_GRACE_S = 120

# Above this age, the LSP log is treated as a leftover from a server that
# was SIGTERM'd or crashed without being replaced. The "Indexed N files" line
# in such a log refers to that server's index and must NOT trigger a
# `[ivy-ready]` emission. 6 h is the upper bound on a normal active Claude
# Code session; a resumed session's LSP writes a fresh log of its own.
_LSP_LOG_STALE_THRESHOLD_S = 6 * 3600


def _increment_deny(hook_input: dict | None = None) -> int:
    """Count one more denial for THIS session; the count is side-state.

    Per-session is the whole point (ticket 15 R4). The counter was once a single
    shared file in a machine-wide directory, so two concurrent sessions counted
    into one file toward ``_DENY_THRESHOLD``: session A's six denials disarmed
    the anti-deadlock hatch for session B, which had denied nothing. The slot
    keys itself by session, so no caller has to remember that again.

    Fail-open: a session whose counter cannot be kept (unknown id, unusable
    root) is reported as already past the threshold, so it is allowed through
    rather than denied forever -- the anti-deadlock hatch must not itself be a
    deadlock.
    """
    change = side_state(hook_input).increment(INDEXING_DENY)
    if not change.applied:
        # The caller's line then reads "allowing after 7 denials": the number
        # is the fail-open branch by construction, and the side-state warning
        # drained into the same envelope names the real cause.
        return _DENY_THRESHOLD + 1
    return change.current


def _reset_deny(hook_input: dict | None = None) -> None:
    side_state(hook_input).update(INDEXING_DENY, lambda _count: DELETE)


def _record(
    session_id: str,
    lsp_section: dict[str, object],
    mcp: server_evidence.McpLogEvidence,
) -> WriteOutcome:
    """Record this call's ``lsp`` and, when the MCP log was read, ``model``, in one write.

    ``model`` is this session's MCP server's semantic model (Statusline Repair ticket 52, 51's R1),
    recorded at every ivy-tools call (52's plan-time ruling P5) whatever the gate decides, beside
    ``lsp`` and as a reading, never a reason to allow. An unread MCP log records no ``model``, so
    ``model:?`` keeps meaning "no evidence".

    Args:
        session_id: The payload's session id.
        lsp_section: The ``lsp`` section this path records.
        mcp: This session's MCP log evidence, read once by ``main``.

    Returns:
        The write's outcome; every caller reads its ``rebuild_clause`` (39's must-use check).
    """
    sections: dict[str, dict[str, object]] = {"lsp": lsp_section}
    model = server_evidence.model_section(mcp)
    if model["status"] != "unknown":
        sections["model"] = model
    return _session_update_sections(session_id, sections)


def _emit_ready(
    reason: str,
    session_id: str,
    lsp: server_evidence.LspLogEvidence,
    mcp: server_evidence.McpLogEvidence,
    hook_input: dict | None = None,
) -> None:
    # ``lsp`` is this session's own LSP (Statusline Repair ticket 10, Q5 and Q9, landed by
    # 19), so it is a Session section, filed in the session's file whatever ``ivy_workspace``
    # selects -- here and in the two branches below. Hook-review ticket 39 (R2) had filed it in
    # the workspace-wide ``default`` partition on the premise of one LSP per workspace; before
    # that the hook passed the session's group, which filed it under whichever protocol was
    # selected.
    #
    # What it records is what this session's LSP log says, not why the call is allowed
    # (Statusline Repair ticket 21, plan-time ruling R1): an offline index or a warm MCP model
    # lets the call through while the LSP may still be scanning, and this recorded ``ready`` for
    # both until 21 -- so ``lsp:idx k/N`` could not appear in the steady state.
    _reset_deny(hook_input)
    outcome = _record(session_id, server_evidence.lsp_section(lsp), mcp)
    emit_dedup(
        "PreToolUse",
        "ivy-ready",
        system_message=f"[ivy-ready] {reason}{outcome.rebuild_clause}",
        hook_input=hook_input,
    )


def _indexing_section(lsp: server_evidence.LspLogEvidence) -> dict[str, object]:
    """What the deny and the six-denial escape record: ``indexing``, with the scan's counts.

    Both branches judged the LSP still indexing (ticket 10 Q3, landed by 19), so they keep that
    status whatever else the log reads; ticket 21 adds the ``k/N`` when the log has one.
    """
    section = server_evidence.lsp_section(lsp)
    return section if section["status"] == "indexing" else {"status": "indexing"}


def _signal_lsp_indexed(lsp: server_evidence.LspLogEvidence) -> bool:
    """Signal 1: this session's LSP log says ``Indexed <N> files`` AND the log is fresh.

    Args:
        lsp: This session's LSP log evidence. ``main`` reads it once: each read is owner-gated
            through a ``ps`` with a 2 s guard, and a second read on the not-ready path would put
            three such calls inside a 5 s registration.

    Two gates guard against a previous server's log:

    1. **Mtime gate** — reject when the log hasn't been touched within
       ``_LSP_LOG_STALE_THRESHOLD_S`` (catches really-old leftovers).
    2. **Log owner gate** — ``server_evidence.lsp_log`` (``log_owner_state``)
       rejects a ``…-<pid>.log`` whose process is definitely gone. This
       catches the case where something keeps appending to the dead LSP's log
       file (so the mtime still looks fresh) but the substring match would
       otherwise emit ``[ivy-ready]`` on the dead server's "Indexed" line. An
       owner ``ps`` cannot see is *undetermined*, and its log is trusted
       (hook-tool-contract ticket 23, ruling 2).

    The PID gate used to be inlined here and was the *only* signal that had
    one -- Signals 3 and 4 read the MCP log with no such check, so a stale
    MCP log reported a dead server as ready. It now lives, with every other
    log read, in ``server_evidence`` (ticket 21); the 6 h mtime rule is this
    hook's policy and stays here.
    """
    if not lsp.exists or lsp.age_s > _LSP_LOG_STALE_THRESHOLD_S:
        return False
    return bool(lsp.indexed_line)


#: Verdicts under which an offline index still counts as usable (ticket 11 R4, D1).
#: ``stale_minor`` is included deliberately: it is the engine's own 10% threshold
#: (``freshness.STALE_MINOR_RATIO``), and denying on a single edited file in a
#: 300-file protocol is exactly what that tolerance exists to prevent.
_USABLE_INDEX_VERDICTS = (freshness.FRESH, freshness.STALE_MINOR)


def _index_is_usable(protocol_dir: Path) -> bool:
    """Whether one protocol's offline index is fresh enough to allow a tool call."""
    return freshness.index_freshness(protocol_dir).verdict in _USABLE_INDEX_VERDICTS


def _signal_offline_index(hook_input: dict | None) -> bool:
    """Signal 2: a usable ``.ivy-index/`` exists for the protocol in play.

    **This used to be bare existence** -- ``any(manifest.json is_file())`` -- which read a
    manifest as "ready" regardless of its age or its content. An empty manifest, one left by a
    build that never finished, or one describing a tree edited out from under it all certified
    readiness equally. Ticket 11 R4 fixed that; :func:`freshness.index_freshness` returns
    ``absent`` for an unparseable or empty manifest and grades the rest by how much of the tree
    has moved, counting `.ivy` files on disk the manifest never saw (the engine's own
    ``check_status`` cannot see those -- it iterates the manifest).

    **Which protocol is graded.** The group this session has selected (``session_selection``
    on ``hook_input``) when it has one, because
    that is the tree the imminent tool call is about. With no group set, the question really is
    "is there any usable index here", so every protocol is graded and any usable one fires the
    signal -- the old any-of-them shape, with R4's gate applied to each.

    **This makes the hook deny slightly more often, and that is intended.** Signal 2 sits on a
    deny path, so a protocol whose index has drifted past the 10% threshold no longer satisfies
    it and falls through to the other signals and then to the deny/degrade logic. The previous
    behaviour was not "more permissive", it was wrong: it allowed calls against an index that
    described a tree that no longer existed.

    **The boolean stays, and a warning carries what it cannot.** Every caller wants a
    ``bool``, so the return value cannot distinguish "there is no workspace root, so the
    offline index was never consulted" from "there is one and its index is not usable" --
    two different reasons for the same deny. The first pushes a warning, which
    ``emit_hook_output`` drains into the envelope's ``systemMessage``, so the user reading
    the deny can tell which happened.
    """
    workspace_root = launcher_workspace_root()
    if workspace_root is None:
        push_warning(
            "[ivy-indexing] no workspace root; the offline index was not consulted"
        )
        return False
    base = workspace_root / "protocol-testing"
    if not base.is_dir():
        return False

    group = session_selection(hook_input).group
    if group:
        candidate = base / group
        if candidate.is_dir():
            return _index_is_usable(candidate)
    return any(_index_is_usable(p.parent) for p in base.glob("*/.ivy-index"))


def _signal_model_warm(mcp: server_evidence.McpLogEvidence) -> bool:
    """Signal 3: this session's MCP log says the semantic model is warm, from a live server.

    The reading is ``server_evidence.mcp_log(session_id)`` -- owner-gated like every log read, because a line
    written by a server that has since exited describes a previous run, and emitting ``[ivy-ready]``
    on it lets a tool call through against nothing. ``[INDEX-MODEL-READY]`` is the ONE token that
    asserts a model exists (ticket 19) and is owned by that module since ticket 21; until then this
    hook and ``indexing-wait.py`` each kept a copy, held together by a test asserting they agreed.

    **``[MCP-PREWARM-DONE]`` was a second warm signal and must not become one again.** It is a
    THREAD-level token: "every REQUESTED pre-warm stage produced a value". With model pre-warm
    switched off it is logged with no model at all; and whenever a model WAS requested and warmed,
    the model token was logged before it. So DONE is redundant when right and wrong when not.
    Measured before ticket 19: the engine logged DONE straight after a failed model build, this hook
    tested DONE first, and readiness was granted on a failed pre-warm.

    **Matched by token, not by prose** (ticket 15 R3). The previous implementation matched the bare
    substring ``pre-warmed``, which fires on ``[INDEX-MODEL-READY] SemanticModel pre-warmed`` only
    because that line's *message body* happens to end that way -- while ``indexing-wait.py`` matched
    the token. The same log was therefore read at two different precisions, and a reworded log
    message would have silently stopped this deny path firing while leaving the other working.

    **``Pre-populated from offline index`` was a third marker here and is GONE** (ticket 15 R7). It
    is emitted by ``ivy_lsp/lsp/offline_index_loader.py:157`` -- an LSP-side module, so it goes to
    the *LSP* log -- while this signal greps the *MCP* log; it appeared in none of six MCP logs nor
    four LSP logs sampled. Signals 1 and 2 already cover "an offline index was loaded". A marker
    that cannot appear in the log being searched reads like a working safety net, which is worse
    than having none.

    **One token, no prose** (ticket 19): ``[MCP-PREWARM-DONE]`` is not consulted, because it never
    was evidence that a model exists.

    Args:
        mcp: This session's MCP log evidence.
    """
    return mcp.model == "ready"


def main() -> None:
    hook_input = read_stdin()

    # Whose readiness: this session's own servers, named by the payload alone (Statusline Repair
    # ticket 20). The runtime always sends a session id, so this is the malformed-input case. The
    # call is allowed -- a readiness this hook cannot attribute is no reason to deny -- and the line
    # says so on the hook's own marker rather than as a filterable no-op.
    session_id = payload_session_id(hook_input)
    if session_id is None:
        emit_hook_output(
            "PreToolUse",
            system_message=(
                "[ivy-ready] readiness not judged: the hook input names no session — allowing"
            ),
        )
        return

    # Each log is read once, both before Signal 1: Signal 1 and the not-ready classification below
    # share the LSP log's evidence; Signal 3, that classification and every path's ``model`` record
    # share the MCP log's. The MCP read sat after Signal 2 until Statusline Repair 52's plan-time
    # ruling P5, so the two allows that never needed it recorded no ``model``; it costs one owner
    # ``ps`` and one pass over the log per call, and decides nothing earlier than it did.
    lsp = server_evidence.lsp_log(session_id)
    mcp = server_evidence.mcp_log(session_id)
    if _signal_lsp_indexed(lsp):
        _emit_ready(
            "LSP Phase 1 indexing finished", session_id, lsp, mcp, hook_input=hook_input
        )
        return

    if _signal_offline_index(hook_input):
        _emit_ready("offline index present", session_id, lsp, mcp, hook_input=hook_input)
        return

    if _signal_model_warm(mcp):
        _emit_ready(
            "MCP semantic model pre-warmed", session_id, lsp, mcp, hook_input=hook_input
        )
        return

    # There is deliberately NO `[MCP-READY]` signal here. It was Signal 4 and ticket 15 R2 removed
    # it: written by ivy_lsp.mcp.startup, it means "tools registered" -- liveness, not readiness --
    # and measured 10.1 s ahead of the model on a cold start. Being first in a flat OR, it allowed
    # the call before the model existed and made Signals 1-3 unreachable. Do not restore it.

    # --- Not ready: classify and surface ---
    # `mcp.starting` is owner-gated since ticket 21; this read was the one ungated log read left in
    # the three hooks. A dead server's stale log therefore no longer takes the `[ivy-indexing]` deny
    # branch below -- and it takes no startup grace either (see `mcp_age`): it reaches the "status
    # uncertain" advisory, which allows the call.
    if mcp.starting:
        lsp_age = lsp.age_s
        if lsp_age < _INDEXING_GRACE_S:
            deny_count = _increment_deny(hook_input)
            if deny_count > _DENY_THRESHOLD:
                # The call goes through because the hook stopped waiting, not because the LSP
                # finished: `indexing`, not `ready` (Statusline Repair ticket 10 Q3, landed by 19).
                outcome = _record(session_id, _indexing_section(lsp), mcp)
                emit_hook_output(
                    "PreToolUse",
                    system_message=(
                        f"[ivy-indexing] allowing after {deny_count} denials "
                        f"(~{int(lsp_age)}s){outcome.rebuild_clause}"
                    ),
                    additional_context=(
                        f"[ivy-indexing] LSP indexing appears stuck "
                        f"(~{int(lsp_age)}s elapsed, {deny_count} denied calls). "
                        "Allowing tool call — results may be incomplete. "
                        "Consider running /nct-health."
                    ),
                )
                return

            outcome = _record(session_id, _indexing_section(lsp), mcp)
            emit_hook_output(
                "PreToolUse",
                system_message=(
                    f"[ivy-indexing] not ready (attempt {deny_count}/{_DENY_THRESHOLD})"
                    f"{outcome.rebuild_clause}"
                ),
                deny_reason=(
                    f"[ivy-indexing] LSP is still indexing the workspace "
                    f"(~{int(lsp_age)}s elapsed, attempt {deny_count}/{_DENY_THRESHOLD}). "
                    "Wait 10 seconds and retry."
                ),
                additional_context=(
                    "The LSP workspace index is not yet complete. Retry this "
                    "tool call after a short wait."
                ),
            )
            return

        # MCP up but LSP log absent or stale — assume ready, allow with hint.
        # `[ivy-ready]`, not `[ivy-health]`: `output-style.md` gives the latter
        # to `mcp/health.py`, the liveness link of the preflight chain. This is
        # a readiness advisory from the hook that already owns `[ivy-ready]`,
        # and borrowing the other marker made a grep for an advisory's
        # provenance answer with the wrong script.
        # It records what the LSP log says, as every path above does (Statusline
        # Repair 61): until then neither advisory wrote `lsp`, so a session with
        # a stale offline index and a cold model kept `lsp:?` with its LSP indexed.
        outcome = _record(session_id, server_evidence.lsp_section(lsp), mcp)
        emit_hook_output(
            "PreToolUse",
            system_message=(
                f"[ivy-ready] MCP up, LSP log stale — allowing{outcome.rebuild_clause}"
            ),
        )
        return

    # A log whose owner is definitely gone is not a server starting up, however recently it was
    # touched. An owner `ps` cannot see is *undetermined* and keeps its log's age (ticket 23,
    # ruling 2): `readable` is true for it.
    # Measured on review of ticket 21: with the age ungated, a dead server's log that something is
    # still appending to (ticket 14's case) would hold this uncounted deny for as long as the
    # appends continue -- with no degrade, unlike the counted `[ivy-indexing]` deny above.
    mcp_age = mcp.age_s if mcp.readable else float("inf")
    if mcp_age < _STARTING_GRACE_S:
        emit_hook_output(
            "PreToolUse",
            system_message="[ivy-startup] MCP server starting",
            deny_reason=(
                f"[ivy-startup] MCP server is still starting up "
                f"(~{int(mcp_age)}s elapsed). Wait 10 seconds and retry."
            ),
            additional_context=(
                "The Ivy MCP server needs 5-15 seconds to initialize. "
                "Retry after a short wait."
            ),
        )
        return

    # No signal but past grace period — warn, allow.
    if not mcp.exists and not lsp.exists:
        emit_noop("PreToolUse", "no MCP/LSP logs of this session to evaluate readiness")
        return

    outcome = _record(session_id, server_evidence.lsp_section(lsp), mcp)
    emit_hook_output(
        "PreToolUse",
        system_message=f"[ivy-ready] MCP server status uncertain{outcome.rebuild_clause}",
        additional_context=(
            "[ivy-ready] MCP server may not be fully started. "
            "If this call fails, wait 10 seconds and retry."
        ),
    )


if __name__ == "__main__":
    run_hook_main("PreToolUse", main)
