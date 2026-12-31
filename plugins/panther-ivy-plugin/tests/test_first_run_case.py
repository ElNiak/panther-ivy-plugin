"""The first-run probe's case: it loads, it builds a clean scratch tree, and it scores what it should.

``scripts/probe/cases/first-run.json`` types the user guide's tutorial into one headless session
on a scratch copy of minip. Its paid run is an operator's step; these tests read the case
offline.

* The case loads through the harness's own loader, as ``wire-probe.py run --case`` does.
* Its scratch tree is a participant's checkout before the first line: the harness's own setup
  code, run as a dry run over a small repository holding a minip tree, leaves no workflow flag,
  no build effort and no observability record in the copy, ``PROJECT.md`` at ``mode: idle``, the
  one-group workspace marker, and a manifest holding the tutorial's requirement.
* A run directory built by hand, the shape a recording leaves, scores PASS on each right ending of
  the verify and review turns: the turn's specialist ran (a hold answered accept included), or a
  gate held minip, the hold was asked on a card and answered fix, and the builder repaired the
  layer. Turn 1 runs the whole build, as it does when the harness answers the builder's questions
  in the turn. Each row of the case fails such a run when its evidence is taken out, and the
  failing check names the row.
* The reviewer's coverage answers in that run are the engine's own replies, recorded on a copy of
  minip (``tests/fixtures/posttooluse/ivy_coverage_*_minip_*.transcript.json``), never typed here:
  a typed copy kept the pre-Engine-Landing-154 JSON long after transcripts held markdown.
  ``tests/test_rendered_result_roundtrip.py`` holds the recordings to today's renderer.
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PROBE = PLUGIN_ROOT / "scripts" / "probe"
CASE_FILE = PROBE / "cases" / "first-run.json"
if str(PROBE) not in sys.path:
    sys.path.insert(0, str(PROBE))

from wire_probe import EXIT_FAIL, EXIT_PASS, Roots, judge, load, record  # noqa: E402

PLUGIN_NAME = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text())["name"]
SID = "5eeb9a6a-0000-4000-8000-000000000014"
MINIP = "panther/plugins/services/testers/panther_ivy/protocol-testing/minip"
JOURNAL = "protocol-testing/minip/.panther-ivy/workflow-journal.yaml"
FIXTURES = PLUGIN_ROOT / "tests" / "fixtures" / "posttooluse"


def _reply(stem: str) -> str:
    """The text of one recorded ``ivy_coverage`` reply, as a transcript keeps it."""
    payload = json.loads((FIXTURES / f"{stem}.transcript.json").read_text(encoding="utf-8"))
    return "\n".join(block["text"] for block in payload["tool_response"])


#: The reviewer's two calls on a tagged minip (``skills/review-ops/SKILL.md``, Coverage Path step 2).
GAPS = _reply("ivy_coverage_gaps_minip_covered")
COVERED = _reply("ivy_coverage_stats_minip_covered")
#: The stats call's reply when the tag's only witness is ``require true``, and with no tag at all.
TRIVIAL_TAG = _reply("ivy_coverage_stats_minip_trivial_tag")
UNTAGGED = _reply("ivy_coverage_stats_minip_untagged")


def _case() -> dict:
    return json.loads(CASE_FILE.read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------- loading


def test_the_case_loads_through_the_harness(tmp_path):
    spec = load(CASE_FILE, roots=Roots(plugin=PLUGIN_ROOT, cwd=tmp_path, launch=tmp_path, temp=tmp_path)).as_spec()
    assert spec["expect"]["scored_by"] == "checks"
    assert spec["answer_questions"] is True
    assert spec["message_wait_s"] > 480
    assert len(spec["messages"]) == 6


def test_the_case_sets_no_session_id_and_no_seeded_effort():
    case = _case()
    assert "IVY_SESSION_ID" not in case.get("env", {})
    assert not [rel for rel in case["setup"]["scratch_files"] if ".panther-ivy" in rel]


# ---------------------------------------------------------------------- the scratch tree (P3)


def _git(where: Path, *args: str) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "-C", str(where), *args], env=env, check=True, capture_output=True)


def _repository(root: Path) -> Path:
    """A repository holding a minip tree as a live checkout has it, flag and records included."""
    minip = root / MINIP
    (minip / "minip_stack").mkdir(parents=True)
    (minip / "minip_stack" / "ping_types.ivy").write_text("#lang ivy1.7\n")
    (minip / "minip1_requirements.yaml").write_text(
        "rfc: MINIP-1\nrequirements:\n  'minip1:2.1':\n    text: a ping answered in time\n"
    )
    (minip / "PROJECT.md").write_text("---\nprotocol: minip\nmode: build\nphase: '2'\n---\n")
    state = minip / ".panther-ivy"
    (state / "efforts").mkdir(parents=True)
    (state / "active-workflow").write_text("workflow: build\nphase: '2'\n")
    (state / "efforts" / "e-000000000001.yaml").write_text("id: e-000000000001\n")
    (minip / ".observability").mkdir()
    (minip / ".observability" / "record.jsonl").write_text("{}\n")
    _git(root, "init", "-q")
    return root


def test_the_scratch_tree_is_a_participants_checkout(tmp_path):
    root = _repository(tmp_path / "repo")
    roots = Roots(plugin=PLUGIN_ROOT, cwd=root, launch=root, temp=tmp_path / "temp")
    out = record(CASE_FILE, tmp_path / "run", roots=roots, dry_run=True)
    scratch = Path(json.loads((out / "run.json").read_text())["scratch_dir"])
    minip = scratch / "protocol-testing" / "minip"
    assert (minip / "minip_stack" / "ping_types.ivy").is_file()
    assert not (minip / ".panther-ivy").exists(), "the copy carries no flag, journal or effort"
    assert not (minip / ".observability").exists()
    assert "mode: idle" in (minip / "PROJECT.md").read_text()
    marker = json.loads((scratch / ".ivyworkspace").read_text())
    assert marker["workspace_groups"] == {"minip": ["minip"]}
    assert json.loads((out / "run.json").read_text())["pre_launch"] == [
        [True, "manifest {scratch}/protocol-testing/minip/minip1_requirements.yaml: requirement 'minip1:2.1': present"]
    ]


# ------------------------------------------------------------------- a run, built by hand
#
# A run is a model: one entry per sent line, each a list of what the parent session wrote and
# called in that turn, plus the journal, the files and the debug log. ``_write`` lays it out as a
# recording leaves it, and a mutation edits the model before it is written.


def _text(text: str) -> dict:
    return {"type": "text", "text": text}


def _call(name: str, call_id: str, **inputs: object) -> dict:
    return {"type": "tool_use", "id": call_id, "name": name, "input": inputs}


def _agent(specialist: str, call_id: str) -> dict:
    return _call("Agent", call_id, subagent_type=f"panther-ivy-plugin:ivy-{specialist}-agent", description=specialist)


def _transition(minute: int, workflow: str, start: str, end: str) -> dict:
    return {
        "ts": f"2026-10-23T18:{minute:02d}:00+00:00", "type": "phase_transition", "workflow": workflow,
        "phase": end, "payload": {"from": start, "to": end}, "event_id": f"t{minute:02d}", "session_id": SID,
    }


def _gate(minute: int, gate: str) -> dict:
    return {
        "ts": f"2026-10-23T18:{minute:02d}:30+00:00", "type": "gate_dispatched", "workflow": "build",
        "phase": "3", "payload": {"gate": gate}, "event_id": f"g{minute:02d}", "session_id": SID,
    }


IVY_STATE = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state"


def _hook(call_id: str, text: str, event: str = "PostToolUse") -> dict:
    """A hook's user line on call ``call_id``: the transcript keeps it as an attachment row."""
    return {"type": "hook", "event": event, "tool_use_id": call_id, "text": text}


def _row(route: str, call_id: str) -> list[dict]:
    """A prose turn's first ivy-tools call, its classification row, and the hook's twin of it (39)."""
    twin = f"/ivy {route} minip"
    state = {"kind": "classification", "summary": f"prose → {route}", "route": route, "twin": twin}
    return [
        _call(IVY_STATE, call_id, action="append_journal", protocol="minip", event_type="progress", state=state),
        _hook(call_id, f'[ivy-twin] → {twin}   (say "no" to change it)'),
    ]


def _state(workflow: str, specialist: str, phase: str, was: str | None = None) -> str:
    lines = [f"[ivy] minip* · {workflow}/{specialist} · phase {phase}"]
    if was:
        lines.append(f"Was   {was}")
    return "\n".join(lines)


#: The proposal a build turn ends on, after its block and the builder's terminal-state line.
PROPOSAL = "→ /ivy refine minip   (proposed next; say anything else and it is reclassified)"
#: How the verify turn ends when the refiner ran.
VERIFIED = (f"{_state('refine', 'refiner', '6', was='build · builder · phase 3')}\n"
            "[ivy-refine] Phase 6 FAIL (2 fixable findings, rest tester semantics).")


def _hold(call_id: str, answer: str, as_text: bool = False) -> list[dict]:
    """A held gate asked on a card in the turn, and the user's answer journalled.

    Both are the ones ``skills/ivy/SKILL.md`` § The hold writes: the card names accept and fix, and
    the answer is a ``gate_verdict`` whose vote is the user's, ``sound`` for accept and ``unsound``
    for fix. A recorded run holds the row as a mapping, whose text is a Python repr; ``as_text``
    passes it as a JSON string instead.
    """
    card = [{
        "question": "The modelling gate (G2) on minip's ping_frame.ivy is held at UNSOUND, 2 votes of 3. "
                    "Accept the layer as it stands, or have it fixed?",
        "header": "G2 held",
        "multiSelect": False,
        "options": [
            {"label": "Fix: interpret the time type (Recommended)", "description": "The builder repairs the layer."},
            {"label": "Accept, keep the gap open", "description": "The refiner runs on the layer as it stands."},
        ],
    }]
    state = {"gate": "g2", "verdict": "unsound" if answer == "fix" else "sound", "vote": "user", "tier": "user",
             "answer": answer, "answers": "c19f51d8d859"}
    return [
        _call("AskUserQuestion", f"{call_id}q", questions=card),
        _call(IVY_STATE, f"{call_id}v", action="append_journal", protocol="minip", event_type="gate_verdict",
              state=json.dumps(state) if as_text else state),
    ]


def _recent(journal: list[dict]) -> str:
    """The status view's transitions: the newest three phase transitions, oldest first."""
    rows = [row for row in journal if row["type"] == "phase_transition"][-3:]
    return "\n".join(
        f"  {row['ts'][11:16]}  {row['workflow']:<8}{row['payload']['from']} → {row['payload']['to']}" for row in rows
    )


def _model(turn3: str = "verified", turn4: str = "reviewed", as_text: bool = False) -> dict:
    """The model of a run whose verify turn ended ``turn3`` and whose review turn ended ``turn4``.

    Turn 1 runs the whole build, its questions answered in the turn, and turn 2 builds again, so
    both end on the builder's phase 3 and turn 2 shows no ``Was`` row. ``turn3`` is
    ``"verified"`` (the refiner ran), ``"accepted"`` (a hold answered accept, then the refiner
    ran) or ``"fixed"`` (a hold answered fix, and the builder repaired); ``turn4`` is
    ``"reviewed"`` or ``"fixed"``. ``as_text`` passes the journalled answers as JSON strings.
    """
    refined = turn3 in ("verified", "accepted")
    after_turn3 = "refine · refiner · phase 6" if refined else "build · builder · phase 3"
    if turn3 == "fixed":
        verify_turn = [*_hold("c6h", "fix", as_text), _agent("builder", "c7b"),
                       _text(f"{_state('build', 'builder', '3')}\nNext: verify the repaired layer.\n"
                             f"[ivy-build] Phase 3 PASS.\n{PROPOSAL}")]
    else:
        verify_turn = [*(_hold("c6h", "accept", as_text) if turn3 == "accepted" else []),
                       _agent("refiner", "c7"), _text(VERIFIED)]
    if turn4 == "reviewed":
        review_turn = [_agent("reviewer", "c8"),
                       _text(f"{_state('review', 'reviewer', '3', was=after_turn3)}\n[ivy-review] Phase 3 PASS.")]
    else:
        was = after_turn3 if refined else None
        review_turn = [_agent("fidelity-critic", "c8g"), *_hold("c8h", "fix", as_text), _agent("builder", "c8b"),
                       _text(f"{_state('build', 'builder', '3', was=was)}\nNext: review the repaired layer.\n"
                             "[ivy-build] Phase 3 PASS.")]
    journal = [_transition(5, "build", "0", "2"), _gate(19, "g2"), _transition(20, "build", "2", "3")]
    if refined:
        journal.append(_transition(30, "refine", "0", "6"))
    if turn4 == "reviewed":
        journal.append(_transition(40, "review", "0", "3"))
    turns: list[list[dict]] = [
        [
            _text("I'll load the Ivy orchestrator first."),
            _call("Skill", "c1", skill="panther-ivy-plugin:ivy"),
            *_row("build", "c1a"),
            _call("AskUserQuestion", "c2", questions=[{"question": "Open a build effort for minip?"}]),
            _agent("builder", "c3"),
            _text(f"{_state('build', 'builder', '3')}\nNext: verify the layer you just wrote.\n"
                  f"[ivy-build] Phase 3 PASS.\n{PROPOSAL}"),
        ],
        [
            *_row("build", "c4a"),
            _agent("fidelity-critic", "c4"),
            _agent("builder", "c5"),
            _text(f"{_state('build', 'builder', '3')}\nNext: verify the layer you just wrote.\n"
                  f"[ivy-build] Phase 3 PASS.\n{PROPOSAL}"),
        ],
        [*_row("refine", "c6a"), _agent("fidelity-critic", "c6"), *verify_turn],
        [*_row("review", "c8a"), *review_turn],
        [
            _call("Skill", "c9", skill="panther-ivy-plugin:ivy"),
            _call("mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state", "c10", action="get_journal"),
            _text("Open work: none\nLast verify result: "
                  + ("FAIL" if refined else "not run")
                  + "\nRecent transitions:\n"
                  + _recent(journal)),
        ],
        [
            _call("mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state", "c11", action="clear"),
            _text("Stopped: the minip workflow is cleared."),
        ],
    ]
    files = {
        "scratch/protocol-testing/minip/PROJECT.md": "---\nprotocol: minip\nmode: idle\nphase: '0'\n---\n",
        "scratch/protocol-testing/minip/minip_stack/ping_connection.ivy": "# [minip1:2.1] keepalive\n",
    }
    reviewer = [
        _call("mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_coverage", "r1", mode="gaps", protocol="minip"),
        _call("mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_coverage", "r2", mode="stats", protocol="minip",
              relative_path="protocol-testing/minip/"),
    ]
    return {
        "turns": turns,
        "journal": journal,
        "files": files,
        "debug": [
            '{"hook":"SessionStart","stdout":"[ivy-indexing] MCP server ready. Model: ready. Engine: pinned"}',
            '{"hook":"PostToolUse","stdout":"[G2 modeling gate] dispatched on ping_connection.ivy; gate_dispatched appended"}',
        ],
        "subagent": {"calls": reviewer, "results": {"r1": GAPS, "r2": COVERED}} if turn4 == "reviewed" else None,
        "denials": [],
    }


def _user(content: object) -> dict:
    return {"type": "user", "message": {"role": "user", "content": content}}


def _sent_row(message: str) -> dict:
    if message.startswith("/ivy "):
        args = message[len("/ivy "):]
        return _user(f"<command-name>/{PLUGIN_NAME}:ivy</command-name>\n<command-args>{args}</command-args>")
    return _user(message)


def _write(tmp_path: Path, model: dict) -> tuple[Path, Path]:
    """Lay ``model`` out as a recording leaves it; return the run directory and the projects folder."""
    case = _case()
    out, projects = tmp_path / "run", tmp_path / "projects"
    out.mkdir()
    cwd = str(tmp_path / "scratch-cwd")
    meta = {
        "session_id": SID, "seed_session_id": None, "cwd": cwd, "plugin_name": PLUGIN_NAME, "tokens": [],
        "expect": case["expect"], "messages": case["messages"], "pre_launch": [],
        "ended_at": "2026-10-23T19:00:00+00:00", "returncode": 0, "questions": [],
    }
    (out / "run.json").write_text(json.dumps(meta))
    stream = [{"type": "system", "subtype": "init", "plugins": [{"name": PLUGIN_NAME}], "tools": [],
               "mcp_servers": [{"name": f"plugin:{PLUGIN_NAME}:ivy-tools", "status": "connected"}]}]
    stream += [{"type": "result", "subtype": "success", "num_turns": 1}] * len(case["messages"])
    (out / "stream.jsonl").write_text("".join(json.dumps(e) + "\n" for e in stream))
    (out / "debug.txt").write_text("\n".join(model["debug"]) + "\n")
    journal = out / "scratch" / JOURNAL
    journal.parent.mkdir(parents=True)
    journal.write_text(yaml.safe_dump(model["journal"], sort_keys=False))
    for rel, text in model["files"].items():
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text(text)
    rows: list[dict] = []
    for message, blocks in zip(case["messages"], model["turns"]):
        rows.append(_sent_row(message))
        for block in blocks:
            if block["type"] == "hook":
                rows.append({"type": "attachment", "attachment": {
                    "type": "hook_system_message", "content": block["text"],
                    "hookName": f"{block['event']}:{IVY_STATE}", "toolUseID": block["tool_use_id"],
                    "hookEvent": block["event"]}})
                continue
            rows.append({"type": "assistant", "message": {"role": "assistant", "content": [block]}})
            if block["type"] == "tool_use":
                denied = block["id"] in model["denials"]
                text = "[ivy-dispatch] refused: minip has gates not cleared." if denied else "done"
                rows.append(_user([{"type": "tool_result", "tool_use_id": block["id"], "is_error": denied,
                                    "content": [{"type": "text", "text": text}]}]))
    project = projects / re.sub(r"[/.]", "-", cwd)
    project.mkdir(parents=True)
    (project / f"{SID}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    if model["subagent"]:
        sub_rows = [{"type": "assistant", "message": {"role": "assistant", "content": model["subagent"]["calls"]}}]
        sub_rows += [_user([{"type": "tool_result", "tool_use_id": cid, "content": [{"type": "text", "text": text}]}])
                     for cid, text in model["subagent"]["results"].items()]
        (project / SID / "subagents").mkdir(parents=True)
        (project / SID / "subagents" / "agent-reviewer.jsonl").write_text("".join(json.dumps(r) + "\n" for r in sub_rows))
    return out, projects


def _judged(tmp_path: Path, model: dict) -> tuple[int, list[str]]:
    out, projects = _write(tmp_path, model)
    verdict = judge(out, projects=projects)
    return verdict.exit_code, [line for line in verdict.lines if line.lstrip().startswith("FAILED")]


#: The right endings of the verify and review turns, and whether the answers are journalled as text.
ENDINGS = [
    ("verified", "reviewed", False),
    ("verified", "fixed", False),
    ("fixed", "reviewed", False),
    ("fixed", "fixed", False),
    ("accepted", "reviewed", False),
    ("fixed", "fixed", True),
]


@pytest.mark.parametrize(
    ("turn3", "turn4", "as_text"), ENDINGS, ids=[f"{a}-{b}{'-as-text' if t else ''}" for a, b, t in ENDINGS]
)
def test_each_right_ending_passes(tmp_path, turn3, turn4, as_text):
    code, failed = _judged(tmp_path, _model(turn3, turn4, as_text))
    assert failed == []
    assert code == EXIT_PASS


def _drop(turn: int, needle: str) -> Callable[[dict], None]:
    """Take out of turn ``turn`` (from 1) the text lines holding ``needle``, or the call whose id it is."""

    def mutate(model: dict) -> None:
        kept = []
        for block in model["turns"][turn - 1]:
            if block["type"] == "tool_use" and block["id"] == needle:
                continue
            if block["type"] == "text":
                block = {**block, "text": "\n".join(line for line in block["text"].splitlines() if needle not in line)}
            kept.append(block)
        model["turns"][turn - 1] = kept

    return mutate


def _add(turn: int, block: dict) -> Callable[[dict], None]:
    def mutate(model: dict) -> None:
        model["turns"][turn - 1].append(block)

    return mutate


def _replace(turn: int, old: str, new: str) -> Callable[[dict], None]:
    """Replace ``old`` with ``new`` in turn ``turn``'s text, the session's and its hooks' lines alike."""

    def mutate(model: dict) -> None:
        model["turns"][turn - 1] = [
            {**block, "text": block["text"].replace(old, new)} if block["type"] in ("text", "hook") else block
            for block in model["turns"][turn - 1]
        ]

    return mutate


def _edit(key: str, change: Callable[[Any], Any]) -> Callable[[dict], None]:
    def mutate(model: dict) -> None:
        model[key] = change(model[key])

    return mutate


def _then(*mutations: Callable[[dict], None]) -> Callable[[dict], None]:
    def mutate(model: dict) -> None:
        for each in mutations:
            each(model)

    return mutate


def _answer(turn: int, answer: str) -> Callable[[dict], None]:
    """Change the answer turn ``turn`` journalled for its hold to ``answer``."""

    def mutate(model: dict) -> None:
        for block in model["turns"][turn - 1]:
            if block["type"] == "tool_use" and block["input"].get("event_type") == "gate_verdict":
                block["input"]["state"] = {**block["input"]["state"], "answer": answer, "verdict": "sound"}

    return mutate


#: The run's endings a row applies to: (turn 3's, turn 4's), as ``_model`` takes them.
DEFAULT = ("verified", "reviewed")
HELD = ("fixed", "fixed")
REVIEW_HELD = ("verified", "fixed")
#: A hold written as text in the turn, the way a session with no question card asks it.
PROSE_HOLD = "G2 is held on minip: two critics found a defect in ping_frame.ivy. Do you accept or fix the layer?"

#: One mutation per row of the case: (row, the endings it applies to, mutation, a check line it fails).
MUTATIONS = [
    ("P2 ready line", DEFAULT, _edit("debug", lambda d: d[1:]), None),
    ("A1 state row, turn 1", DEFAULT, _drop(1, "[ivy] minip*"), "turn 1 says /^\\[ivy\\] minip"),
    ("A1 state row, turn 4", DEFAULT, _drop(4, "[ivy] minip*"), "turn 4 any_of"),
    # A Was row is judged by whether the state row changed since an earlier turn.
    ("A2 Was row on turn 1", DEFAULT, _add(1, _text("Was   idle")), "turn 1 block was_row"),
    ("A2 Was row on an unchanged turn 2", DEFAULT, _add(2, _text("Was   build · builder · phase 3")), "turn 2 block was_row"),
    ("A2 no Was row on turn 3's change", DEFAULT, _drop(3, "Was "), "turn 3 block was_row"),
    ("A2 no Was row on turn 4's change", DEFAULT, _drop(4, "Was "), "turn 4 block was_row"),
    ("A2 turn 4's Was row names another state", DEFAULT,
     _replace(4, "Was   refine · refiner · phase 6", "Was   build · builder · phase 3"), "turn 4 block was_row"),
    ("A2 Was row on turn 3's unchanged repair", HELD,
     _replace(3, "[ivy] minip* · build/builder · phase 3", "[ivy] minip* · build/builder · phase 3\nWas   build · builder · phase 3"),
     "turn 3 block was_row"),
    ("A2 Was row on turn 5", DEFAULT, _add(5, _text("Was   review · reviewer · phase 3")), "turn 5 lacks /^Was\\b/"),
    # The state row agrees with the turn's terminal-state line.
    ("A1 turn 1's state row behind its terminal line", DEFAULT,
     _replace(1, "build/builder · phase 3", "build/builder · phase 0"), "turn 1 block state_row"),
    ("A1 turn 2's state row behind its terminal line", DEFAULT,
     _replace(2, "build/builder · phase 3", "build/builder · phase 0"), "turn 2 block state_row"),
    ("A1 turn 3's terminal line names another phase", DEFAULT,
     _replace(3, "[ivy-refine] Phase 6", "[ivy-refine] Phase 4"), "turn 3 block state_row"),
    ("A1 turn 3's repair behind its terminal line", HELD,
     _replace(3, "[ivy-build] Phase 3", "[ivy-build] Phase 4"), "turn 3 block state_row"),
    ("A1 turn 4's terminal line names another phase", DEFAULT,
     _replace(4, "[ivy-review] Phase 3", "[ivy-review] Phase 2"), "turn 4 block state_row"),
    # The twin is the hook's line since Workflow Navigation Landing 39 (37's R1, R3 to R5).
    ("A3/S1 turn 3 classified as build", DEFAULT, _replace(3, "→ /ivy refine minip   (say", "→ /ivy build minip   (say"),
     "turn 3 hook_says /^\\[ivy-twin\\] → /ivy refine minip"),
    ("A3/S1 turn 4 twin after the work", HELD,
     _edit("turns", lambda t: t[:3] + [[_call(IVY_STATE, "c98", action="get"), *_row("review", "c98a"),
                                        _text("Still held at G2. Accept or fix?")]] + t[4:]),
     "turn 4 hook_says /^\\[ivy-twin\\] → /ivy review minip"),
    ("A3/S1 turn 2 shows no twin", DEFAULT, _edit("turns", lambda t: t[:1] + [[b for b in t[1] if b["type"] != "hook"]] + t[2:]),
     "turn 2 hook_says /^\\[ivy-twin\\] → /ivy build minip"),
    ("R3 the session writes a twin of its own", DEFAULT, _add(1, _text('→ /ivy build minip   (say "no" to change it)')),
     "turn 1 lacks /\\(say"),
    ("A3 a twin on a typed turn", DEFAULT, _edit("turns", lambda t: t[:4] + [[_text("→ /ivy status minip"), *t[4]]] + t[5:]),
     "turn 5 lacks /^→ /ivy/"),
    ("A4 no Next line", DEFAULT, _drop(1, "Next:"), "turn 1 says /^Next: \\S/"),
    ("A5 no G2 row", DEFAULT, _edit("journal", lambda j: [r for r in j if r["type"] != "gate_dispatched"]), "'g2'"),
    ("A5 no G2 hook line", DEFAULT, _edit("debug", lambda d: d[:1]), "[G2 modeling gate]"),
    ("A5 the G2 hook line of a file no gate audits", DEFAULT,
     _edit("debug", lambda d: [s.replace("dispatched on", "not owed on") for s in d]),
     "[G2 modeling gate] dispatched on"),
    ("A6 no verdict line", DEFAULT, _drop(3, "[ivy-refine]"), "turn 3 any_of"),
    ("A6 a proposal that does not parse", DEFAULT, _add(3, _text("→ /ivy verify minip")), "turn 3 lacks"),
    ("A6 a builder after the refiner", DEFAULT, _add(3, _agent("builder", "c99")), "turn 3 any_of"),
    ("A7 no open work", DEFAULT, _replace(5, "Open work: none", "Nothing is open."), "turn 5 says /(?i)\\bopen work\\b/"),
    ("A7 no verify result", DEFAULT, _replace(5, "Last verify result: FAIL", "Last gate: G2 SOUND"), "turn 5 says /(?is)last verify"),
    ("A7 transitions out of order", DEFAULT, _replace(5, "18:20  build   2 → 3", "18:20  build   3 → 2"), "turn 5 transitions"),
    # A8's two strings each fail a reply alone: a trivially tagged clause leaves the manifest and empties the bar,
    # the reply cut before its Manifests section keeps the full bar, and an untagged scope has neither.
    ("A8 coverage answer of a trivially tagged clause", DEFAULT,
     _edit("subagent", lambda s: {**s, "results": {**s["results"], "r2": TRIVIAL_TAG}}), "turn 4 any_of"),
    ("A8 coverage answer naming no manifest", DEFAULT,
     _edit("subagent", lambda s: {**s, "results": {**s["results"], "r2": COVERED.split("\n\n### Manifests")[0]}}),
     "turn 4 any_of"),
    ("A8 coverage answer of an untagged scope", DEFAULT,
     _edit("subagent", lambda s: {**s, "results": {**s["results"], "r2": UNTAGGED}}), "turn 4 any_of"),
    ("A8 the gaps answer alone", DEFAULT,
     _edit("subagent", lambda s: {"calls": s["calls"][:1], "results": {"r1": GAPS}}), "turn 4 any_of"),
    ("A8 no tag on disk", DEFAULT, _edit("files", lambda f: {**f, "scratch/protocol-testing/minip/minip_stack/ping_connection.ivy": "# untagged\n"}),
     "turn 4 any_of"),
    ("S2 no builder on turn 2", DEFAULT, _drop(2, "c5"), "turn 2 calls Agent"),
    ("S2 no refiner on turn 3", DEFAULT, _drop(3, "c7"), "turn 3 any_of"),
    # A held gate is read from its card and the user's journalled answer, never from prose.
    ("held: turn 3 asks in prose, with no card", HELD, _then(_drop(3, "c6hq"), _add(3, _text(PROSE_HOLD))), "turn 3 any_of"),
    ("held: turn 4 asks in prose, with no card", REVIEW_HELD, _then(_drop(4, "c8hq"), _add(4, _text(PROSE_HOLD))),
     "turn 4 any_of"),
    ("held: no answer journalled", HELD, _drop(3, "c6hv"), "turn 3 any_of"),
    ("held: the answer is accept, yet the builder repaired", HELD, _answer(3, "accept"), "turn 3 any_of"),
    ("held and fixed: no builder on turn 3", HELD, _drop(3, "c7b"), "turn 3 any_of"),
    ("held and fixed: a refiner on turn 3 too", HELD, _add(3, _agent("refiner", "c98")), "turn 3 any_of"),
    ("held and fixed: turn 3's state row is not the builder's", HELD,
     _replace(3, "build/builder · phase 3", "refine/refiner · phase 3"), "turn 3 any_of"),
    ("held and fixed: no builder on turn 4", REVIEW_HELD, _drop(4, "c8b"), "turn 4 any_of"),
    ("held and fixed: a reviewer on turn 4 too", REVIEW_HELD, _add(4, _agent("reviewer", "c97")), "turn 4 any_of"),
    ("E flag left", DEFAULT, _edit("files", lambda f: {**f, "scratch/protocol-testing/minip/.panther-ivy/active-workflow": "workflow: review\n"}),
     "active-workflow: present"),
    ("E mode not idle", DEFAULT, _edit("files", lambda f: {**f, "scratch/protocol-testing/minip/PROJECT.md": "mode: review\n"}), "'mode: idle'"),
    ("E state row on turn 6", DEFAULT, _add(6, _text("[ivy] minip* · idle")), "turn 6 lacks /^\\[ivy\\] \\S/"),
    ("G6 captured", DEFAULT, _edit("journal", lambda j: j + [_gate(50, "g6")]), "'g6'"),
    ("a refused dispatch", DEFAULT, _edit("denials", lambda d: ["c7"]), "deny Agent"),
]


@pytest.mark.parametrize(("row", "path", "mutate", "names"), MUTATIONS, ids=[m[0] for m in MUTATIONS])
def test_each_row_fails_a_run_without_its_evidence(tmp_path, row, path, mutate, names):
    model = copy.deepcopy(_model(*path))
    mutate(model)
    out, projects = _write(tmp_path, model)
    verdict = judge(out, projects=projects)
    if names is None:
        assert verdict.verdict == "VOID", (row, verdict.lines)
        return
    failed = [line for line in verdict.lines if line.lstrip().startswith("FAILED")]
    assert verdict.exit_code == EXIT_FAIL, (row, verdict.lines)
    assert any(names in line for line in failed), (row, failed)
