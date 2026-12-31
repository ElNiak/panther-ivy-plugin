#!/usr/bin/env python3
"""Derive PROJECT.md for one protocol from .panther-ivy/ journal + state.

Reads:
  <protocol-dir>/.panther-ivy/workflow-journal.yaml
  <protocol-dir>/.panther-ivy/active-workflow
Writes:
  <protocol-dir>/PROJECT.md

Usage:
  scripts/start-python.sh scripts/render-project-md.py --protocol-dir protocol-testing/bgp
  scripts/start-python.sh scripts/render-project-md.py --protocol bgp  # resolves under cwd/protocol-testing/
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils import drain_warnings, push_warning  # noqa: E402
from lib.project_md_state import (  # noqa: E402
    IDLE_PHASE,
    VALID_IUT_VERDICT,
    VALID_MODES,
    VALID_VERIFY_STATUS,
    resolve_project_md_path,
    write_project_md,
)
from lib.workflow_state.active import get_active_workflow  # noqa: E402
from lib.workflow_state.schema import (  # noqa: E402
    JournalUnreadableError,
    load_entries,
    readable_rows,
)


def _load_journal(protocol_dir: Path) -> List[Dict[str, Any]]:
    """Read the journal backing this protocol's derived view.

    Args:
        protocol_dir: The protocol directory holding ``.panther-ivy/``.

    This renderer is read-only with respect to the journal, so it is not the
    data-loss path that made ``load_entries`` raise -- that is
    ``append_journal_event``, which quarantines the bytes. Here the designed
    behaviour is to render anyway from an empty event list and surface the
    warning, so a human sees that the view was built without history rather
    than silently getting a stale or missing PROJECT.md.

    Args:
        protocol_dir: The protocol directory holding ``.panther-ivy/``.

    Returns:
        The journal entries that can be read, or ``[]`` when no journal exists or it cannot
        be parsed. The unreadable case pushes a warning that the caller
        drains to stderr and the PostToolUse hook folds into its
        ``systemMessage``.
    """
    try:
        return readable_rows(
            load_entries(protocol_dir / ".panther-ivy" / "workflow-journal.yaml")
        )
    except JournalUnreadableError as exc:
        push_warning(f"[ivy-project-md] {exc}; rendering from an empty history")
        return []


def _latest_of_type(events: List[Dict[str, Any]], event_type: str) -> Optional[Dict[str, Any]]:
    # A row with an empty payload says nothing, and hides no row before it.
    candidates = [e for e in events if e.get("type") == event_type and e.get("payload")]
    return candidates[-1] if candidates else None


def _read_protocol_version(protocol_dir: Path) -> str:
    """Read the protocol's RFC version, or fall back to 'unknown'.

    Honours an optional ``.panther-ivy/version`` file in the protocol
    directory if present (single line, e.g. ``rfc4271``). Falls back to
    'unknown' when the file is absent — the bootstrap migration sets
    'unknown' explicitly, and a future contributor can populate the
    version file when the protocol's RFC stabilises. Avoids a scan of
    every ``*.ivy`` file (which would be N syscalls per regen and a
    loose regex match). A file that cannot be read counts as absent.
    """
    try:
        text = (protocol_dir / ".panther-ivy" / "version").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return "unknown"
    return text.strip() or "unknown"


def _collect_decisions(events: List[Dict[str, Any]], kind: str) -> List[Any]:
    """Collect payloads of progress events tagged with the given kind.

    Previously filtered on a flat ``decision_type`` field that no producer
    has ever written, so both PROJECT.md list fields were permanently empty.
    """
    return [
        e.get("payload", {})
        for e in events
        if e.get("type") == "progress" and e.get("payload", {}).get("kind") == kind
    ]


# Which FAIL reasons leave a counterexample to track. Reader policy, not a
# contract fact, so it lives here rather than in the vendored contract module:
# the other two FAIL reasons -- `diagnostic_error` (the model never loaded)
# and `gate_failed` -- refuted something other than a check, and opening a
# counterexample for them sends the orchestrator hunting at session entry for
# a trace that was never produced.
_COUNTEREXAMPLE_REASONS = frozenset({"check_failed", "counterexample"})

# The statuses `last_verify` skips (USER RULING P6, 2026-10-04). An ERROR row is
# a refused call -- ERROR `unknown_action` or `invalid_argument` from a mistyped
# `action=` or `isolate=` -- or a crash of Ivy, ERROR `ivy_crashed`, not a
# verdict, so it never replaces the last real one. Skipped rather than clamped:
# PROJECT.md's status set (`VALID_VERIFY_STATUS`) deliberately has no ERROR, and
# clamping the latest row to NOT_RUN made the SessionStart card say "no
# verification recorded" after every refused call. ERROR rows open and close no
# counterexample either, since `_collect_open_counterexamples` acts on FAIL and
# PASS alone.
_SKIPPED_VERIFY_STATUS = frozenset({"ERROR"})

# The statuses a row may give `last_verify`. NOT_RUN is PROJECT.md's own word for
# "no verification recorded", so a row that carries it is an unknown status.
_ROW_VERIFY_STATUS = VALID_VERIFY_STATUS - {"NOT_RUN"}


def _latest_verify_verdict(events: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The latest ``verify_result`` row, skipping `_SKIPPED_VERIFY_STATUS` rows and empty ones.

    Args:
        events: The journal entries, oldest first.

    Returns:
        The newest ``verify_result`` entry with a payload whose status is not skipped, or
        None when there is none -- no row at all, or ERROR rows and empty payloads only.
    """
    for e in reversed(events):
        if e.get("type") != "verify_result":
            continue
        payload = e.get("payload")
        if payload and payload.get("status") not in _SKIPPED_VERIFY_STATUS:
            return e
    return None


def _collect_open_counterexamples(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Track counterexamples opened and closed by verify_result events, by scope.

    A FAIL ``verify_result`` opens a counterexample entry for its isolate
    (that ``ivy_verify`` run found a counterexample); a later PASS for the
    same isolate closes it (the isolate re-verified clean).

    **The close is scope-matched** (Engine Landing 67 R10). A row carrying an
    ``action`` is a per-action check -- one action's preservation of the
    invariants, never the isolate -- so a per-action FAIL opens a
    counterexample tagged with that ``action``, and a per-action PASS closes
    only the one a per-action FAIL opened on the same action. A whole-isolate
    PASS closes every open counterexample of its isolate, per-action ones
    included. The seed is not part of the scope: it says which run, not what
    was checked. ``status`` is
    the tool-outcome vocabulary from journaling-contract.md's severity
    system #1 (`output-styles/ivy-guided.md` § "Citation and formatting" — PASS/FAIL/WARN for a mechanical tool
    result), not an SMT-solver SAT/UNSAT literal: `ivy_verify`'s own
    result is the source, and a passing run writes PASS, a failing one
    writes FAIL. Keyed by isolate so closing one isolate's counterexample
    never touches a sibling isolate that is still open. Supersedes the
    previous ``gate_verdict``-based reader, which filtered on ``gate_id``
    / ``isolate`` / ``verdict`` fields that live nowhere in the real entry
    envelope or in ``gate_verdict``'s actual payload (``{gate, verdict:
    sound|unsound|abstain, vote}``) — see journaling-contract.md §3.
    """
    # Keyed by (isolate, action); action is None for a whole-isolate row.
    open_cxs: Dict[tuple, Dict[str, Any]] = {}
    for e in events:
        if e.get("type") != "verify_result":
            continue
        payload = e.get("payload", {})
        isolate = payload.get("isolate")
        if not isolate:
            continue
        action = payload.get("action") or None
        status = payload.get("status")
        if status == "FAIL" and payload.get("reason") in _COUNTEREXAMPLE_REASONS:
            entry: Dict[str, Any] = {
                "phase": e.get("phase"),
                "isolate": isolate,
                "last_observed": e.get("ts"),
            }
            if action:
                entry["action"] = action
            open_cxs[(isolate, action)] = entry
        elif status == "PASS" and action:
            open_cxs.pop((isolate, action), None)
        elif status == "PASS":
            for key in [k for k in open_cxs if k[0] == isolate]:
                del open_cxs[key]
    return list(open_cxs.values())


def derive_state(protocol_dir: Path) -> Dict[str, Any]:
    """Roll up journal events into a PROJECT.md state dict."""
    events = _load_journal(protocol_dir)
    verify = _latest_verify_verdict(events)
    iut = _latest_of_type(events, "iut_result")
    last_event_id = events[-1].get("event_id") if events else None

    # mode/phase come from the active-workflow file, not the journal.
    # journaling-contract.md §5 has every ops-skill clear that file at its
    # terminal gate, so its presence means a workflow is still outstanding
    # -- which is exactly what warm-resume needs to know. The journal
    # cannot answer this: phase_transition is written only when a phase
    # changes from a known previous one, so a cleared workflow leaves its
    # last transition standing forever and a first-phase workflow never
    # wrote one at all.
    active = get_active_workflow(str(protocol_dir))
    if active and active.get("workflow") in VALID_MODES - {"idle"}:
        mode = active["workflow"]
        phase = str(active.get("phase") or IDLE_PHASE)
    else:
        mode = "idle"
        phase = IDLE_PHASE

    vp = (verify or {}).get("payload", {})
    raw_status = vp.get("status")
    if raw_status in _ROW_VERIFY_STATUS:
        last_verify = {
            "status": raw_status,
            "timestamp": (verify or {}).get("ts"),
            "isolate": vp.get("isolate"),
        }
        # The latest row whatever its scope, labelled when it is a per-action
        # check (Engine Landing 67 R10): the card renders it "on action X of
        # isolate I", never as the isolate's verdict. Present only then, so a
        # whole-isolate view keeps its three keys.
        if vp.get("action"):
            last_verify["action"] = vp["action"]
    else:
        # verify is None (no verify_result event ever written, or only ERROR
        # rows and empty ones, which `_latest_verify_verdict` skips) clamps here too, but
        # that's the ordinary idle state, not an anomaly -- only
        # warn when a real event's status value fell outside the enum,
        # since that's the case where a stale/garbage status would
        # otherwise silently leak its timestamp/isolate into a NOT_RUN
        # result and PROJECT.md would assert "no verify ran" while naming
        # the isolate and timestamp of one that did.
        if verify is not None:
            push_warning(
                f"[ivy-project-md] verify_result status {raw_status!r} not in "
                f"{sorted(_ROW_VERIFY_STATUS)}; treating last_verify as "
                "NOT_RUN and dropping its timestamp/isolate"
            )
        last_verify = {"status": "NOT_RUN", "timestamp": None, "isolate": None}

    last_iut_run: Optional[Dict[str, Any]] = None
    ip = (iut or {}).get("payload", {})
    if iut and ip.get("verdict") in VALID_IUT_VERDICT:
        last_iut_run = {
            "iut": ip.get("iut"),
            "verdict": ip.get("verdict"),
            "timestamp": iut.get("ts"),
        }

    return {
        "protocol": protocol_dir.name,
        "version": _read_protocol_version(protocol_dir),
        "mode": mode,
        "phase": phase,
        "journal_pointer": (
            f".panther-ivy/workflow-journal.yaml#{last_event_id or 'null'}"
        ),
        "last_verify": last_verify,
        # No producer currently writes progress events with this kind;
        # always empty until one exists.
        "rfc_sections_covered": _collect_decisions(events, "rfc_section_covered"),
        "open_counterexamples": _collect_open_counterexamples(events),
        "last_iut_run": last_iut_run,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Derive PROJECT.md for one protocol.")
    parser.add_argument("--protocol-dir", type=Path, help="Path to protocol-testing/<protocol>/")
    parser.add_argument(
        "--protocol", type=str, help="Protocol name; resolved under cwd/protocol-testing/"
    )
    args = parser.parse_args()

    if args.protocol_dir:
        protocol_dir = args.protocol_dir
    elif args.protocol:
        protocol_dir = Path.cwd() / "protocol-testing" / args.protocol
    else:
        parser.error("--protocol-dir or --protocol required")
        return 2

    state = derive_state(protocol_dir)
    target = resolve_project_md_path(protocol_dir)
    write_project_md(target, state)
    # push_warning buffers rather than writing directly (its usual caller,
    # emit_hook_output, drains it as part of the hook JSON protocol) -- but
    # this script runs as its own subprocess, invoked by render/project-md.py
    # via subprocess.run rather than as an in-process hook module, so nothing
    # else will ever call emit_hook_output here. Drain and print explicitly
    # so a warning from derive_state() doesn't buffer into a list nobody
    # reads before the process exits.
    for warning in drain_warnings():
        print(warning, file=sys.stderr)
    print(f"wrote {target} (mode={state['mode']}, phase={state['phase']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
