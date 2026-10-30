"""The gate tally writer's records: what a G1-G5 fan-out settled.

At the return that completes a G1-G5 critic fan-out, ``record/return-shape.py``
writes ``gate_verdict`` and then, through this module, the records the vote
settles, in the home of the ``gate_dispatched`` row the fan-out answers (the
row its tally was bound to when it opened), whatever flag is live by then:

* a SOUND or UNSOUND vote is a **gate determination** (decider ``gate``). A gate
  has no framing, so its question is a fixed sentence naming the gate and the
  judged file, its alternatives are the three verdicts, each argued by the
  reasons of the critics who voted it, and it marks none recommended. Its
  rationale is the majority critics' reasons, in their own words. It cites the
  ``gate_verdict`` row, each critic's preserved reply and dispatch prompt, the
  judged file's content for G2 and G3, and the judged run's preserved output for
  G4 and G5;
* an UNSOUND vote also opens one **GAP work ticket** per distinct ``#NN`` at
  ``file:line`` the UNSOUND replies cite, its opener the ``gate_verdict`` row;
* an ABSTAIN vote writes no determination and opens one **question ticket**.

G0, G0b, G6, G7 and G8 settle plan, knowledge and triage questions, which are
routing, and write nothing here. A citation whose target was not kept is kept,
marked ``unresolved`` with the reason, and never dropped.

Every write happens inside one hold of the home's record lock, taken after the
journal lock of the ``gate_verdict`` append has been released.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from lib.ai_stamp import ROW_WAIT_S, compute_ai_stamp, plugin_root
from lib.gate_tally import (
    DETERMINATION_GATES,
    GATE_NAMES,
    NOT_GIVEN,
    VERDICTS,
    distinct_findings,
    majority_reasons,
    parse_verdict_line,
)
from lib.hook_utils.session import payload_session_id
from lib.workflow_state.context import _find_protocol_testing_root
from lib.workflow_state.locking import LockOrderError
from lib.workflow_state.preserved import NOT_PRESERVED, preserve, store_path
from lib.workflow_state.record_writer import (
    Deadline,
    Hold,
    RecordRefused,
    citation,
    open_ticket,
    record_hold,
    resolve_home,
    source_stamp,
    write_determination,
)

#: The time the whole write may take, the transcript wait and git included,
#: inside the hook's own registration budget.
_BUDGET_S = 3.0
#: The gates whose critics judge a file the model wrote, and so cite its content.
_AI_OUTPUT_GATES = frozenset({"g2", "g3"})
#: The gates whose critics judge a tool's run, and so cite its preserved output.
_TOOL_OUTPUT_GATES = frozenset({"g4", "g5"})
_NO_ARGUMENT = "no critic voted it"
_POINTER_KEYS = ("digest", "size", "sub_kind")


def _subject(path: str | None) -> dict[str, Any] | None:
    return {"kind": "file_symbol", "value": path, "file": path} if path else None


def _finding_subject(scope: str) -> dict[str, Any]:
    """A finding's ``file:line`` as a subject; the file is the part before the line."""
    head, _, tail = scope.rpartition(":")
    file = head if head and tail.replace("-", "").isdigit() else scope
    return {"kind": "file_symbol", "value": scope, "file": file}


def question(gate: str, subject_text: str) -> str:
    """The fixed question a gate's fan-out answers."""
    return f"Is {subject_text} sound under {gate.upper()} ({GATE_NAMES[gate]})?"


def alternatives(entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The three verdicts, each argued by the reasons of the critics who voted it."""
    alts = []
    for verdict in VERDICTS:
        reasons = majority_reasons(entries, verdict)
        alts.append({"text": verdict, "argument": "; ".join(reasons) or _NO_ARGUMENT})
    return alts


def _unresolved(
    sub_kind: str,
    reason: str,
    *,
    at: str,
    by: str | None,
    note: str,
    known: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """A preserved-output citation whose target was not found, kept with the reason.

    The pointer keeps every key that is known: a prompt whose file is absent is
    still named by its digest and size, while an output nobody kept has only its
    sub-kind, fewer keys than a resolved pointer carries.
    """
    pointer = {k: known[k] for k in _POINTER_KEYS if k in known} if known else {"sub_kind": sub_kind}
    cite = citation("preserved_output", pointer, attached_at=at, attached_by=by, note=note)
    cite["unresolved"] = reason if reason.startswith(NOT_PRESERVED) else f"{NOT_PRESERVED}{reason}"
    return cite


def _kept(pointer: Mapping[str, Any], *, at: str, by: str | None, note: str) -> dict[str, Any]:
    return citation(
        "preserved_output", {k: pointer[k] for k in _POINTER_KEYS}, attached_at=at, attached_by=by, note=note
    )


def _critic_citations(hold: Hold, entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Each critic's reply and dispatch prompt, as its return kept them."""
    at, by = hold.now, hold.session_id
    cites: list[dict[str, Any]] = []
    for n, entry in enumerate(entries, start=1):
        label = f"critic {n} ({entry['verdict']})"
        reply = entry.get("reply")
        if isinstance(reply, dict):
            cites.append(_kept(reply, at=at, by=by, note=f"{label} reply"))
        else:
            cites.append(_unresolved("agent_reply", reply or "the reply was not kept", at=at, by=by, note=f"{label} reply"))
        prompt = entry.get("prompt")
        note = f"{label} dispatch prompt"
        if not isinstance(prompt, dict):
            cites.append(_unresolved("prompt", "the dispatch carried no prompt", at=at, by=by, note=note))
        elif store_path(hold.home.protocol_dir, "prompt", prompt["digest"]).exists():
            cites.append(_kept(prompt, at=at, by=by, note=note))
        else:
            cites.append(
                _unresolved(
                    "prompt",
                    "the prompt-capture hook kept no file under its digest in this home",
                    at=at, by=by, note=note, known=prompt,
                )
            )
    return cites


def _judged_citations(hold: Hold, gate: str, dispatch: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """What the critics judged: the file the model wrote (G2, G3) or the tool's run (G4, G5)."""
    at, by = hold.now, hold.session_id
    artifact = (dispatch or {}).get("artifact")
    if gate in _AI_OUTPUT_GATES:
        note = f"the judged file {artifact or '(none recorded)'}"
        # A relative path names a file under the workspace root, as a subject does.
        path = Path(artifact) if artifact else None
        if path is not None and not path.is_absolute():
            workspace = _find_protocol_testing_root()[1]
            path = Path(workspace) / path if workspace else path
        try:
            content = path.read_bytes() if path is not None else None
        except OSError as exc:
            content, why = None, f"{artifact} could not be read: {exc}"
        else:
            why = "the dispatch names no judged file" if content is None else ""
        pointer = preserve(hold.home.protocol_dir, "ai_output", content) if content is not None else why
        cites = [
            _kept(pointer, at=at, by=by, note=note)
            if isinstance(pointer, dict)
            else _unresolved("ai_output", pointer, at=at, by=by, note=note)
        ]
        cites.append(
            _unresolved(
                "prompt",
                f"the gate tally writer does not hold the prompt of the turn that wrote {artifact or 'the file'}",
                at=at, by=by, note="the prompt beside the judged file",
            )
        )
        return cites
    if gate in _TOOL_OUTPUT_GATES:
        pointer = (dispatch or {}).get("preserved_output")
        note = "the judged run's output"
        if isinstance(pointer, dict) and all(k in pointer for k in _POINTER_KEYS):
            return [_kept(pointer, at=at, by=by, note=note)]
        reason = pointer if isinstance(pointer, str) else "the dispatch row carries no preserved output"
        return [_unresolved("tool_output", reason, at=at, by=by, note=note)]
    return []


def _ai_stamp(data: dict[str, Any], entries: Sequence[Mapping[str, Any]], deadline: Deadline) -> tuple[dict[str, Any], list[str]]:
    """The critics' models, verbatim and in return order, and the turn's versions."""
    computed = compute_ai_stamp(data, plugin_root(), wait_s=min(ROW_WAIT_S, deadline.remaining()))
    stamp = dict(computed.stamp)
    models: list[str] = []
    gaps = [g for g in computed.gaps]
    for n, entry in enumerate(entries, start=1):
        model = entry.get("model")
        if not model:
            gaps.append(f"critic {n}'s model was not read")
        elif model not in models:
            models.append(model)
    stamp["models"] = models
    return stamp, gaps


def _abstain_text(gate: str, subject_text: str, entries: Sequence[Mapping[str, Any]], split: str) -> str:
    reasons = []
    for n, entry in enumerate(entries, start=1):
        parsed = parse_verdict_line(entry.get("line"))
        reason = parsed.reason if parsed and parsed.reason else NOT_GIVEN
        reasons.append(f"critic {n} {entry['verdict']}: {reason}")
    return f"{question(gate, subject_text)} The fan-out ended ABSTAIN ({split}); " + "; ".join(reasons)


def write_gate_records(
    data: dict[str, Any],
    gate: str,
    entries: Sequence[Mapping[str, Any]],
    outcome: str,
    *,
    verdict_event_id: str,
    verdict_payload: Mapping[str, Any],
    dispatch: Mapping[str, Any],
) -> str:
    """Write what a completed G1-G5 fan-out settled, and say what was written.

    Args:
        data: The completing return's hook payload.
        gate: The gate, such as ``"g2"``.
        entries: The fan-out's tally entries, in return order.
        outcome: SOUND, UNSOUND or ABSTAIN.
        verdict_event_id: The ``event_id`` of the ``gate_verdict`` row just written.
        verdict_payload: That row's payload.
        dispatch: The ``gate_dispatched`` row the tally was bound to, as
            ``lib.workflow_state.owed_gates.bind_dispatch`` returned it: its
            ``home`` is where every record goes, and its ``artifact`` and
            ``preserved_output`` are what the critics judged.

    Returns:
        A clause for the hook's line, starting ``; ``, or ``""`` for a gate
        that writes no record.
    """
    if gate not in DETERMINATION_GATES:
        return ""
    session = payload_session_id(data)
    home = resolve_home(dispatch.get("home"), session)
    if isinstance(home, str):
        return f"; no record written ({home})"
    deadline = Deadline(_BUDGET_S)
    artifact = dispatch.get("artifact")
    subject = _subject(artifact)
    subject_text = artifact or "none recorded"
    split = "/".join(entry["verdict"] for entry in entries)
    opener = {"kind": "journal_row", "home": home.label, "event_id": verdict_event_id}
    gaps: list[str] = []
    try:
        with record_hold(home, session_id=session) as hold:
            row = citation(
                "journal_row",
                {"home": home.label, "event_id": verdict_event_id},
                attached_at=hold.now,
                attached_by=session,
                note=f"the {gate.upper()} gate_verdict",
                payload_copy=dict(verdict_payload),
            )
            if outcome == "ABSTAIN":
                tid = open_ticket(
                    hold, kind="question", text=_abstain_text(gate, subject_text, entries, split),
                    by="gate_tally_writer", opener=opener, subject=subject, opened_citations=[row],
                )
                written = f"; recorded question ticket {tid} to {hold.home.state_dir}"
            else:
                stamp, gaps = _ai_stamp(data, entries, deadline)
                source, source_gap = source_stamp(subject, deadline)
                if source_gap:
                    gaps.append(source_gap)
                determined = write_determination(
                    hold,
                    decider="gate",
                    question=question(gate, subject_text),
                    alternatives=alternatives(entries),
                    answer=outcome,
                    rationale="; ".join(majority_reasons(entries, outcome)) or NOT_GIVEN,
                    subject=subject,
                    citations=[row, *_critic_citations(hold, entries), *_judged_citations(hold, gate, dispatch)],
                    ai_stamp=stamp,
                    source_stamp=source,
                    summary=f"{gate.upper()} {outcome} on {subject_text} ({split})",
                    deadline=deadline,
                )
                tickets = []
                if outcome == "UNSOUND":
                    for finding in distinct_findings(entries):
                        tickets.append(
                            open_ticket(
                                hold,
                                kind="work",
                                text=f"[GAP: {finding.pattern}] {finding.reason} at {finding.scope} ({gate.upper()} UNSOUND)",
                                by="gate_tally_writer",
                                opener=opener,
                                subject=_finding_subject(finding.scope),
                                opened_citations=[row],
                            )
                        )
                # The ids are named: the hold places one in-file locator per GAP ticket.
                named = f" ({', '.join(tickets)})" if tickets else ""
                written = (
                    f"; recorded determination {determined.determination_id}"
                    f" and {len(tickets)} GAP ticket(s){named} to {hold.home.state_dir}"
                )
            gaps += hold.warnings
    except (RecordRefused, LockOrderError, OSError) as exc:
        return f"; no record written ({type(exc).__name__}: {exc})"
    return written + (f" ({'; '.join(gaps)})" if gaps else "")
