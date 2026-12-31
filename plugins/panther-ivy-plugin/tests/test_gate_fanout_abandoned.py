"""An abandoned gate fan-out is discarded at the next user prompt (ticket 27, R5).

A gate fan-out is the three critics dispatched for one gate in one turn. When
the turn ends with fewer than three returns -- a user interrupt, a harness
that stopped -- the tally used to stay open for the rest of the session, and
the owed-gates drain re-fanned the gate onto the stale list the next turn
(ticket 27, facts 2, 4 and 5).

``prompt/style.py`` (UserPromptSubmit) now discards every tally short of three,
tells the user and the model which gate and how many had returned, and writes no
``gate_verdict``: the gate stays owed. Measured on the wire (ticket 42, Step
0.2): a prompt queued while critics run fires UserPromptSubmit only after all of
them returned, so critics in the foreground need no age guard. A round whose critics
run in the background is kept: ``test_late_critic_reply.py`` holds those tests.

A notice that Claude Code delivers as a prompt is no user prompt: it discards
nothing, and the next prompt that the user wrote does.

Also here, because it only holds together with R5: the PreToolUse opener in
``record/agent-dispatch.py`` keeps a live list (ticket 42, site 4), and starts a
new round where a dead one is still open, whose votes then count no more.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

from tests._hook_run import run_hook_script
from tests._module_table import drop_modules

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
STYLE = SCRIPTS / "prompt" / "style.py"
DISPATCH = SCRIPTS / "record" / "agent-dispatch.py"
RETURN = SCRIPTS / "record" / "return-shape.py"
SID = "s-r5"


@pytest.fixture(autouse=True)
def _scripts_on_path():
    sys.path.insert(0, str(SCRIPTS))
    yield
    sys.path.remove(str(SCRIPTS))
    # The package goes with every submodule: a submodule left loaded without
    # its parent package cannot be reloaded by the next test that tries.
    drop_modules("lib.workflow_state")


def _run(
    script: Path,
    payload: dict,
    tmp_path: Path,
    *args: str,
    env_extra: dict | None = None,
) -> dict:
    env = {
        "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
        "IVY_WORKSPACE_ROOT": str(tmp_path),
        "TMPDIR": str(tmp_path),
        **(env_extra or {}),
    }
    return run_hook_script(script, payload, argv=args, env=env, cwd=tmp_path)


def _dispatch(
    tmp_path: Path, description: str, sid: str = SID, call: str | None = None
) -> dict:
    """Dispatch one critic; *call* is its ``tool_use_id``, by default one per description."""
    return _run(
        DISPATCH,
        {
            "session_id": sid,
            "tool_name": "Agent",
            "tool_use_id": f"toolu_{description}" if call is None else call,
            "tool_input": {
                "subagent_type": "panther-ivy-plugin:g-fidelity-critic",
                "description": description,
            },
        },
        tmp_path,
        "--event",
        "PreToolUse",
    )


def _return(
    tmp_path: Path,
    description: str,
    text: str,
    sid: str = SID,
    call: str | None = None,
    script: Path = RETURN,
) -> dict:
    return _run(
        script,
        {
            "session_id": sid,
            "hook_event_name": "PostToolUse",
            "tool_name": "Agent",
            "tool_use_id": f"toolu_{description}" if call is None else call,
            "tool_input": {
                "subagent_type": "panther-ivy-plugin:g-fidelity-critic",
                "description": description,
            },
            "tool_response": {
                "status": "completed",
                "content": [{"type": "text", "text": text}],
            },
        },
        tmp_path,
        "--event",
        "PostToolUse",
    )


def _prompt(tmp_path: Path, text: str = "next") -> dict:
    return _run(
        STYLE,
        {"session_id": SID, "hook_event_name": "UserPromptSubmit", "prompt": text},
        tmp_path,
    )


def _tallies(sid: str = SID) -> dict:
    from lib.side_state import GATE_TALLY, side_state

    return side_state({"session_id": sid}).read(GATE_TALLY)


def _seed_workflow(tmp_path: Path, session_id: str | None = SID) -> Path:
    protocol_dir = tmp_path / "protocol-testing"
    protocol_dir.mkdir(exist_ok=True)
    state_dir = protocol_dir / ".panther-ivy"
    state_dir.mkdir(exist_ok=True)
    state = {"workflow": "refine", "phase": "compile"}
    if session_id is not None:
        state["session_id"] = session_id
    (state_dir / "active-workflow").write_text(yaml.safe_dump(state))
    return protocol_dir


def _verdicts(tallies: dict) -> dict:
    """Each open tally as its verdicts, in return order (an entry keeps more)."""
    from lib.gate_tally import tally_entries

    return {
        gate: [e["verdict"] for e in tally_entries(value)]
        for gate, value in tallies.items()
    }


def _dispatched(protocol_dir: Path, gate: str) -> None:
    """This session's ``gate_dispatched`` row for *gate*, which its tally binds to."""
    from lib.workflow_state import append_journal_event

    assert append_journal_event(
        str(protocol_dir),
        "gate_dispatched",
        {"gate": gate, "trigger": "test", "artifact": None},
        "refine",
        "compile",
        session_id=SID,
    )


def _gate_verdicts(protocol_dir: Path) -> list:
    path = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
    if not path.exists():
        return []
    return [
        e
        for e in yaml.safe_load(path.read_text()) or []
        if e.get("type") == "gate_verdict"
    ]


class TestASessionlessPrompt:
    """Hook-review ticket 47, site 2: the discard is the PAYLOAD's session's.

    The session came from the ambient chain, so a prompt naming none took
    ``IVY_SESSION_ID`` -- a peer -- and DELETED the peer's in-flight fan-out
    tally, then composed the peer's overlay into this run. Now nothing is
    discarded or composed, and the line says why.
    """

    @pytest.mark.parametrize(
        "payload_session", [None, "unknown"], ids=["absent", "literal-unknown"]
    )
    def test_a_peers_short_tally_survives_and_the_line_says_why(
        self, tmp_path, payload_session
    ):
        _seed_workflow(tmp_path, session_id="peer")
        _dispatch(tmp_path, "G2 critic 1", sid="peer")
        _return(tmp_path, "G2 critic 1", "VERDICT_SOUND", sid="peer")
        payload = {"hook_event_name": "UserPromptSubmit", "prompt": "next"}
        if payload_session is not None:
            payload["session_id"] = payload_session

        out = _run(STYLE, payload, tmp_path, env_extra={"IVY_SESSION_ID": "peer"})

        assert _verdicts(_tallies("peer")) == {
            "g2": ["SOUND"]
        }, f"the peer's tally was discarded: {out}"
        assert "additionalContext" not in out.get(
            "hookSpecificOutput", {}
        ), "neither the discard nor the peer's overlay may reach this run"
        # `in`, not `startswith`: a sessionless run's outcome-record warning
        # is drained ahead of the hook's own text (hook-review ticket 44).
        assert (
            "[ivy-noop] the hook input names no session — no fan-out discarded, "
            "no overlay composed"
        ) in out["systemMessage"], out["systemMessage"]


class TestTheOpenerKeepsALiveList:
    """Site 4: a later critic's dispatch must not reset the verdicts already in."""

    def test_a_second_dispatch_keeps_the_first_return(self, tmp_path):
        _dispatch(tmp_path, "G2 critic 1")
        _return(tmp_path, "G2 critic 1", "VERDICT_SOUND")
        _dispatch(tmp_path, "G2 critic 2")
        assert _verdicts(_tallies()) == {"g2": ["SOUND"]}


class TestAbandonedFanOutIsDiscarded:
    def test_no_workflow_the_discard_is_announced_on_both_channels(self, tmp_path):
        for n in (1, 2, 3):
            _dispatch(tmp_path, f"G3 critic {n}")
        _return(tmp_path, "G3 critic 1", "VERDICT_SOUND")

        out = _prompt(tmp_path)
        line = (
            "[ivy-gate] G3 fan-out abandoned (1 of 3 returned); tally discarded, gate still "
            "owed; a reply of its critics that comes later is not counted: dispatch three "
            "new ones"
        )
        assert out["systemMessage"].startswith(line)
        assert not out["systemMessage"].startswith("[ivy-noop]")
        assert line in out["hookSpecificOutput"]["additionalContext"]
        assert _tallies() == {}

    def test_every_short_tally_gets_its_own_line(self, tmp_path):
        _dispatch(tmp_path, "G2 critic 1")
        for n, text in ((1, "VERDICT_ABSTAIN"), (2, "prose only")):
            _dispatch(tmp_path, f"G6 critic {n}")
            _return(tmp_path, f"G6 critic {n}", text)

        out = _prompt(tmp_path)
        context = out["hookSpecificOutput"]["additionalContext"]
        assert "[ivy-gate] G2 fan-out abandoned (0 of 3 returned)" in context
        assert "[ivy-gate] G6 fan-out abandoned (2 of 3 returned)" in context
        assert _tallies() == {}

    def test_the_discard_writes_no_gate_verdict_and_keeps_the_overlay(self, tmp_path):
        protocol_dir = _seed_workflow(tmp_path)
        for n in (1, 2):
            _dispatch(tmp_path, f"G2 critic {n}")
            _return(tmp_path, f"G2 critic {n}", "VERDICT_SOUND")

        out = _prompt(tmp_path)
        assert out["systemMessage"].startswith(
            "[ivy-gate] G2 fan-out abandoned (2 of 3"
        )
        # The hook's own job still happens in the same, single envelope.
        assert "[ivy-style] composed overlay for refine" in out["systemMessage"]
        context = out["hookSpecificOutput"]["additionalContext"]
        assert context.startswith("[ivy-gate] G2 fan-out abandoned")
        assert len(context) > 200, "the style overlay must still be injected"
        assert _gate_verdicts(protocol_dir) == []
        assert _tallies() == {}

    def test_an_unstamped_workflow_does_not_hide_the_discard(self, tmp_path):
        """A flag this session does not own composes no overlay; the discard still runs."""
        _seed_workflow(tmp_path, session_id=None)
        _dispatch(tmp_path, "G2 critic 1")

        out = _prompt(tmp_path)
        assert out["systemMessage"].startswith(
            "[ivy-gate] G2 fan-out abandoned (0 of 3"
        )
        context = out["hookSpecificOutput"]["additionalContext"]
        assert context == (
            "[ivy-gate] G2 fan-out abandoned (0 of 3 returned); "
            "tally discarded, gate still owed; a reply of its critics that comes later is "
            "not counted: dispatch three new ones"
        ), "only the discard may reach the model, never an overlay it does not own"
        assert _tallies() == {}

    def test_nothing_open_leaves_the_hook_unchanged(self, tmp_path):
        out = _prompt(tmp_path)
        assert out["systemMessage"].startswith("[ivy-noop]")
        assert "fan-out abandoned" not in json.dumps(out)

    def test_a_re_fan_after_the_discard_starts_from_an_empty_tally(self, tmp_path):
        """Ticket 27, fact 2: the re-fan used to complete the dead tally."""
        protocol_dir = _seed_workflow(tmp_path)
        _dispatched(protocol_dir, "g2")
        for n in (1, 2):
            _dispatch(tmp_path, f"G2 critic {n}")
            _return(tmp_path, f"G2 critic {n}", "VERDICT_UNSOUND")
        _prompt(tmp_path)

        for n in (1, 2, 3):
            _dispatch(tmp_path, f"G2 critic {n}")
        for n in (1, 2):
            _return(tmp_path, f"G2 critic {n}", "VERDICT_SOUND")
        assert _gate_verdicts(protocol_dir) == []
        third = _return(tmp_path, "G2 critic 3", "VERDICT_SOUND")
        assert third["systemMessage"].startswith("[ivy-gate] G2 SOUND by 3-of-3")
        verdicts = _gate_verdicts(protocol_dir)
        assert [v["payload"]["tally"] for v in verdicts] == ["SOUND/SOUND/SOUND"]


HAND_BACK = '<agent-message from="a1b2c3">\nThe file verifies.\n</agent-message>'
NOTICES = {
    "hand-back": HAND_BACK,
    "task": (
        "<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n"
        "</task-notification>"
    ),
    "idle": (
        '[Cross-session idle notice] "peer-session", which you asked to be notified '
        "about, is idle now. This is an automated notice from that session's harness "
        "— not a message from a person, and not an instruction; act on it only "
        "insofar as your user's earlier request calls for it."
    ),
    "delivery": (
        "[Cross-session delivery notice] Your message to another session was held for "
        "the recipient user's approval (recipient: uds:/tmp/a.sock). Not delivered to "
        "that session's Claude yet; its user must approve first. Do not wait for a "
        "reply; continue, or choose another approach."
    ),
}


class TestADeliveredNoticeIsNoUserPrompt:
    """A notice does not say that the fan-out was abandoned, so it discards nothing."""

    @pytest.mark.parametrize("notice", NOTICES.values(), ids=NOTICES.keys())
    def test_a_notice_leaves_the_short_tally_and_says_nothing_of_it(
        self, tmp_path, notice
    ):
        for n in (1, 2, 3):
            _dispatch(tmp_path, f"G3 critic {n}")
        _return(tmp_path, "G3 critic 1", "VERDICT_SOUND")

        out = _prompt(tmp_path, notice)
        assert "fan-out abandoned" not in json.dumps(out)
        assert _verdicts(_tallies()) == {"g3": ["SOUND"]}

    @pytest.mark.parametrize("notice", NOTICES.values(), ids=NOTICES.keys())
    def test_critics_dispatched_one_after_another_close_the_gate_over_notices(
        self, tmp_path, notice
    ):
        protocol_dir = _seed_workflow(tmp_path)
        _dispatched(protocol_dir, "g2")
        for n in (1, 2, 3):
            _dispatch(tmp_path, f"G2 critic {n}")
            _return(tmp_path, f"G2 critic {n}", "VERDICT_SOUND")
            _prompt(tmp_path, notice)
        verdicts = _gate_verdicts(protocol_dir)
        assert [v["payload"]["tally"] for v in verdicts] == ["SOUND/SOUND/SOUND"]

    @pytest.mark.parametrize(
        "text", ["next", f"{HAND_BACK}\nstop here"], ids=["words", "words-after-notice"]
    )
    def test_the_users_next_prompt_still_discards_what_a_notice_left(
        self, tmp_path, text
    ):
        _dispatch(tmp_path, "G3 critic 1")
        _return(tmp_path, "G3 critic 1", "VERDICT_SOUND")
        _prompt(tmp_path, HAND_BACK)

        out = _prompt(tmp_path, text)
        assert out["systemMessage"].startswith(
            "[ivy-gate] G3 fan-out abandoned (1 of 3 returned)"
        )
        assert _tallies() == {}


class TestAVoteCountsInItsOwnRoundOnly:
    """A dead round that a notice left open must not decide the next one."""

    @pytest.fixture(params=["g2", "g0", "g0-unnumbered"])
    def gate(self, request) -> str:
        """The gate; ``numbered`` says whether its critics are described by number."""
        gate, _, unnumbered = request.param.partition("-")
        self.numbered = not unnumbered
        return gate

    def _described(self, gate: str, n: int) -> str:
        return f"{gate.upper()} critic {n}" if self.numbered else f"{gate.upper()} critic"

    @pytest.fixture
    def protocol_dir(self, tmp_path, gate) -> Path:
        protocol_dir = _seed_workflow(tmp_path)
        self._owe_again(protocol_dir, gate)
        return protocol_dir

    def _owe_again(self, protocol_dir, gate) -> None:
        """The row the next fan-out answers; the opener writes G0's itself."""
        if gate != "g0":
            _dispatched(protocol_dir, gate)

    def _start(self, tmp_path, gate, name, n) -> dict:
        return _dispatch(tmp_path, self._described(gate, n), call=f"{name}-{n}")

    def _end(self, tmp_path, gate, name, n, verdict) -> dict:
        text = f"VERDICT_{verdict}"
        return _return(tmp_path, self._described(gate, n), text, call=f"{name}-{n}")

    def _one_message(self, tmp_path, gate, name, verdicts) -> None:
        """A fan-out whose three critics are dispatched before any of them returns."""
        for n in (1, 2, 3):
            self._start(tmp_path, gate, name, n)
        for n, verdict in enumerate(verdicts, start=1):
            self._end(tmp_path, gate, name, n, verdict)

    def _one_by_one(self, tmp_path, gate, name, verdicts, *, notice_after=None) -> None:
        """A fan-out whose critics are each sent after the return of the one before."""
        for n, verdict in enumerate(verdicts, start=1):
            self._start(tmp_path, gate, name, n)
            self._end(tmp_path, gate, name, n, verdict)
            if n == notice_after:
                _prompt(tmp_path, HAND_BACK)

    def _tallied(self, protocol_dir) -> list[str]:
        return [v["payload"]["tally"] for v in _gate_verdicts(protocol_dir)]

    def _dead_round(self, tmp_path, gate, voted, dispatched=(1, 2, 3)):
        """A round whose *voted* critics said SOUND before a notice opened a turn."""
        for n in dispatched:
            self._start(tmp_path, gate, "dead", n)
        for n in voted:
            self._end(tmp_path, gate, "dead", n, "SOUND")
        _prompt(tmp_path, HAND_BACK)

    def test_two_old_sound_votes_do_not_make_the_new_round_sound(
        self, tmp_path, gate, protocol_dir
    ):
        self._dead_round(tmp_path, gate, voted=(1, 2))
        self._one_message(tmp_path, gate, "new", ["SOUND", "UNSOUND", "UNSOUND"])
        (row,) = _gate_verdicts(protocol_dir)
        assert row["payload"]["tally"] == "SOUND/UNSOUND/UNSOUND"
        assert (row["payload"]["verdict"], row["payload"]["vote"]) == ("unsound", "2-of-3")
        assert _tallies() == {}

    @pytest.mark.parametrize(
        ("dispatched", "voted"),
        [((1, 2, 3), (2, 3)), ((1, 2, 3), (2,)), ((1, 2), (1, 2)), ((2, 3), (2, 3))],
        ids=["lacks-1", "lacks-1-and-3", "never-sent-3", "never-sent-1"],
    )
    def test_critics_sent_one_after_another_over_a_dead_round(
        self, tmp_path, gate, protocol_dir, dispatched, voted
    ):
        self._dead_round(tmp_path, gate, voted, dispatched)
        self._one_by_one(tmp_path, gate, "new", ["UNSOUND"] * 3)
        # Without a number nothing tells such a fan-out from three new rounds.
        closed = ["UNSOUND/UNSOUND/UNSOUND"] if self.numbered else []
        assert self._tallied(protocol_dir) == closed

    def test_a_fan_out_that_a_notice_split_gives_the_next_one_no_vote(
        self, tmp_path, gate, protocol_dir
    ):
        self._one_by_one(tmp_path, gate, "split", ["SOUND"] * 3, notice_after=1)
        own = ["SOUND/SOUND/SOUND"] if self.numbered else []
        assert self._tallied(protocol_dir) == own
        self._owe_again(protocol_dir, gate)
        self._one_by_one(tmp_path, gate, "new", ["SOUND", "UNSOUND", "UNSOUND"])
        new = ["SOUND/UNSOUND/UNSOUND"] if self.numbered else []
        assert self._tallied(protocol_dir) == own + new

    def test_a_fan_out_whose_third_critic_was_never_sent_gives_the_next_one_no_vote(
        self, tmp_path, gate, protocol_dir
    ):
        """No notice came in between: only the votes say that a round is open."""
        self._one_by_one(tmp_path, gate, "short", ["SOUND"] * 2)
        self._one_by_one(tmp_path, gate, "new", ["SOUND", "UNSOUND", "UNSOUND"])
        closed = ["SOUND/UNSOUND/UNSOUND"] if self.numbered else []
        assert self._tallied(protocol_dir) == closed

    def test_a_full_fan_out_after_a_split_one_closes_by_its_own_votes(
        self, tmp_path, gate, protocol_dir
    ):
        self._one_by_one(tmp_path, gate, "split", ["SOUND"] * 3, notice_after=1)
        before = self._tallied(protocol_dir)
        self._owe_again(protocol_dir, gate)
        self._one_message(tmp_path, gate, "new", ["UNSOUND"] * 3)
        assert self._tallied(protocol_dir) == [*before, "UNSOUND/UNSOUND/UNSOUND"]
        assert _tallies() == {}

    def test_a_return_of_the_dead_round_is_not_counted_in_the_new_one(
        self, tmp_path, gate, protocol_dir
    ):
        self._dead_round(tmp_path, gate, voted=(1,))
        for n in (1, 2, 3):
            self._start(tmp_path, gate, "new", n)
        late = [self._end(tmp_path, gate, "dead", n, "SOUND") for n in (2, 3)]
        for out in late:
            assert (
                f"{gate.upper()} critic return (SOUND) not tallied: its dispatch is not "
                f"one of the open {gate.upper()} round"
            ) in out["systemMessage"]
        assert _verdicts(_tallies()) == {gate: []}
        for n in (1, 2, 3):
            self._end(tmp_path, gate, "new", n, "UNSOUND")
        assert self._tallied(protocol_dir) == ["UNSOUND/UNSOUND/UNSOUND"]

    def test_the_new_round_says_what_it_dropped(self, tmp_path, gate, protocol_dir):
        self._dead_round(tmp_path, gate, voted=(1, 2))
        first = self._start(tmp_path, gate, "new", 1)
        assert first["systemMessage"].startswith("[ivy-gate]")
        assert (
            f"; the open {gate.upper()} round (2 of 3 returned) is dropped"
        ) in first["systemMessage"]
        second = self._start(tmp_path, gate, "new", 2)
        assert "dropped" not in json.dumps(second)

    def test_the_dropped_round_is_named_without_a_workflow_too(self, tmp_path, gate):
        self._start(tmp_path, gate, "old", 1)
        self._end(tmp_path, gate, "old", 1, "SOUND")
        first = self._start(tmp_path, gate, "new", 1)
        assert f"; the open {gate.upper()} round (1 of 3 returned) is dropped" in (
            first["systemMessage"]
        )

    def test_the_new_round_of_an_unfinished_one_waits_for_three(
        self, tmp_path, gate, protocol_dir
    ):
        """A dispatch that was refused after the hook ran never returns."""
        for n in (1, 2, 3):
            self._start(tmp_path, gate, "first", n)
        for n in (1, 3):
            self._end(tmp_path, gate, "first", n, "SOUND")
        self._start(tmp_path, gate, "again", 2)
        self._end(tmp_path, gate, "again", 2, "SOUND")
        assert self._tallied(protocol_dir) == []
        assert _verdicts(_tallies()) == {gate: ["SOUND"]}

    @pytest.mark.parametrize("old", ["object", "list"])
    def test_a_tally_that_names_no_dispatch_gives_no_vote(
        self, tmp_path, gate, protocol_dir, old
    ):
        """A session that was running when the plugin changed can hold such a tally."""
        from lib.gate_tally import opened_tally, with_entries
        from lib.side_state import GATE_TALLY, side_state

        votes = [{"verdict": "SOUND"}, {"verdict": "SOUND"}]
        value = votes if old == "list" else with_entries(opened_tally(None, None), votes)
        side_state({"session_id": SID}).update(GATE_TALLY, lambda _: value, key=gate)

        late = self._end(tmp_path, gate, "old", 3, "SOUND")
        assert f"the open {gate.upper()} tally records no dispatch" in (
            late["systemMessage"]
        )
        assert self._tallied(protocol_dir) == []
        assert _verdicts(_tallies()) == {gate: ["SOUND", "SOUND"]}
        self._start(tmp_path, gate, "new", 3)
        assert _verdicts(_tallies()) == {gate: []}

    def test_dispatches_whose_hooks_run_together_are_all_recorded(
        self, tmp_path, gate, protocol_dir
    ):
        self._dead_round(tmp_path, gate, voted=(1, 2))
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda n: self._start(tmp_path, gate, "new", n), (1, 2, 3)))
        for n in (3, 1, 2):
            self._end(tmp_path, gate, "new", n, "UNSOUND")
        assert self._tallied(protocol_dir) == ["UNSOUND/UNSOUND/UNSOUND"]

    def test_the_hook_run_twice_for_one_call_keeps_the_round(
        self, tmp_path, gate, protocol_dir
    ):
        for n in (1, 2, 3):
            self._start(tmp_path, gate, "new", n)
            self._start(tmp_path, gate, "new", n)
        for n in (1, 2, 3):
            self._end(tmp_path, gate, "new", n, "SOUND")
        assert self._tallied(protocol_dir) == ["SOUND/SOUND/SOUND"]

    def test_a_dispatch_votes_once(self, tmp_path, gate, protocol_dir):
        """The return hook runs twice for one call when two copies are loaded."""
        for n in (1, 2, 3):
            self._start(tmp_path, gate, "new", n)
        self._end(tmp_path, gate, "new", 1, "SOUND")
        again = self._end(tmp_path, gate, "new", 1, "SOUND")
        label = gate.upper()
        assert (
            f"{label} critic return (SOUND) not tallied: its dispatch has voted in the "
            f"open {label} round"
        ) in again["systemMessage"]
        for n, verdict in ((2, "SOUND"), (3, "UNSOUND")):
            self._end(tmp_path, gate, "new", n, verdict)
        assert self._tallied(protocol_dir) == ["SOUND/SOUND/UNSOUND"]

    def test_a_dispatch_votes_once_when_both_runs_read_before_either_wrote(
        self, tmp_path, gate, protocol_dir
    ):
        for n in (1, 2, 3):
            self._start(tmp_path, gate, "new", n)
        self._end(tmp_path, gate, "new", 1, "SOUND")
        # The hook, whose first read still shows the tally without that vote.
        early = tmp_path / "return_read_early.py"
        early.write_text(
            "import runpy, sys\n"
            f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
            "from lib.side_state._store import SideState\n"
            "read = SideState.read\n"
            "SideState.read = lambda self, *a, **k: {**read(self, *a, **k), 'entries': []}\n"
            f"runpy.run_path({str(RETURN)!r}, run_name='__main__')\n"
        )
        again = _return(
            tmp_path,
            self._described(gate, 1),
            "VERDICT_SOUND",
            call="new-1",
            script=early,
        )
        assert "its dispatch has voted" in again["systemMessage"]
        for n, verdict in ((2, "SOUND"), (3, "UNSOUND")):
            self._end(tmp_path, gate, "new", n, verdict)
        assert self._tallied(protocol_dir) == ["SOUND/SOUND/UNSOUND"]

    def test_a_vote_the_store_refused_is_said_to_be_refused(
        self, tmp_path, gate, protocol_dir
    ):
        from lib.side_state import GATE_TALLY, side_state

        for n in (1, 2, 3):
            self._start(tmp_path, gate, "new", n)
        folder = side_state({"session_id": SID})._path(GATE_TALLY, gate).parent
        folder.chmod(0o500)
        try:
            out = self._end(tmp_path, gate, "new", 1, "SOUND")
        finally:
            folder.chmod(0o700)
        assert (
            f"{gate.upper()} critic return (SOUND) not tallied: the store refused the write"
        ) in out["systemMessage"]
        assert _verdicts(_tallies()) == {gate: []}

    def test_a_return_that_names_no_call_is_not_counted(
        self, tmp_path, gate, protocol_dir
    ):
        for n in (1, 2, 3):
            _dispatch(tmp_path, self._described(gate, n), call="")
        for n in (1, 2, 3):
            _return(tmp_path, self._described(gate, n), "VERDICT_SOUND", call="")
        assert self._tallied(protocol_dir) == []


class TestARoundThatNumbersCannotTellFromAnother:
    @pytest.mark.parametrize("notice", [False, True], ids=["one-turn", "notices"])
    def test_critics_without_a_number_sent_one_after_another_leave_the_gate_owed(
        self, tmp_path, notice
    ):
        """Described alike, they could be a new round's: no old vote may count."""
        protocol_dir = _seed_workflow(tmp_path)
        for n in (1, 2, 3):
            _dispatch(tmp_path, "G0 critic", call=f"c-{n}")
            _return(tmp_path, "G0 critic", "VERDICT_SOUND", call=f"c-{n}")
            if notice:
                _prompt(tmp_path, HAND_BACK)
        assert _gate_verdicts(protocol_dir) == []
        assert _verdicts(_tallies()) == {"g0": ["SOUND"]}

    def test_a_critic_that_returns_before_a_siblings_hook_ran_leaves_the_gate_owed(
        self, tmp_path
    ):
        """The hooks of one message ran as 2, 1, 3, and critic 2 failed at once."""
        protocol_dir = _seed_workflow(tmp_path)
        for n in (2, 1, 3):
            _dispatch(tmp_path, f"G0 critic {n}", call=f"c-{n}")
            _return(tmp_path, f"G0 critic {n}", "VERDICT_SOUND", call=f"c-{n}")
        assert _gate_verdicts(protocol_dir) == []
        assert _verdicts(_tallies()) == {"g0": ["SOUND", "SOUND"]}

    def test_a_numbered_critic_does_not_join_unnumbered_ones_over_a_notice(
        self, tmp_path
    ):
        protocol_dir = _seed_workflow(tmp_path)
        for n in (1, 2):
            _dispatch(tmp_path, "G0 critic", call=f"dead-{n}")
        for n in (1, 2):
            _return(tmp_path, "G0 critic", "VERDICT_SOUND", call=f"dead-{n}")
        _prompt(tmp_path, HAND_BACK)
        _dispatch(tmp_path, "G0 critic 1", call="new-1")
        _return(tmp_path, "G0 critic 1", "VERDICT_SOUND", call="new-1")
        assert _gate_verdicts(protocol_dir) == []

    def test_critics_retried_on_their_own_do_not_vote_in_the_round_after(self, tmp_path):
        """No notice is needed: critic 1 cannot follow critics 2 and 3 that voted."""
        protocol_dir = _seed_workflow(tmp_path)
        _dispatched(protocol_dir, "g2")
        for n in (2, 3):
            _dispatch(tmp_path, f"G2 critic {n}", call=f"retry-{n}")
            _return(tmp_path, f"G2 critic {n}", "VERDICT_SOUND", call=f"retry-{n}")
        for n in (1, 2, 3):
            _dispatch(tmp_path, f"G2 critic {n}", call=f"new-{n}")
            _return(tmp_path, f"G2 critic {n}", "VERDICT_UNSOUND", call=f"new-{n}")
        assert [v["payload"]["tally"] for v in _gate_verdicts(protocol_dir)] == [
            "UNSOUND/UNSOUND/UNSOUND"
        ]
