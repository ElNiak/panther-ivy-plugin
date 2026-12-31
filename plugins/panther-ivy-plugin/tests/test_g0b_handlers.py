"""Unit tests for G0b handlers in posttooluse/gates/gate_handlers.py."""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

_HOOK_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1] / "hooks" / "scripts")
if _HOOK_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)

from hooks.scripts.posttooluse.gates import gate_handlers as gh  # noqa: E402
from lib.side_state import PLAN_APPROVED, side_state  # noqa: E402


def _ts(offset: int = 0) -> str:
    base = datetime(2026, 5, 5, 12, 0, 0, tzinfo=timezone.utc)
    return (base + timedelta(seconds=offset)).isoformat()


# ---------------------------------------------------------------- parse_g0b


def test_parse_g0b_extracts_the_edited_file_as_the_observed_action():
    """Journal map ticket 15 (from 04, ruling 3): the action G0b judges is not
    the artifact -- the artifact is the plan, read by dispatch_g0b -- so the
    parser returns it as `observed_action`, never as `artifact`.
    """
    hook_input = {
        "tool_name": "Edit",
        "tool_input": {"file_path": "protocol-testing/bgp/bgp.ivy"},
        "tool_response": {"success": True, "summary": "1 line changed"},
    }
    ctx = gh.parse_g0b(hook_input)
    assert ctx is not None  # narrow Optional[dict] for type-checkers
    assert ctx["tool_name"] == "Edit"
    assert ctx["observed_action"] == "protocol-testing/bgp/bgp.ivy"
    assert "artifact" not in ctx
    assert "tool_input_digest" in ctx and len(ctx["tool_input_digest"]) > 0
    assert ctx["tool_result_excerpt"]  # non-empty


def test_parse_g0b_extracts_the_bash_command_as_the_observed_action():
    """A Bash command is an action, not an artifact: five archived rows held
    whole heredocs in the path field because this parser once stored it there.
    """
    hook_input = {
        "tool_name": "Bash",
        "tool_input": {"command": "pytest tests/", "description": "Run tests"},
        "tool_response": {"output": "5 passed"},
    }
    ctx = gh.parse_g0b(hook_input)
    assert ctx is not None  # narrow Optional[dict] for type-checkers
    assert ctx["tool_name"] == "Bash"
    assert ctx["observed_action"] == "pytest tests/"
    assert "artifact" not in ctx


def test_parse_g0b_returns_none_on_missing_artifact():
    hook_input = {"tool_name": "Edit", "tool_input": {}, "tool_response": {}}
    assert gh.parse_g0b(hook_input) is None


# ---------------------------------------------------------------- predicate_g0b


def _pa(ts, plan_file=None):
    payload = {"plan_file": plan_file} if plan_file else {"workflow": "refine"}
    return {"ts": ts, "type": "plan_approved", "payload": payload}


def _gd(ts):
    return {"ts": ts, "type": "gate_dispatched", "payload": {"gate": "g0b"}}


def _gv(ts, **more):
    return {
        "ts": ts,
        "type": "gate_verdict",
        "event_id": ts,
        "payload": {"gate": "g0b", "verdict": "sound", **more},
    }


@pytest.fixture
def fixed_now():
    """Patch lib.workflow_state.knowledge_capture (or wherever predicate reads 'now') to a fixed value."""
    fixed = datetime(2026, 5, 5, 12, 0, 0, tzinfo=timezone.utc)
    with patch.object(gh, "_now_iso", return_value=fixed.isoformat()):
        yield fixed


@pytest.fixture(autouse=True)
def owns_plan():
    """Default the 03-A ownership test to True for the cycle-logic tests below.

    Those tests are about the dispatched/verdict CYCLE, not about whose plan it
    is, and every one of them predates the ownership check. Without this they
    would all now assert False for the wrong reason, and a real regression in
    the cycle logic would be invisible. The ownership behaviour itself is
    tested explicitly in the block further down, which overrides this.

    Both halves are defaulted, because the predicate asks two questions now:
    "is there a watermark at all" and "does it match this entry". They are
    reported separately so a dead writer cannot hide behind an ordinary
    decline, and a cycle-logic test that answered only the second would stop
    at the first.
    """
    with patch.object(gh, "has_plan_approved_watermark", return_value=True), \
         patch.object(gh, "plan_approved_is_ours", return_value=True):
        yield


def test_predicate_returns_false_when_no_plan_approved(fixed_now):
    journal = []
    ctx = {"protocol_dir": "/tmp/no-such-dir"}
    with patch.object(gh, "get_journal_entries", return_value=journal):
        assert gh.predicate_g0b(ctx) is False


def test_predicate_returns_true_when_plan_approved_unpaired(fixed_now):
    journal = [_pa(_ts(0))]
    ctx = {"protocol_dir": "/tmp/x"}
    with patch.object(gh, "get_journal_entries", return_value=journal):
        assert gh.predicate_g0b(ctx) is True


def test_predicate_returns_false_when_gate_verdict_after_plan_approved(fixed_now):
    journal = [_pa(_ts(0)), _gd(_ts(10)), _gv(_ts(20))]
    ctx = {"protocol_dir": "/tmp/x"}
    with patch.object(gh, "get_journal_entries", return_value=journal):
        assert gh.predicate_g0b(ctx) is False  # cycle closed


def test_a_vote_closed_again_answers_the_plan_of_its_first_row(fixed_now):
    """A late critic reply closes the first plan's vote again after a second plan."""
    first = _gv(_ts(20))
    again = _gv(_ts(40), supersedes=first["event_id"])
    ctx = {"protocol_dir": "/tmp/x"}
    journal = [_pa(_ts(0)), first, again]
    with patch.object(gh, "get_journal_entries", return_value=journal):
        assert gh.predicate_g0b(ctx) is False
    journal = [_pa(_ts(0)), first, _pa(_ts(30)), again]
    with patch.object(gh, "get_journal_entries", return_value=journal):
        assert gh.predicate_g0b(ctx) is True


def test_predicate_returns_false_when_cycle_in_flight(fixed_now):
    # gate_dispatched at ts=-30 minutes; "now" is 12:00:00. Within 2h → cycle in flight.
    in_flight_ts = (fixed_now - timedelta(minutes=30)).isoformat()
    pa_ts = (fixed_now - timedelta(minutes=35)).isoformat()
    journal = [_pa(pa_ts), _gd(in_flight_ts)]
    ctx = {"protocol_dir": "/tmp/x"}
    with patch.object(gh, "get_journal_entries", return_value=journal):
        assert gh.predicate_g0b(ctx) is False


def test_predicate_returns_true_on_orphan_gate_dispatched(fixed_now):
    # gate_dispatched at ts=-3h with NO gate_verdict after → orphan, should re-fire.
    orphan_ts = (fixed_now - timedelta(hours=3)).isoformat()
    pa_ts = (fixed_now - timedelta(hours=3, minutes=5)).isoformat()
    journal = [_pa(pa_ts), _gd(orphan_ts)]
    ctx = {"protocol_dir": "/tmp/x"}
    with patch.object(gh, "get_journal_entries", return_value=journal):
        assert gh.predicate_g0b(ctx) is True


# ---------------------------------------------------------------- dispatch_g0b


def test_dispatch_g0b_appends_gate_dispatched_with_plan_approved_ts(
    fixed_now, tmp_path
):
    journal_dir = tmp_path / "proto"
    journal_dir.mkdir()
    journal = [_pa(_ts(0), plan_file="/plans/humming.md")]

    captured_appends = []
    captured_emits = []

    def fake_append(
        protocol_dir, event_type, payload, workflow=None, phase=None, session_id=None
    ):
        captured_appends.append({"event_type": event_type, "payload": payload})
        return True

    def fake_emit(event, system_message, additional_context=None):
        captured_emits.append(
            {
                "event": event,
                "system_message": system_message,
                "additional_context": additional_context,
            }
        )

    ctx = {
        "protocol_dir": str(journal_dir),
        "tool_name": "Edit",
        "observed_action": "protocol-testing/bgp/bgp.ivy",
        "tool_input_digest": "abc123",
        "tool_result_excerpt": "1 line changed",
        "workflow_ctx": None,
    }

    with patch.object(gh, "get_journal_entries", return_value=journal), patch.object(
        gh, "append_journal_event", side_effect=fake_append
    ), patch.object(gh, "emit_hook_output", side_effect=fake_emit):
        gh.dispatch_g0b(ctx)

    assert len(captured_appends) == 1
    payload = captured_appends[0]["payload"]
    assert payload["gate"] == "g0b"
    assert payload["trigger"] == "run-gate.py --id g0b"
    assert payload["plan_approved_ts"] == _ts(0)
    # Ticket 15: the artifact is the PLAN (what fidelity is judged against),
    # the action rides beside it.
    assert payload["artifact"] == "/plans/humming.md"
    assert payload["observed_action"] == "protocol-testing/bgp/bgp.ivy"
    assert "methodology" not in payload

    assert len(captured_emits) == 1
    assert "[G0b plan-fidelity gate]" in captured_emits[0]["system_message"]
    assert "appended to journal at" in captured_emits[0]["system_message"]
    assert "g-fidelity-critic" in captured_emits[0]["additional_context"]
    assert "plan_file=/plans/humming.md" in captured_emits[0]["additional_context"]


def test_dispatch_g0b_writes_a_null_artifact_when_the_plan_has_no_file(
    fixed_now, tmp_path
):
    """A plan_approved without a plan_file leaves `artifact` None -- never the
    action, never a sentinel (04, rulings 1 and 3).
    """
    journal = [_pa(_ts(0))]
    captured = []

    def fake_append(protocol_dir, event_type, payload, workflow=None, phase=None,
                    session_id=None):
        captured.append(payload)
        return True

    ctx = {
        "protocol_dir": str(tmp_path),
        "tool_name": "Bash",
        "observed_action": "cat <<'EOF' > x\nline\nEOF",
        "tool_input_digest": "abc123",
        "tool_result_excerpt": "",
        "workflow_ctx": None,
    }
    with patch.object(gh, "get_journal_entries", return_value=journal), patch.object(
        gh, "append_journal_event", side_effect=fake_append
    ), patch.object(gh, "emit_hook_output"):
        gh.dispatch_g0b(ctx)

    assert captured[0]["artifact"] is None
    assert captured[0]["observed_action"].startswith("cat <<'EOF'")


# ------------------------------------------------- 03-A: plan_approved OWNERSHIP
#
# The defect these pin: G0b took the newest plan_approved in a SHARED journal
# with no ownership test, and rendered plan-fidelity verdicts against plans
# belonging to sessions that were not running. Observed twice, both citing
# ts=2026-09-09T12:59:07 from session f657f451.


def test_predicate_false_when_plan_approved_belongs_to_another_session(fixed_now):
    """The regression. An unpaired plan_approved is NOT enough on its own."""
    journal = [_pa(_ts(0))]
    ctx = {"protocol_dir": "/tmp/x"}
    with patch.object(gh, "get_journal_entries", return_value=journal), \
         patch.object(gh, "plan_approved_is_ours", return_value=False):
        assert gh.predicate_g0b(ctx) is False


def test_predicate_records_why_it_declined_on_foreign_plan(fixed_now):
    """A silent False is what made this defect survive: the old skip reason said
    'predicate returned False', which reads like 'no unpaired plan_approved'.
    """
    journal = [_pa(_ts(0))]
    ctx = {"protocol_dir": "/tmp/x"}
    with patch.object(gh, "get_journal_entries", return_value=journal), \
         patch.object(gh, "plan_approved_is_ours", return_value=False):
        gh.predicate_g0b(ctx)
    assert "another session" in ctx.get("skip_reason", "")
    assert "no plan_approved watermark" not in ctx.get("skip_reason", "")


def test_predicate_names_a_missing_watermark_as_its_own_cause(fixed_now):
    """A missing watermark is not the same finding as a peer's plan.

    No watermark has two readings -- this session approved no plan, or
    `mcp/plan-approved-watermark.py` never ran -- and the second would make
    G0b silent for every session with nothing saying so. The hook fails open
    and this predicate fails closed, so that failure is invisible unless the
    message names the hook.
    """
    journal = [_pa(_ts(0))]
    ctx = {"protocol_dir": "/tmp/x"}
    with patch.object(gh, "get_journal_entries", return_value=journal), \
         patch.object(gh, "has_plan_approved_watermark", return_value=False):
        assert gh.predicate_g0b(ctx) is False
    reason = ctx.get("skip_reason", "")
    assert "no plan_approved watermark" in reason
    assert "plan-approved-watermark.py" in reason, (
        "the message must name the hook whose silence would cause this"
    )
    assert "another session" not in reason


def test_predicate_passes_the_entry_ts_to_the_ownership_test(fixed_now):
    """Ownership must be judged on the entry the gate actually anchored on."""
    journal = [_pa(_ts(0)), _pa(_ts(50))]
    ctx = {"protocol_dir": "/tmp/x"}
    with patch.object(gh, "get_journal_entries", return_value=journal), \
         patch.object(gh, "plan_approved_is_ours", return_value=True) as owns:
        gh.predicate_g0b(ctx)
    assert owns.call_args[0][0] == _ts(50)  # the NEWEST one, not the first


# ---- the ownership helper itself -------------------------------------------


def _mark(session_id: str, ts: str) -> None:
    """Seed the `PLAN_APPROVED` slot for ``session_id`` through the store itself.

    Seeding by slot rather than by path is the point: the store owns where the
    watermark lives, and a test that composed the path itself would keep
    passing after the store moved it.
    """
    side_state({"session_id": session_id}).update(PLAN_APPROVED, lambda _p: {"ts": ts})


def test_plan_approved_is_ours_false_without_a_watermark():
    """Fail-closed: a session that approved no plan owns no plan_approved."""
    from hooks.scripts.lib.hook_utils import session as sess
    assert sess.plan_approved_is_ours(_ts(0), {"session_id": "sess-t11-absent"}) is False


def test_plan_approved_is_ours_true_just_after_the_watermark():
    """The real shape: the hook marks, then the journal entry lands moments later."""
    from hooks.scripts.lib.hook_utils import session as sess
    _mark("sess-t11-just-after", _ts(0))
    assert sess.plan_approved_is_ours(
        _ts(2), {"session_id": "sess-t11-just-after"}
    ) is True


def test_plan_approved_is_ours_reads_a_z_stamp():
    """The hooks' Python reads a time that ends in ``Z``, which Python 3.10 refuses."""
    from hooks.scripts.lib.hook_utils import session as sess
    _mark("sess-z-stamp", _ts(0))
    stamp = _ts(2).replace("+00:00", "Z")
    assert stamp.endswith("Z")
    assert sess.plan_approved_is_ours(stamp, {"session_id": "sess-z-stamp"}) is True


def test_plan_approved_is_ours_false_for_a_peer_appended_later():
    """A lower bound alone would pass this. A peer's plan appended AFTER ours is
    newer than our watermark too, so the window is bounded on both sides.
    """
    from hooks.scripts.lib.hook_utils import session as sess
    _mark("sess-t11-peer-later", _ts(0))
    assert sess.plan_approved_is_ours(
        _ts(3600), {"session_id": "sess-t11-peer-later"}
    ) is False


def test_plan_approved_is_ours_false_for_an_older_foreign_plan():
    """The observed defect, as data: a stale entry from two days earlier."""
    from hooks.scripts.lib.hook_utils import session as sess
    _mark("sess-t11-foreign", _ts(0))
    assert sess.plan_approved_is_ours(
        "2026-09-09T12:59:07.227267+00:00", {"session_id": "sess-t11-foreign"}
    ) is False


def test_plan_approved_is_ours_survives_a_corrupt_watermark():
    """Hot path. Unparseable state must decline, never raise.

    Written as bytes rather than through the store, because the store has no
    verb for storing a non-document: the corruption this guards against comes
    from a truncated write or a foreign writer, not from an `update` call.
    """
    from hooks.scripts.lib.hook_utils import session as sess
    session_id = "sess-t11-corrupt"
    d = Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions" / session_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "plan-approved-watermark.json").write_text("{not json")
    assert sess.plan_approved_is_ours(_ts(0), {"session_id": session_id}) is False


def test_plan_approved_is_ours_false_on_missing_entry_ts():
    from hooks.scripts.lib.hook_utils import session as sess
    assert sess.plan_approved_is_ours(None) is False


# ------------------------------- hook-review ticket 30, site 12: the digest is emitted


def test_the_held_question_names_the_action_by_its_digest(fixed_now, tmp_path):
    """An ABSTAIN holds the gate, and the user is asked about one action.

    No second round of critics follows: the loop reads the dissent and puts
    the three options to the user, naming the action by its
    ``tool_input_digest`` so the answer attaches to the action judged.
    """
    ctx = gh.parse_g0b({
        "tool_name": "Bash",
        "tool_input": {"command": "echo g0b-probe"},
        "tool_response": {"output": "g0b-probe"},
    })
    assert ctx is not None
    ctx.update(protocol_dir=str(tmp_path), workflow_ctx=None)
    directives = []

    def fake_emit(event, system_message, additional_context=None):
        directives.append(additional_context)

    with patch.object(gh, "get_journal_entries",
                      return_value=[_pa(_ts(0), plan_file="/plans/p.md")]), \
         patch.object(gh, "append_journal_event", return_value=True), \
         patch.object(gh, "emit_hook_output", side_effect=fake_emit):
        gh.dispatch_g0b(ctx)

    abstain = directives[0][directives[0].index("On VERDICT_ABSTAIN"):]
    assert f"tool_input_digest sha256:{ctx['tool_input_digest']}" in abstain
    assert "the gate is held" in abstain
    assert "ask the user accept or fix" in abstain
    assert "Re-dispatch" not in abstain
    assert "ABSTAIN cycles" not in abstain


# --------------- site 15: journal timestamps are instants, and an unreadable one is named


def test_timestamps_are_ordered_as_instants_not_as_strings(fixed_now):
    """Two writers, two repos: string order is not time order once an offset differs.

    The plan was approved at 09:00Z (written with a +02:00 offset) and its
    verdict landed at 09:30Z. As strings "…T09:30…" sorts BEFORE "…T11:00…",
    so the closed cycle read as open and G0b fired again.
    """
    journal = [
        _pa("2026-05-05T11:00:00+02:00"),
        _gd("2026-05-05T09:10:00+00:00"),
        _gv("2026-05-05T09:30:00+00:00"),
    ]
    ctx = {"protocol_dir": "/tmp/x"}
    with patch.object(gh, "get_journal_entries", return_value=journal):
        assert gh.predicate_g0b(ctx) is False  # cycle closed


def test_an_unreadable_plan_ts_is_named_rather_than_read_as_a_peers_plan(fixed_now):
    journal = [_pa("not-a-timestamp")]
    ctx = {"protocol_dir": "/tmp/x"}
    with patch.object(gh, "get_journal_entries", return_value=journal):
        assert gh.predicate_g0b(ctx) is False
    reason = ctx.get("skip_reason", "")
    assert "unreadable ts" in reason and "not-a-timestamp" in reason, reason


def test_an_unreadable_gate_row_ts_declines_with_its_reason_instead_of_crashing(fixed_now):
    """A malformed ``gate_dispatched`` ts reached ``datetime.fromisoformat`` and raised."""
    journal = [_pa(_ts(0)), _gd("garbage")]
    ctx = {"protocol_dir": "/tmp/x"}
    with patch.object(gh, "get_journal_entries", return_value=journal):
        assert gh.predicate_g0b(ctx) is False
    assert "unreadable ts" in ctx.get("skip_reason", "")
    assert "gate_dispatched" in ctx.get("skip_reason", "")
