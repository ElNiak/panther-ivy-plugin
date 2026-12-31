"""A gate tally files in the home of the dispatch it answers.

The orchestrator drains a G1-G5 gate when the specialist that made it owed
returns, and the specialist has cleared its workflow flag by then. A tally that
looked up the session's live flag for its home therefore wrote nothing at that
drain: no preserved reply, no ``gate_verdict``, no determination.

The ``gate_dispatched`` row the drain answers already names the home, the
workflow and the phase. So the first critic's PreToolUse binds the tally to
that row, found by the ``event_id`` its ``description`` names, or, with no id,
by a search of every home for this session's one unpaired dispatch of the gate.
Every record of the vote then goes to that row's home, flag or no flag. When
nothing binds, nothing is written and the lines say why. G0, whose
dispatch row the opener writes itself, still files by the flag.
"""

from __future__ import annotations

import importlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from tests._hook_run import run_hook_script
from tests._module_table import drop_modules

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
DISPATCH = SCRIPTS / "record" / "agent-dispatch.py"
RETURN = SCRIPTS / "record" / "return-shape.py"
STYLE = SCRIPTS / "prompt" / "style.py"
SID = "s-bind"
CRITIC = "panther-ivy-plugin:g-fidelity-critic"
SOUND = 'VERDICT_SOUND(#00, "the property holds", "bgp_verify_error_queue.ivy")'
UNSOUND = (
    'VERDICT_UNSOUND(#207, "the guard is missing", '
    '"bgp/bgp_stack/bgp_queue.ivy:12")'
)


@pytest.fixture(autouse=True)
def _scripts_on_path():
    sys.path.insert(0, str(SCRIPTS))
    yield
    sys.path.remove(str(SCRIPTS))
    # As the other tally tests do: the parser and the workflow-state package
    # go, and nothing else, because a later test that already holds a class
    # from a reloaded module (side-state's Kind) would compare it against a
    # new one.
    drop_modules("lib.gate_tally", "lib.workflow_state")


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """A workspace root holding the plugin home and two protocol homes."""
    import tempfile

    root = tmp_path / "protocol-testing"
    for home in ("bgp", "minip"):
        (root / home / ".panther-ivy").mkdir(parents=True)
    (root / ".panther-ivy").mkdir()
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
    return tmp_path


def _home(ws: Path, name: str) -> Path:
    root = ws / "protocol-testing"
    return root if name == "plugin" else root / name


def _run(script: Path, payload: dict, ws: Path, *args: str) -> dict:
    env = {
        "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
        "IVY_WORKSPACE_ROOT": str(ws),
        "TMPDIR": str(ws),
    }
    return run_hook_script(script, payload, argv=args, env=env, cwd=ws)


def _dispatch_row(
    ws: Path,
    home: str,
    gate: str,
    *,
    sid: str = SID,
    workflow: str = "refine",
    phase: str = "4",
    artifact: str | None = "bgp/bgp_tests/bgp_verify_error_queue.ivy",
    ts: datetime | None = None,
) -> str:
    """Append a ``gate_dispatched`` row to one home's journal and return its id."""
    journal = importlib.import_module("lib.workflow_state.journal")
    schema = importlib.import_module("lib.workflow_state.schema")
    event_id = schema.new_event_id()
    assert journal.append_journal_event(
        str(_home(ws, home)),
        "gate_dispatched",
        {"gate": gate, "trigger": "test", "artifact": artifact},
        workflow,
        phase,
        session_id=sid,
        event_id=event_id,
    )
    if ts is not None:
        _rewrite_ts(ws, home, event_id, ts)
    return event_id


def _rewrite_ts(ws: Path, home: str, event_id: str, ts: datetime) -> None:
    path = _home(ws, home) / ".panther-ivy" / "workflow-journal.yaml"
    rows = yaml.safe_load(path.read_text())
    for row in rows:
        if row.get("event_id") == event_id:
            row["ts"] = ts.isoformat()
    path.write_text(yaml.safe_dump(rows, default_flow_style=False))


def _flag(ws: Path, home: str, sid: str = SID) -> None:
    state = {"workflow": "refine", "phase": "4", "session_id": sid}
    (_home(ws, home) / ".panther-ivy" / "active-workflow").write_text(
        yaml.safe_dump(state)
    )


def _rows(ws: Path, home: str, etype: str) -> list[dict]:
    path = _home(ws, home) / ".panther-ivy" / "workflow-journal.yaml"
    if not path.exists():
        return []
    return [r for r in yaml.safe_load(path.read_text()) or [] if r.get("type") == etype]


def _description(gate: str, n: int, event_id: str | None) -> str:
    tail = f" (dispatch {event_id})" if event_id else ""
    return f"{gate.upper()} critic {n}{tail}"


def _open(
    ws: Path, gate: str, event_id: str | None = None, sid: str = SID, n: int = 1
) -> dict:
    return _run(
        DISPATCH,
        {
            "session_id": sid,
            "tool_name": "Agent",
            "tool_use_id": f"toolu_{n}_{event_id}",
            "tool_input": {
                "subagent_type": CRITIC,
                "description": _description(gate, n, event_id),
                "prompt": "<critic prompt>",
            },
        },
        ws,
        "--event",
        "PreToolUse",
    )


def _return(
    ws: Path, gate: str, text: str, n: int, event_id: str | None = None, sid: str = SID
) -> dict:
    return _run(
        RETURN,
        {
            "session_id": sid,
            "hook_event_name": "PostToolUse",
            "tool_name": "Agent",
            "tool_use_id": f"toolu_{n}_{event_id}",
            "tool_input": {
                "subagent_type": CRITIC,
                "description": _description(gate, n, event_id),
                "prompt": "<critic prompt>",
            },
            "tool_response": {
                "status": "completed",
                "content": [{"type": "text", "text": text}],
                "agentId": f"a{n}",
                "resolvedModel": "claude-sonnet-5-5",
            },
        },
        ws,
        "--event",
        "PostToolUse",
    )


def _fan_out(ws: Path, gate: str, replies, event_id: str | None = None) -> list[dict]:
    """Three dispatches, then three returns, as the orchestrator's drain does."""
    opened = [_open(ws, gate, event_id, n=n) for n in (1, 2, 3)]
    returned = [
        _return(ws, gate, text, n, event_id) for n, text in enumerate(replies, start=1)
    ]
    return opened + returned


def _tally(gate: str, sid: str = SID):
    from lib.side_state import GATE_TALLY, side_state

    return side_state({"session_id": sid}).read(GATE_TALLY, gate)


def _bind(gate: str, event_id: str | None = None, sid: str = SID):
    owed = importlib.import_module("lib.workflow_state.owed_gates")
    return owed.bind_dispatch(gate, sid, event_id)


class TestTheDescriptionNamesTheDispatch:
    def test_the_id_is_read_beside_the_gate(self):
        tally = importlib.import_module("lib.gate_tally")
        description = "G4 critic 2 (dispatch 3f9a1c2b7d4e)"
        assert tally.dispatch_id_from_description(description) == "3f9a1c2b7d4e"
        assert tally.gate_from_description(description) == "g4"

    @pytest.mark.parametrize(
        "description",
        ["G4 critic 1", "G4 critic (dispatch 3f9a)", "dispatch", ""],
    )
    def test_no_id_reads_as_none(self, description):
        tally = importlib.import_module("lib.gate_tally")
        assert tally.dispatch_id_from_description(description) is None


class TestTheBinding:
    def test_an_id_binds_its_row_even_where_the_search_would_not(self, ws):
        in_bgp = _dispatch_row(ws, "bgp", "g4")
        _dispatch_row(ws, "minip", "g4")
        bound = _bind("g4", in_bgp)
        assert isinstance(bound, dict), bound
        assert bound["home"] == "bgp"
        assert bound["event_id"] == in_bgp
        assert (bound["workflow"], bound["phase"]) == ("refine", "4")
        assert bound["artifact"] == "bgp/bgp_tests/bgp_verify_error_queue.ivy"

    def test_with_no_id_the_one_home_holding_one_binds(self, ws):
        event_id = _dispatch_row(ws, "bgp", "g4")
        bound = _bind("g4")
        assert isinstance(bound, dict), bound
        assert (bound["home"], bound["event_id"]) == ("bgp", event_id)

    def test_the_search_binds_in_the_plugin_home_too(self, ws):
        event_id = _dispatch_row(ws, "plugin", "g2")
        bound = _bind("g2")
        assert isinstance(bound, dict), bound
        assert (bound["home"], bound["event_id"]) == ("plugin", event_id)

    def test_two_homes_holding_one_bind_nothing(self, ws):
        _dispatch_row(ws, "bgp", "g4")
        _dispatch_row(ws, "minip", "g4")
        reason = _bind("g4")
        assert isinstance(reason, str)
        assert "2 homes" in reason and "bgp" in reason and "minip" in reason

    def test_two_files_owed_in_one_home_bind_nothing_and_are_named(self, ws):
        """The drain takes the oldest, so any pick here would close the wrong file."""
        first = _dispatch_row(ws, "bgp", "g2", artifact="bgp/a.ivy")
        second = _dispatch_row(ws, "bgp", "g2", artifact="bgp/b.ivy")
        reason = _bind("g2")
        assert isinstance(reason, str)
        assert "bgp holds 2 unpaired g2 dispatches" in reason
        assert first in reason and second in reason
        assert _bind("g2", first)["artifact"] == "bgp/a.ivy"

    def test_two_dispatches_of_one_file_bind_the_newest(self, ws):
        _dispatch_row(ws, "bgp", "g2")
        newest = _dispatch_row(ws, "bgp", "g2")
        assert _bind("g2")["event_id"] == newest

    def test_no_home_holding_one_binds_nothing(self, ws):
        reason = _bind("g4")
        assert isinstance(reason, str)
        assert "no home holds an unpaired g4 dispatch" in reason

    def test_another_sessions_id_binds_nothing(self, ws):
        theirs = _dispatch_row(ws, "bgp", "g4", sid="s-peer")
        reason = _bind("g4", theirs)
        assert isinstance(reason, str)
        assert "another session" in reason

    def test_an_id_of_another_gate_binds_nothing(self, ws):
        g2 = _dispatch_row(ws, "bgp", "g2")
        reason = _bind("g4", g2)
        assert isinstance(reason, str)
        assert "g2" in reason

    def test_an_id_no_home_holds_never_falls_back_to_the_search(self, ws):
        _dispatch_row(ws, "bgp", "g4")
        reason = _bind("g4", "0123456789ab")
        assert isinstance(reason, str)
        assert "0123456789ab" in reason

    def test_the_search_does_not_bind_a_paired_dispatch(self, ws):
        _dispatch_row(ws, "bgp", "g4")
        journal = importlib.import_module("lib.workflow_state.journal")
        assert journal.append_journal_event(
            str(_home(ws, "bgp")),
            "gate_verdict",
            {"gate": "g4", "verdict": "sound", "vote": "3-of-3"},
            "refine",
            "4",
            session_id=SID,
        )
        assert isinstance(_bind("g4"), str)

    def test_the_search_does_not_bind_a_dispatch_past_the_drains_window(self, ws):
        old = datetime.now(timezone.utc) - timedelta(hours=3)
        _dispatch_row(ws, "bgp", "g4", ts=old)
        assert isinstance(_bind("g4"), str)

    @pytest.mark.parametrize(
        "text", [b"- {unclosed: [\n", b"- caf\xe9\n"], ids=["yaml", "utf-8"]
    )
    def test_an_unreadable_home_refuses_the_search(self, ws, text):
        """One home holding a dispatch only proves it is the one if every home was read."""
        _dispatch_row(ws, "bgp", "g4")
        journal = _home(ws, "minip") / ".panther-ivy" / "workflow-journal.yaml"
        journal.write_bytes(text)
        reason = _bind("g4")
        assert isinstance(reason, str)
        assert "minip" in reason and "could not be read" in reason

    @pytest.mark.parametrize("place", ["link", "folder"])
    def test_a_journal_that_is_no_file_is_an_unreadable_home(self, ws, place):
        """A link that leads nowhere, or a folder, stands where the journal should."""
        event_id = _dispatch_row(ws, "bgp", "g4")
        journal = _home(ws, "minip") / ".panther-ivy" / "workflow-journal.yaml"
        journal.unlink(missing_ok=True)
        if place == "link":
            journal.symlink_to(ws / "gone.yaml")
        else:
            journal.mkdir()
        assert _bind("g4") == "the journal of minip could not be read"
        assert _bind("g4", "0" * 12) == f"no home holds dispatch {'0' * 12} (unreadable: minip)"
        assert _bind("g4", event_id)["home"] == "bgp"

    def test_the_search_binds_a_g6_dispatch(self, ws):
        event_id = _dispatch_row(ws, "bgp", "g6", artifact=None)
        bound = _bind("g6")
        assert isinstance(bound, dict), bound
        assert bound["event_id"] == event_id


class TestTheOpenerKeepsTheBinding:
    def test_the_first_critic_records_the_binding_and_says_so(self, ws):
        event_id = _dispatch_row(ws, "bgp", "g4")
        out = _open(ws, "g4", event_id)
        value = _tally("g4")
        assert value["dispatch"]["event_id"] == event_id
        assert value["dispatch"]["home"] == "bgp"
        assert value["unbound"] is None
        assert value["entries"] == []
        assert (
            f"[ivy-gate] recorded 1 tally binding (dispatch {event_id} in bgp)"
            in out["systemMessage"]
        ), out["systemMessage"]

    def test_the_later_critics_keep_the_first_binding(self, ws):
        event_id = _dispatch_row(ws, "bgp", "g4")
        _open(ws, "g4", event_id)
        _return(ws, "g4", SOUND, 1, event_id)
        _open(ws, "g4", event_id, n=2)
        value = _tally("g4")
        assert value["dispatch"]["event_id"] == event_id
        assert [e["verdict"] for e in value["entries"]] == ["SOUND"]

    def test_a_critic_of_another_dispatch_starts_that_ones_round(self, ws):
        """The votes on one file never count for the next."""
        first = _dispatch_row(ws, "bgp", "g2", artifact="bgp/a.ivy")
        second = _dispatch_row(ws, "bgp", "g2", artifact="bgp/b.ivy")
        for n in (1, 2):
            _open(ws, "g2", first, n=n)
            _return(ws, "g2", SOUND, n, first)
        out = _open(ws, "g2", second, n=3)
        value = _tally("g2")
        assert value["dispatch"]["event_id"] == second
        assert value["entries"] == []
        assert f"recorded 1 tally binding (dispatch {second} in bgp)" in out["systemMessage"]
        assert "the open G2 round (2 of 3 returned) is dropped" in out["systemMessage"]

    def test_a_dispatch_id_no_home_holds_is_another_dispatch_too(self, ws):
        event_id = _dispatch_row(ws, "bgp", "g2")
        _open(ws, "g2", event_id)
        _return(ws, "g2", SOUND, 1, event_id)
        _open(ws, "g2", "0123456789ab", n=2)
        value = _tally("g2")
        assert value["dispatch"] is None and value["entries"] == []

    def test_a_critic_that_names_no_dispatch_joins_the_bound_round(self, ws):
        event_id = _dispatch_row(ws, "bgp", "g2")
        _open(ws, "g2", event_id)
        _return(ws, "g2", SOUND, 1, event_id)
        _dispatch_row(ws, "minip", "g2")
        _open(ws, "g2", n=2)
        value = _tally("g2")
        assert value["dispatch"]["event_id"] == event_id
        assert [e["verdict"] for e in value["entries"]] == ["SOUND"]

    def test_nothing_bound_is_recorded_with_its_reason(self, ws):
        out = _open(ws, "g4")
        value = _tally("g4")
        assert value["dispatch"] is None
        assert "no home holds an unpaired g4 dispatch" in value["unbound"]
        assert "no dispatch row bound" in out["systemMessage"], out["systemMessage"]

    def test_a_g0_tally_is_opened_unbound_and_journals_its_own_dispatch(self, ws):
        _flag(ws, "minip")
        _open(ws, "g0")
        value = _tally("g0")
        assert value["dispatch"] is None and value["entries"] == []
        assert len(_rows(ws, "minip", "gate_dispatched")) == 1


class TestTheVoteFilesInTheBoundHome:
    """The replay of the bgp reading: the drain runs after the flag was cleared."""

    def test_a_flagless_g4_drain_writes_its_verdict_and_records_in_bgp(self, ws):
        event_id = _dispatch_row(ws, "bgp", "g4")
        lines = _fan_out(ws, "g4", [SOUND, SOUND, SOUND], event_id)

        verdicts = _rows(ws, "bgp", "gate_verdict")
        assert len(verdicts) == 1, lines[-1]
        verdict = verdicts[0]
        assert (verdict["workflow"], verdict["phase"]) == ("refine", "4")
        assert verdict["payload"]["dispatch_event_id"] == event_id
        assert verdict["session_id"] == SID
        state = _home(ws, "bgp") / ".panther-ivy"
        assert len(list((state / "determinations").glob("d-*.yaml"))) == 1
        assert len(list((state / "preserved" / "agent_reply").iterdir())) >= 1
        assert "[ivy-gate] G4 SOUND by 3-of-3" in lines[-1]["systemMessage"]
        assert "recorded determination" in lines[-1]["systemMessage"]

    def test_an_unsound_g2_opens_its_gap_tickets_in_the_bound_home(self, ws):
        event_id = _dispatch_row(
            ws, "bgp", "g2", workflow="build", phase="3", artifact="bgp/bgp_stack/bgp_queue.ivy"
        )
        _fan_out(ws, "g2", [UNSOUND, UNSOUND, SOUND], event_id)
        verdict = _rows(ws, "bgp", "gate_verdict")[0]
        assert (verdict["workflow"], verdict["phase"]) == ("build", "3")
        tickets = list((_home(ws, "bgp") / ".panther-ivy" / "tickets").glob("t-*.yaml"))
        kinds = sorted(yaml.safe_load(t.read_text())["kind"] for t in tickets)
        assert kinds == ["work"]

    def test_a_live_flag_in_another_home_does_not_divert_the_vote(self, ws):
        _flag(ws, "minip")
        event_id = _dispatch_row(ws, "bgp", "g4")
        _fan_out(ws, "g4", [SOUND, SOUND, SOUND], event_id)
        assert len(_rows(ws, "bgp", "gate_verdict")) == 1
        assert _rows(ws, "minip", "gate_verdict") == []
        replies = "preserved/agent_reply"
        assert list((_home(ws, "bgp") / ".panther-ivy" / replies).iterdir())
        assert not (_home(ws, "minip") / ".panther-ivy" / replies).exists()

    def test_an_unreadable_replys_violation_row_files_in_the_bound_home(self, ws):
        event_id = _dispatch_row(ws, "bgp", "g4")
        _fan_out(ws, "g4", [SOUND, "prose, no token", SOUND], event_id)
        errors = _rows(ws, "bgp", "error")
        assert len(errors) == 1
        assert (errors[0]["workflow"], errors[0]["phase"]) == ("refine", "4")

    def test_nothing_bound_writes_nothing_and_every_line_says_why(self, ws):
        _flag(ws, "minip")
        lines = _fan_out(ws, "g4", [SOUND, SOUND, SOUND])
        assert _rows(ws, "minip", "gate_verdict") == []
        assert _rows(ws, "bgp", "gate_verdict") == []
        first, second, third = (line["systemMessage"] for line in lines[3:])
        for early in (first, second):
            assert "reply not preserved (no dispatch row bound:" in early, early
        assert "[ivy-gate] G4 SOUND by 3-of-3" in third
        assert "no record written (no dispatch row bound:" in third, third

    def test_two_homes_holding_one_write_nothing(self, ws):
        _dispatch_row(ws, "bgp", "g4")
        _dispatch_row(ws, "minip", "g4")
        lines = _fan_out(ws, "g4", [SOUND, SOUND, SOUND])
        assert _rows(ws, "bgp", "gate_verdict") == _rows(ws, "minip", "gate_verdict") == []
        assert "2 homes" in lines[-1]["systemMessage"]

    def test_a_foreign_sessions_id_writes_nothing(self, ws):
        theirs = _dispatch_row(ws, "bgp", "g4", sid="s-peer")
        lines = _fan_out(ws, "g4", [SOUND, SOUND, SOUND], theirs)
        assert _rows(ws, "bgp", "gate_verdict") == []
        assert "another session" in lines[-1]["systemMessage"]

    def test_a_g7_vote_files_with_the_diagnosis_it_judged(self, ws):
        """Triage has cleared its flag by the time the vote closes."""
        event_id = _dispatch_row(ws, "bgp", "g7", artifact=None)
        _fan_out(ws, "g7", [SOUND, SOUND, SOUND], event_id)
        (verdict,) = _rows(ws, "bgp", "gate_verdict")
        assert verdict["payload"]["dispatch_event_id"] == event_id

    def test_a_g0_fan_out_still_files_by_the_flag(self, ws):
        _flag(ws, "minip")
        _fan_out(ws, "g0", [SOUND, SOUND, SOUND])
        verdicts = _rows(ws, "minip", "gate_verdict")
        assert len(verdicts) == 1
        assert "dispatch_event_id" not in verdicts[0]["payload"]


class TestTheDiscardReadsTheNewShape:
    def _prompt(self, ws):
        return _run(
            STYLE,
            {"session_id": SID, "hook_event_name": "UserPromptSubmit", "prompt": "next"},
            ws,
        )

    def test_a_short_bound_tally_is_discarded_with_its_count(self, ws):
        event_id = _dispatch_row(ws, "bgp", "g4")
        _open(ws, "g4", event_id)
        _return(ws, "g4", SOUND, 1, event_id)
        out = self._prompt(ws)
        assert "[ivy-gate] G4 fan-out abandoned (1 of 3 returned)" in out["systemMessage"]
        assert _tally("g4") is None

    def test_a_short_tally_in_the_old_list_shape_is_discarded_too(self, ws):
        from lib.side_state import GATE_TALLY, side_state

        side_state({"session_id": SID}).update(
            GATE_TALLY, lambda _: [{"verdict": "SOUND"}], key="g2"
        )
        out = self._prompt(ws)
        assert "[ivy-gate] G2 fan-out abandoned (1 of 3 returned)" in out["systemMessage"]


class TestTheStoreKeepsAnObjectTally:
    def test_an_object_value_round_trips(self, ws):
        from lib.side_state import GATE_TALLY, side_state

        store = side_state({"session_id": SID})
        value = {"dispatch": None, "unbound": "why", "entries": []}
        assert store.update(GATE_TALLY, lambda _: value, key="g4").applied
        assert store.read(GATE_TALLY, "g4") == value
