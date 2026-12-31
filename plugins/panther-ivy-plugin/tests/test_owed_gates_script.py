"""The gate commands the loop skill tells a session to run, run as it writes them.

``scripts/owed-gates.py`` answers which gates of a protocol are owed, held or
blocked for this session. It re-derives nothing: what it prints is what
``lib.workflow_state.owed_gates`` returns. It answers for one session only, the
one its own environment names, and says why when it cannot answer, because
silence would read as "nothing owed".

The knowledge-capture steps of the same skill call the library with a command
of their own. Each command here is read out of the skill, given its values and
run, so a recipe that stopped working is red.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from tests._gate_votes import vote_unsound
from tests._hook_run import plugin_python

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT / "hooks" / "scripts") not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils.session import workspace_hash  # noqa: E402
from lib.workflow_state import knowledge_capture  # noqa: E402
from lib.workflow_state.owed_gates import DEFERRED_GATES, held_gates, owed_gates  # noqa: E402

SCRIPT = PLUGIN_ROOT / "scripts" / "owed-gates.py"
SKILL = (PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md").read_text(encoding="utf-8")
OURS = "session-ours"
THEIRS = "session-theirs"
NO_ANSWER = "no answer: "
SKIP_LINE = "[ivy-loop] owed-gate drain skipped: "
TURN_END = PLUGIN_ROOT / "hooks" / "scripts" / "record" / "turn-end.py"
PARALLEL_DISPATCH = PLUGIN_ROOT / "skills" / "ivy" / "references" / "parallel-dispatch.md"


def _ts(minutes_ago: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()


def _row(kind: str, minutes_ago: int, session: str = OURS, **payload) -> dict:
    return {
        "type": kind,
        "ts": _ts(minutes_ago),
        "event_id": f"{kind}-{payload.get('gate')}-{minutes_ago}",
        "session_id": session,
        "payload": payload,
    }


def _dispatched(gate: str, minutes_ago: int, session: str = OURS, **more) -> dict:
    return _row(
        "gate_dispatched",
        minutes_ago,
        session,
        gate=gate,
        trigger="test",
        artifact=f"{gate}.ivy",
        **more,
    )


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """A workspace's ``bgp`` home, with no journal and no ticket yet."""
    home = tmp_path / "workspace" / "protocol-testing" / "bgp"
    (home / ".panther-ivy" / "tickets").mkdir(parents=True)
    return home


def _journal(home: Path, rows: list[dict]) -> None:
    (home / ".panther-ivy" / "workflow-journal.yaml").write_text(yaml.safe_dump(rows))


def _gap_ticket(home: Path, n: int, gate: str | None) -> str:
    """An open GAP ticket of ``gate``, or one that names no gate."""
    tid = f"t-{n:012x}"
    copied = [{"kind": "journal_row", "payload_copy": {"gate": gate}}] if gate else []
    ticket = {
        "id": tid,
        "kind": "work",
        "opened_by": "gate_tally_writer",
        "opened_citations": copied,
    }
    (home / ".panther-ivy" / "tickets" / f"{tid}.yaml").write_text(yaml.safe_dump(ticket))
    return tid


def _run_command(
    home: Path, command: str, session: str | None = OURS, **more_env: str
) -> subprocess.CompletedProcess:
    """Run one of the skill's commands from the workspace, as one plain command.

    A skill's text reaches a session with ``${CLAUDE_PLUGIN_ROOT}`` already
    replaced by the plugin's path, so nothing else may be left to a shell.
    """
    command = command.replace("${CLAUDE_PLUGIN_ROOT}", str(PLUGIN_ROOT))
    assert "$" not in command and "`" not in command
    program, *arguments = shlex.split(command)
    assert program == str(PLUGIN_ROOT / "scripts" / "start-python.sh")
    assert not {"|", ";", "&", "&&", "||", ">", "<"} & set(arguments)
    runtime = home.parents[2] / "runtime"
    runtime.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("IVY_", "CLAUDE_"))}
    env["IVY_LSP_RUNTIME_DIR"] = str(runtime)
    env["CLAUDE_CONFIG_DIR"] = str(runtime)
    if session is not None:
        env["CLAUDE_CODE_SESSION_ID"] = session
    env.update(more_env)
    return subprocess.run(
        [plugin_python(), *arguments],
        cwd=home.parents[1],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _read_command(protocol: str = "bgp") -> str:
    read = SKILL.split("### The read\n", 1)[1].split("\n### ", 1)[0]
    lines = [line for line in read.splitlines() if "owed-gates.py" in line]
    assert len(lines) == 1, f"expected one owed-gates.py command, found {len(lines)}"
    return lines[0].replace("<protocol>", protocol)


def _printed(stdout: str, label: str) -> list[dict]:
    """The rows printed under one label, each parsed back from its line."""
    opening = f"{label}: "
    return [
        json.loads(line[len(opening) :])
        for line in stdout.splitlines()
        if line.startswith(opening) and line != f"{opening}none"
    ]


def test_the_read_prints_what_the_library_returns_for_this_session(home):
    """Beside its own gates: one of its own past two hours, one a peer owes, one a peer holds."""
    abstained = {"verdict": "abstain", "vote": "2-of-3", "tally": "A/A/S"}
    rows = [
        _dispatched("g1", 130),
        _dispatched("g5", 60, THEIRS),
        _row("gate_verdict", 55, THEIRS, gate="g5", **abstained),
        _dispatched("g3", 50),
        _row("gate_verdict", 40, gate="g3", **abstained),
        _dispatched("g0b", 30, observed_action="python3 - <<'E'\nprint('one: two')\nE"),
        _dispatched("g2", 20),
        _dispatched("g4", 10, THEIRS),
    ]
    _journal(home, rows)
    ticket = _gap_ticket(home, 1, "g5")

    result = _run_command(home, _read_command())

    assert result.returncode == 0, result.stderr
    owed = _printed(result.stdout, "owed")
    assert [row["gate"] for row in owed] == ["g0b", "g2"]
    assert owed == owed_gates(rows, session_id=OURS)
    held = _printed(result.stdout, "held")
    assert [row["gate"] for row in held] == ["g3"]
    assert held == held_gates(rows, session_id=OURS)
    assert f"blocked: g5 by {ticket}" in result.stdout.splitlines()


def test_a_fan_out_is_checked_for_its_verdict_by_the_same_read(home):
    """What the hand count is told of the read before it writes a verdict of its own.

    The read drops an answered dispatch and one past two hours alike, so a gate
    that is not printed sends the reader to the journal.
    """
    text = PARALLEL_DISPATCH.read_text(encoding="utf-8")
    (fallback,) = [line for line in text.splitlines() if line.startswith("**Fallback")]
    assert "Run the owed-gates read again (`skills/ivy/SKILL.md` § \"The read\")" in fallback
    assert "owed_gates(" not in text
    sound = {"verdict": "sound", "vote": "3-of-3"}
    _journal(
        home,
        [
            _dispatched("g1", 130),
            _dispatched("g2", 30),
            _row("gate_verdict", 20, gate="g2", **sound),
            _dispatched("g3", 30),
            _row("gate_verdict", 20, gate="g3", verdict="unsound", vote="2-of-3"),
            _dispatched("g4", 30),
        ],
    )

    stdout = _run_command(home, _read_command()).stdout

    assert "by its `event_id`, as `owed`, no `gate_verdict` has landed: append yours" in fallback
    assert [row["gate"] for row in _printed(stdout, "owed")] == ["g4"]
    assert [row["gate"] for row in _printed(stdout, "held")] == ["g3"]
    assert (
        "The gate printed as `held` on the same file has its `gate_verdict`, and the gate printed "
        "as `owed` on the same file under another `event_id` was dispatched again: append none. A "
        "row on another file says nothing of this dispatch."
    ) in fallback
    assert (
        "When it prints no row for the gate on the same file, or `no answer:`, it cannot say"
        in fallback
    )
    assert "no `gate_verdict` for the gate on the same file is newer than its dispatch" in fallback
    assert "the dispatch is past two hours" in fallback
    assert "last_n=20)`, whose newest rows come last, and append only if no" in fallback
    assert "when the reply says it was cut, read the file it names first" in fallback
    assert "**Never append a second `gate_verdict` for the same fan-out**" in fallback
    assert "never lists (G0 and G6)" in fallback
    assert DEFERRED_GATES == {"g0b", "g1", "g2", "g3", "g4", "g5", "g7", "g8"}


def test_a_gate_dispatched_again_is_printed_under_its_newer_dispatch(home):
    older, newer = _dispatched("g2", 30), _dispatched("g2", 5)
    _journal(home, [older, newer])
    owed = _printed(_run_command(home, _read_command()).stdout, "owed")
    assert [row["event_id"] for row in owed] == [newer["event_id"]] != [older["event_id"]]


@pytest.mark.parametrize(
    "text",
    [b"{not: [a list", b"text: caf\xe9\n", b"opened_at: 2026-99-99\n"],
    ids=["yaml", "utf-8", "date"],
)
def test_a_ticket_it_could_not_read_is_named_and_no_gate_is_said_to_be_free(home, text):
    _journal(home, [])
    broken = "t-00000000000a.yaml"
    (home / ".panther-ivy" / "tickets" / broken).write_bytes(text)

    result = _run_command(home, _read_command())

    lines = result.stdout.splitlines()
    assert [line for line in lines if line.startswith("blocked: ")] == ["blocked: none known"]
    assert f"unreadable ticket, blocking nothing: {broken}" in lines
    assert result.returncode == 0


def test_a_blocked_gate_names_the_file_each_ticket_waits_on(home):
    """One line per file, then the tickets that block their gate on every file."""
    for name in ("one.ivy", "two.ivy"):
        (home / name).write_text("#lang ivy1.7\n")
    one, two = (vote_unsound(home, "g2", str(home / n), THEIRS) for n in ("one.ivy", "two.ivy"))
    also_one = vote_unsound(home, "g2", str(home / "one.ivy"), THEIRS)
    trace = vote_unsound(home, "g5", str(home / "run-1"), THEIRS)
    fileless = _gap_ticket(home, 1, "g2")

    lines = _run_command(home, _read_command()).stdout.splitlines()

    assert sorted(line for line in lines if line.startswith("blocked: ")) == sorted(
        [
            f"blocked: g2 by {fileless}",
            f"blocked: g2 on protocol-testing/bgp/one.ivy by {', '.join(sorted([one, also_one]))}",
            f"blocked: g2 on protocol-testing/bgp/two.ivy by {two}",
            f"blocked: g5 by {trace}",
        ]
    )


def test_a_blocked_gate_is_listed_the_same_beside_a_ticket_it_could_not_read(home):
    _journal(home, [])
    (home / ".panther-ivy" / "tickets" / "t-00000000000a.yaml").write_text("{not: [a list")
    ticket = _gap_ticket(home, 2, "g5")
    lines = _run_command(home, _read_command()).stdout.splitlines()
    assert [line for line in lines if line.startswith("blocked: ")] == [f"blocked: g5 by {ticket}"]


def test_a_ticket_it_read_and_could_not_place_is_named_and_blocks_nothing(home):
    _journal(home, [])
    unplaced = _gap_ticket(home, 2, None)
    lines = _run_command(home, _read_command()).stdout.splitlines()
    assert "blocked: none" in lines
    assert f"GAP ticket naming no gate, blocking nothing: {unplaced}" in lines


def test_a_clear_protocol_says_none_three_times_and_where_it_looked(home):
    _journal(home, [])

    result = _run_command(home, _read_command())

    journal = home / ".panther-ivy" / "workflow-journal.yaml"
    assert result.returncode == 0
    assert result.stdout.splitlines() == [
        f"journal: {journal.resolve()}",
        "owed: none",
        "held: none",
        "blocked: none",
    ]


def test_a_home_with_no_journal_says_that_there_is_none(home):
    first = _run_command(home, _read_command()).stdout.splitlines()[0]
    assert first.endswith("workflow-journal.yaml (no such file: no gate was recorded here)")


def test_an_id_another_session_supplied_gets_the_skills_words_and_no_gate(home):
    """The workspace's session file names whichever session started last."""
    _journal(home, [_dispatched("g2", 10, THEIRS)])
    runtime = home.parents[2] / "runtime"
    runtime.mkdir()
    root = str(home.parents[1].resolve())
    (runtime / f"ivy-session-{workspace_hash(root)}.id").write_text(THEIRS)

    result = _run_command(home, _read_command(), session=None)

    flat = " ".join(SKILL.split())
    (reason,) = re.findall(r"`" + re.escape(SKIP_LINE) + r"([^`]*)`", flat)
    assert result.stdout == f"{NO_ANSWER}{reason}\n".replace("<source>", "session file")
    assert result.returncode == 1


@pytest.mark.parametrize(
    "protocol", ["bpg", "", ".", "..", "bgp/.panther-ivy"],
    ids=["mistyped", "empty", "here", "above", "inside"],
)
def test_a_protocol_the_workspace_does_not_have_is_not_a_clean_answer(home, protocol):
    result = _run_command(home, _read_command(protocol))
    assert result.stdout == (
        f"{NO_ANSWER}the workspace this command ran in has no protocol-testing/{protocol}\n"
    )
    assert result.returncode == 1


def test_an_unreadable_journal_is_not_a_clean_answer(home):
    (home / ".panther-ivy" / "workflow-journal.yaml").write_text("{not: [a list")
    result = _run_command(home, _read_command())
    (line,) = result.stdout.splitlines()
    assert line.startswith(f"{NO_ANSWER}cannot read the records under ")
    assert "JournalUnreadableError: cannot parse journal at " in line
    assert result.returncode == 1


def test_a_journal_that_is_not_utf_8_is_not_a_clean_answer(home):
    (home / ".panther-ivy" / "workflow-journal.yaml").write_bytes(b"- caf\xe9\n")

    result = _run_command(home, _read_command())

    (line,) = result.stdout.splitlines()
    assert line.startswith(f"{NO_ANSWER}cannot read the records under ")
    assert "JournalUnreadableError: cannot parse journal at " in line
    assert "'utf-8' codec can't decode" in line
    assert result.returncode == 1


@pytest.mark.parametrize(
    "error",
    [
        "NotADirectoryError",
        pytest.param(
            "PermissionError",
            marks=pytest.mark.skipif(os.geteuid() == 0, reason="root lists a mode-000 folder"),
        ),
    ],
)
def test_a_tickets_folder_that_cannot_be_listed_is_not_a_clean_answer(home, error):
    """Whether a ticket blocks a gate is not known, so no gate may read as free."""
    _journal(home, [_dispatched("g2", 10)])
    folder = home / ".panther-ivy" / "tickets"
    folder.rmdir()
    if error == "PermissionError":
        folder.mkdir(mode=0)
    else:
        folder.write_text("a file, where the folder should be")

    try:
        result = _run_command(home, _read_command())
    finally:
        if error == "PermissionError":
            folder.chmod(0o755)

    (line,) = result.stdout.splitlines()
    assert line.startswith(f"{NO_ANSWER}cannot read the records under ")
    assert f": {error}: " in line and str(folder.resolve()) in line
    assert result.returncode == 1


def test_a_home_with_no_tickets_folder_has_no_gate_blocked(home):
    _journal(home, [])
    (home / ".panther-ivy" / "tickets").rmdir()
    result = _run_command(home, _read_command())
    assert "blocked: none" in result.stdout.splitlines()
    assert result.returncode == 0


def test_a_ticket_of_the_wrong_shape_is_named_and_hides_no_other_ticket(home):
    _journal(home, [_dispatched("g2", 10)])
    ticket = home / ".panther-ivy" / "tickets" / f"{_gap_ticket(home, 3, 'g2')}.yaml"
    ticket.write_text(yaml.safe_dump({**yaml.safe_load(ticket.read_text()), "opened_citations": 3}))

    alone = _run_command(home, _read_command())
    whole = _gap_ticket(home, 4, "g2")
    beside = _run_command(home, _read_command())

    assert "blocked: none known" in alone.stdout.splitlines()
    assert f"blocked: g2 by {whole}" in beside.stdout.splitlines()
    for result in (alone, beside):
        assert f"unreadable ticket, blocking nothing: {ticket.name}" in result.stdout.splitlines()
        assert [row["gate"] for row in _printed(result.stdout, "owed")] == ["g2"]
        assert result.returncode == 0


def test_a_journal_link_that_leads_nowhere_is_not_a_clean_answer(home):
    journal = home / ".panther-ivy" / "workflow-journal.yaml"
    journal.unlink(missing_ok=True)
    journal.symlink_to(home / "gone.yaml")

    result = _run_command(home, _read_command())

    (line,) = result.stdout.splitlines()
    assert line.startswith(f"{NO_ANSWER}cannot read the records under ")
    assert "JournalUnreadableError: cannot read journal at " in line
    assert result.returncode == 1


def test_a_row_with_any_text_is_printed_whole_on_a_plain_terminal(home):
    _journal(home, [_dispatched("g2", 10, observed_action="caf\u00e9")])
    stdout = _run_command(home, _read_command(), PYTHONIOENCODING="ascii").stdout
    assert [row["observed_action"] for row in _printed(stdout, "owed")] == ["caf\u00e9"]


@pytest.mark.parametrize("error", ["ImportError", "TypeError"])
def test_a_library_that_does_not_import_is_not_a_clean_answer(home, tmp_path, error):
    (tmp_path / "yaml.py").write_text(f"raise {error}('no yaml here')\n")

    result = _run_command(home, _read_command(), PYTHONPATH=str(tmp_path))

    (line,) = result.stdout.splitlines()
    assert line.startswith(NO_ANSWER) and line.endswith("library: no yaml here")
    assert result.returncode == 1


def test_a_missing_yaml_parser_is_not_a_clean_answer(home, monkeypatch, capsys):
    _journal(home, [_dispatched("g2", 10)])
    spec = importlib.util.spec_from_file_location("owed_gates_script", SCRIPT)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(home.parents[1]))
    monkeypatch.setenv("IVY_SESSION_ID", OURS)
    monkeypatch.delattr(yaml, "CSafeLoader")

    assert script.main(["bgp"]) == 1

    assert "cannot read the workflow journal" in capsys.readouterr().out


def test_the_script_takes_no_session_id(home):
    _journal(home, [_dispatched("g2", 10, THEIRS)])
    result = _run_command(home, f"{_read_command()} --session {THEIRS}")
    assert result.returncode == 2
    assert result.stdout == ""


# --- the knowledge-capture steps ---


def _capture_command(step: int) -> str:
    """The one command a numbered step of the knowledge-capture branch gives."""
    branch = SKILL.rsplit("**G6 knowledge-capture detection", 1)[1]
    text = branch.split(f"\n{step}. ", 1)[1].split(f"\n{step + 1}. ", 1)[0]
    (command,) = re.findall(r"`([^`]*/start-python\.sh[^`]*)`", text)
    return command


def test_the_batch_command_rebuilds_the_batch_and_drops_what_was_captured(home):
    rows = [
        _row("error", 50, pattern="before the window"),
        _row("error", 40, pattern="captured already"),
        _row("error", 30, pattern="still fresh"),
        _row("error", 10, pattern="after the window"),
    ]
    since, until = _ts(45), _ts(20)
    counted = knowledge_capture.extract_candidates(rows, since, until)
    known = knowledge_capture.compute_candidate_id(counted[0])
    rows.append(_row("knowledge_captured", 5, candidate_id=known, summary="x"))
    _journal(home, rows)
    command = _capture_command(4)
    for name, value in (
        ("<protocol>", "bgp"),
        ("<since_ts>", since),
        ("<turn_end_ts>", until),
    ):
        assert command.count(name) == 1
        command = command.replace(name, value)

    result = _run_command(home, command)

    assert result.returncode == 0, result.stderr
    (fresh,) = json.loads(result.stdout)
    expected_id = knowledge_capture.compute_candidate_id(counted[1])
    assert fresh == {**counted[1], "candidate_id": expected_id}


def test_the_batch_command_takes_an_empty_start(home):
    """A record whose ``since_ts`` is empty counted from the window's start."""
    _journal(home, [_row("error", 30, pattern="fresh")])
    command = _capture_command(4).replace("<protocol>", "bgp")
    command = command.replace("<since_ts>", "").replace("<turn_end_ts>", _ts(20))

    result = _run_command(home, command)

    assert result.returncode == 0, result.stderr
    assert [row["summary"] for row in json.loads(result.stdout)] == ["fresh"]


def _turn_end_window() -> int:
    """How many rows the turn-end hook counts a batch over, read from its source."""
    (value,) = [
        node.value
        for node in ast.parse(TURN_END.read_text(encoding="utf-8")).body
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "_G6_WINDOW_ROWS"
    ]
    return ast.literal_eval(value)


def test_the_batch_command_reads_the_window_the_turn_end_hook_counted_over(home):
    window = _turn_end_window()
    filler = [_row("turn_end", 30) for _ in range(window - 1)]
    _journal(
        home, [_row("error", 50, pattern="outside"), _row("error", 40, pattern="inside"), *filler]
    )
    command = _capture_command(4).replace("<protocol>", "bgp")
    command = command.replace("<since_ts>", "").replace("<turn_end_ts>", _ts(20))

    result = _run_command(home, command)

    assert result.returncode == 0, result.stderr
    assert [row["summary"] for row in json.loads(result.stdout)] == ["inside"]


def test_the_vote_command_counts_each_candidates_three_votes(home):
    command = _capture_command(9)
    votes = '"<candidate_id>=<vote>,<vote>,<vote>"'
    assert command.endswith(votes)
    base = command.removesuffix(votes)

    counted = _run_command(home, base + '"aaa=KEEP,DROP,KEEP" "bbb=KEEP,DROP,DEFER"')
    loose = _run_command(home, base + '"aaa=keep, Drop, keep" "bbb= drop ,DROP,defer"')
    short = _run_command(home, base + '"aaa=KEEP,DROP"')

    assert json.loads(counted.stdout) == {"aaa": "KEEP", "bbb": "DEFER"}
    assert json.loads(loose.stdout) == {"aaa": "KEEP", "bbb": "DROP"}
    assert short.returncode != 0 and "ValueError" in short.stderr
