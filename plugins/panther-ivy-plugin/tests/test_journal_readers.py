"""Each journal reader passes over a row it cannot read, and reads the rows beside it.

A journal that was edited by hand can hold a row that is no mapping, or one whose payload is
none. ``schema.readable_rows`` is the one rule for both. Each reader here runs as Claude Code
or a person runs it, on a journal with such a row as its oldest and its newest, and answers as
it does without them. A row with an empty payload can be read and says nothing: a reader of the
newest row of a type passes over it.
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from tests._hook_run import plugin_python, run_hook_script

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from lib.workflow_state import journal as journal_lib  # noqa: E402
from lib.workflow_state.schema import dump_entries, load_entries, readable_rows  # noqa: E402

SID = "s-readers"
NOW = datetime.now(timezone.utc)


def _ts(minutes_ago: int) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).isoformat()


def _row(kind: str, minutes_ago: int, payload: object, event_id: str) -> dict:
    return {
        "ts": _ts(minutes_ago),
        "type": kind,
        "workflow": "refine",
        "phase": "3",
        "payload": payload,
        "event_id": event_id,
        "session_id": SID,
    }


def _state(ws: Path) -> Path:
    return ws / "protocol-testing" / "bgp" / ".panther-ivy"


def _journal(ws: Path) -> Path:
    return _state(ws) / "workflow-journal.yaml"


def _env(ws: Path) -> dict[str, str]:
    return {
        "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
        "IVY_WORKSPACE_ROOT": str(ws),
        "IVY_OBSERVABILITY_DIR": str(ws / "obs"),
        "TMPDIR": str(ws),
    }


def _hook(ws: Path, script: str, payload: dict, *argv: str) -> dict:
    payload = {"session_id": SID, "cwd": str(ws), **payload}
    return run_hook_script(SCRIPTS / script, payload, argv=argv, env=_env(ws), cwd=ws)


def _script(ws: Path, name: str, *argv: str) -> str:
    env = {**os.environ, **_env(ws), "CLAUDE_CODE_SESSION_ID": SID}
    done = subprocess.run(
        [plugin_python(), str(PLUGIN_ROOT / "scripts" / name), *argv],
        capture_output=True, text=True, env=env, cwd=ws, timeout=20, check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout + done.stderr


def _dispatch(ws: Path, agent: str, description: str) -> dict:
    call = {
        "tool_name": "Agent",
        "tool_input": {
            "subagent_type": f"panther-ivy-plugin:{agent}",
            "description": description,
            "prompt": "<prompt>",
        },
    }
    return _hook(ws, "record/agent-dispatch.py", call, "--event", "PreToolUse")


# --- the readers: the rows each reads, the damaged row's type, and what it answers ----


def _overlay(ws: Path) -> object:
    said = _hook(ws, "prompt/style.py", {"prompt": "go on"})
    context = said["hookSpecificOutput"]["additionalContext"]
    assert "ivy-builder-agent violated" in context, said
    return said


def _project_md(ws: Path) -> object:
    _script(ws, "render-project-md.py", "--protocol-dir", str(_state(ws).parent))
    (written,) = (ws / "protocol-testing" / "bgp").rglob("PROJECT.md")
    text = written.read_text()
    assert "eeeeeeeeeee5" in text, "the newest row that can be read is the last event"
    return text


def _action_after_a_plan(ws: Path) -> object:
    folder = ws / "obs" / "sessions" / SID
    folder.mkdir(parents=True)
    (folder / "plan-approved-watermark.json").write_text(json.dumps({"ts": _ts(30)}))
    call = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(_state(ws).parent / "x.ivy")},
        "tool_response": {"output": "ok"},
    }
    said = _hook(ws, "posttooluse/gates/run-gate.py", call, "--id", "g0b")
    assert "plan_file=/plans/ours.md" in said["hookSpecificOutput"]["additionalContext"], said
    return said, load_entries(_journal(ws))[-1]["payload"]


def _g0_critic(ws: Path) -> object:
    said = _dispatch(ws, "g-fidelity-critic", "G0 critic 1")
    row = load_entries(_journal(ws))[-1]
    assert (row["type"], row["payload"]["artifact"]) == ("gate_dispatched", "/plans/ours.md")
    return said


def _specialist_while_a_gate_is_owed(ws: Path) -> object:
    said = _dispatch(ws, "ivy-builder-agent", "build it")
    assert "g2 owed" in said["hookSpecificOutput"]["permissionDecisionReason"], said
    return said


def _owed_gates_script(ws: Path) -> object:
    printed = _script(ws, "owed-gates.py", "bgp")
    assert '"gate": "g2"' in printed, printed
    return printed


_VIOLATION = {
    "pattern": "return_shape_violation",
    "agent": "ivy-builder-agent",
    "contract_section": "6.1",
    "violations": ["no verdict"],
}
_PLAN = [_row("plan_approved", 30, {"plan_file": "/plans/ours.md"}, "aaaaaaaaaaa1")]
_OWED = [_row("gate_dispatched", 20, {"gate": "g2", "artifact": "bgp/a.ivy"}, "aaaaaaaaaaa2")]
_WORK = [
    _row("verify_result", 9, {"status": "FAIL", "isolate": "this", "reason": "cex"}, "eeeeeeeeeee1"),
    _row("iut_result", 8, {"verdict": "IUT_CRASH", "iut": "frr"}, "eeeeeeeeeee2"),
    _row("progress", 7, {"kind": "agent_dispatch_start", "agent": "ivy-builder-agent"}, "eeeeeeeeeee3"),
    _row("error", 6, _VIOLATION, "eeeeeeeeeee4"),
    _row("progress", 5, {"kind": "note"}, "eeeeeeeeeee5"),
]
_READERS = [
    pytest.param(_overlay, _WORK, "error", id="the overlay's violations"),
    pytest.param(_overlay, _WORK, "progress", id="the overlay's active agent"),
    pytest.param(_project_md, _WORK, "verify_result", id="PROJECT.md's verdict"),
    pytest.param(_project_md, _WORK, "progress", id="PROJECT.md's decisions"),
    pytest.param(_action_after_a_plan, _PLAN, "plan_approved", id="G0b's plan"),
    pytest.param(_action_after_a_plan, _PLAN, "gate_verdict", id="G0b's vote"),
    pytest.param(_g0_critic, _PLAN, "plan_approved", id="G0's plan"),
    pytest.param(_specialist_while_a_gate_is_owed, _OWED, "gate_verdict", id="the owed-gate stop"),
    pytest.param(_owed_gates_script, _OWED, "gate_dispatched", id="owed-gates.py"),
]

_SHAPES = {
    "a text row": lambda _: "bare text",
    "a null row": lambda _: None,
    "a list row": lambda _: ["a", "list"],
    "a text payload": lambda kind: _row(kind, 1, "text", "dddddddddddd"),
    "a list payload": lambda kind: _row(kind, 1, ["a", "list"], "dddddddddddd"),
}


def _answer(ws: Path, reader, rows: list) -> str:
    """What the reader answers on these rows, without its times, its folder and digests of it."""
    _state(ws).mkdir(parents=True)
    flag = {"workflow": "refine", "phase": "3", "started": _ts(60), "session_id": SID}
    (_state(ws) / "active-workflow").write_text(yaml.safe_dump(flag | {"last_activity": _ts(0)}))
    dump_entries(_journal(ws), rows)
    text = repr(reader(ws)).replace(str(ws), "<ws>")
    assert load_entries(_journal(ws))[: len(rows)] == rows, "a reader changed the journal's rows"
    text = re.sub(r"sha256:[0-9a-f]+", "<digest>", text)
    return re.sub(r"\d{4}-\d\d-\d\d[T ][\d:.]+(\+00:00|Z)?", "<time>", text)


@pytest.mark.parametrize("shape", _SHAPES)
@pytest.mark.parametrize("reader, rows, kind", _READERS)
def test_a_reader_answers_as_if_the_damaged_row_were_not_there(tmp_path, reader, rows, kind, shape):
    damaged = _SHAPES[shape](kind)
    whole = _answer(tmp_path / "whole", reader, rows)
    assert _answer(tmp_path / "beside", reader, [damaged, *rows, damaged]) == whole


@pytest.mark.parametrize("reader, rows, kind", _READERS)
def test_a_null_payload_is_an_empty_one(tmp_path, reader, rows, kind):
    """The row is there, as a row with an empty payload is, and it stops no reader."""
    null, empty = (_row("progress", 0, payload, "eeeeeeeeeee5") for payload in (None, {}))
    given = _answer(tmp_path / "null", reader, [null, *rows, null])
    assert given == _answer(tmp_path / "empty", reader, [empty, *rows, empty])


def _summary(ws: Path) -> object:
    """The outcome of the session's run in its summary."""
    _hook(ws, "render/summary/main.py", {"hook_event_name": "SessionEnd", "reason": "other"})
    (written,) = (ws / "obs").rglob("*summary*.md")
    text = written.read_text()
    assert "completed" in text, text
    return text


_ENDED = [_row("workflow_ended", 4, {"outcome": "completed"}, "eeeeeeeeeee5")]
_NEWEST = [
    pytest.param(_project_md, _WORK, "verify_result", id="PROJECT.md's verdict"),
    pytest.param(_project_md, _WORK, "iut_result", id="PROJECT.md's run of an implementation"),
    pytest.param(_action_after_a_plan, _PLAN, "plan_approved", id="G0b's plan"),
    pytest.param(_g0_critic, _PLAN, "plan_approved", id="G0's plan"),
    pytest.param(_summary, _ENDED, "workflow_ended", id="the summary's outcome"),
]


@pytest.mark.parametrize("payload", [None, {}], ids=["null", "empty"])
@pytest.mark.parametrize("reader, rows, kind", _NEWEST)
def test_an_empty_newest_row_of_a_type_hides_no_good_one(tmp_path, reader, rows, kind, payload):
    empty = _row(kind, 0, payload, "eeeeeeeeeee5")
    whole = _answer(tmp_path / "whole", reader, rows)
    assert _answer(tmp_path / "beside", reader, [*rows, empty]) == whole


@pytest.mark.parametrize("payload", ["text", ["a", "list"]], ids=["text", "list"])
def test_a_critic_is_not_bound_to_a_dispatch_row_with_no_payload_to_read(tmp_path, payload):
    """The row its description names is there, and the critic is dispatched all the same."""
    named = _row("gate_dispatched", 1, payload, "dddddddddddd")

    def critic(ws: Path) -> object:
        said = _dispatch(ws, "g-fidelity-critic", "G2 critic 1 (dispatch dddddddddddd)")
        assert "no home holds dispatch dddddddddddd" in said["systemMessage"], said
        return said

    assert _answer(tmp_path / "named", critic, [*_OWED, named]) == _answer(
        tmp_path / "gone", critic, _OWED
    )


# --- the one rule ------------------------------------------------------------------------


def test_a_row_is_given_with_a_payload_to_read_or_not_at_all():
    whole = _row("progress", 3, {"kind": "note"}, "aaaaaaaaaaa1")
    null = _row("progress", 2, None, "aaaaaaaaaaa2")
    absent = {"type": "progress"}
    rows = [
        "bare text", None, 42, ["a"], whole, null, absent,
        _row("error", 1, "text", "a"), _row("error", 1, ["a"], "b"), _row("error", 1, 0, "c"),
    ]
    before = copy.deepcopy(rows)
    assert readable_rows(rows) == [whole, {**null, "payload": {}}, {**absent, "payload": {}}]
    assert rows == before, "the journal's own rows were changed"


@pytest.mark.parametrize("shape", _SHAPES)
def test_an_append_keeps_a_row_no_reader_can_read(tmp_path, shape):
    """The append hands its rows to the caller's check, which reads them, and writes them all."""
    rows = [_SHAPES[shape]("progress"), _row("progress", 1, None, "aaaaaaaaaaa2")]
    path = tmp_path / ".panther-ivy" / "workflow-journal.yaml"
    path.parent.mkdir()
    dump_entries(path, rows)
    seen = []
    assert journal_lib.append_journal_event(
        str(tmp_path), "progress", {"kind": "note"}, "refine", "3",
        skip_if=lambda given: bool(seen.extend(readable_rows(given))),
    )
    assert load_entries(path)[:2] == rows
    assert [row["payload"] for row in seen] == [{}]
    assert len(journal_lib.get_journal_entries(str(tmp_path))) == 2


def test_the_newest_rows_are_counted_before_the_damaged_ones_go(tmp_path):
    """The last two rows are looked at, and the one that can be read is given."""
    path = tmp_path / ".panther-ivy" / "workflow-journal.yaml"
    path.parent.mkdir()
    rows = [_row("progress", n, {"kind": "note"}, f"aaaaaaaaaaa{n}") for n in (3, 2)]
    dump_entries(path, [*rows, "bare text"])
    assert journal_lib.get_journal_entries(str(tmp_path), last_n=2) == rows[1:]
