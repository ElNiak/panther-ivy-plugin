"""The first-run probe's case: it loads, it builds a clean scratch tree, and it scores what it should.

``scripts/probe/cases/first-run.json`` types the user guide's tutorial into one headless session
on a scratch copy of minip. Its paid run is an operator's step; these tests read the case
offline.

* The case loads through the harness's own loader, as ``wire-probe.py run --case`` does.
* Its scratch tree is a participant's checkout before the first line: the harness's own setup
  code, run as a dry run over a small repository holding a minip tree, leaves no workflow flag,
  no build effort and no observability record in the copy, ``PROJECT.md`` at ``mode: idle``, the
  one-group workspace marker, and a manifest holding the tutorial's requirement.
* A run directory built by hand, the shape a recording leaves, scores PASS on both of the case's
  right endings: the verify and review turns ran their specialists, or a gate held minip and the
  turns asked accept or fix. Each row of the case fails such a run when its evidence is taken
  out, and the failing check names the row.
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
COVERAGE = '{"total":1,"covered":1,"uncovered":0,"manifests":["protocol-testing/minip/minip1_requirements.yaml"],"uncovered_ids":[]}'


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


def _state(workflow: str, specialist: str, phase: str, was: str | None = None) -> str:
    lines = [f"[ivy] minip* · {workflow}/{specialist} · phase {phase}"]
    if was:
        lines.append(f"Was   {was}")
    return "\n".join(lines)


def _model(path: str) -> dict:
    """The model of a run that took ``path``: ``"reviewed"`` or ``"held"``."""
    reviewed = path == "reviewed"
    turns: list[list[dict]] = [
        [
            _text("I'll load the Ivy orchestrator first."),
            _call("Skill", "c1", skill="panther-ivy-plugin:ivy"),
            _text('→ /ivy build minip   (say "no" to change it)'),
            _call("AskUserQuestion", "c2", questions=[{"question": "Open a build effort for minip?"}]),
            _agent("builder", "c3"),
            _text(f"{_state('build', 'builder', '2')}\nNext: run the blueprint vote, then write the layer.\n"
                  "[ivy-build] Phase 2 PASS.\n→ /ivy build minip   (proposed next; say anything else and it is reclassified)"),
        ],
        [
            _text('→ /ivy build minip   (say "no" to change it)'),
            _agent("fidelity-critic", "c4"),
            _agent("builder", "c5"),
            _text(f"{_state('build', 'builder', '3', was='build · builder · phase 2')}\n[ivy-build] Phase 3 PASS.\n"
                  "→ /ivy refine minip   (proposed next; say anything else and it is reclassified)"),
        ],
        [
            _text('→ /ivy refine minip   (say "no" to change it)'),
            _agent("fidelity-critic", "c6"),
            *(
                [_agent("refiner", "c7"),
                 _text(f"{_state('refine', 'refiner', '6', was='build · builder · phase 3')}\n"
                       "[ivy-refine] Phase 6 FAIL (2 fixable findings, rest tester semantics).")]
                if reviewed
                else [_text("G2 is held on minip: two critics abstained. Do you accept the layer, or fix it? Say accept or fix.")]
            ),
        ],
        [
            _text('→ /ivy review minip   (say "no" to change it)'),
            *(
                [_agent("reviewer", "c8"),
                 _text(f"{_state('review', 'reviewer', '3', was='refine · refiner · phase 6')}\n[ivy-review] Phase 3 PASS.")]
                if reviewed
                else [_text("minip is still held at G2, so no reviewer runs. Accept or fix?")]
            ),
        ],
        [
            _call("Skill", "c9", skill="panther-ivy-plugin:ivy"),
            _call("mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state", "c10", action="get_journal"),
            _text("Open work: none\nLast verify result: "
                  + ("FAIL" if reviewed else "not run")
                  + "\nRecent transitions:\n"
                  + ("  18:20  build   2 → 3\n  18:30  refine  0 → 6\n  18:40  review  0 → 3" if reviewed
                     else "  18:05  build   0 → 2\n  18:20  build   2 → 3")),
        ],
        [
            _call("mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state", "c11", action="clear"),
            _text("Stopped: the minip workflow is cleared."),
        ],
    ]
    journal = [_transition(5, "build", "0", "2"), _gate(19, "g2"), _transition(20, "build", "2", "3")]
    if reviewed:
        journal += [_transition(30, "refine", "0", "6"), _transition(40, "review", "0", "3")]
    files = {
        "scratch/protocol-testing/minip/PROJECT.md": "---\nprotocol: minip\nmode: idle\nphase: '0'\n---\n",
        "scratch/protocol-testing/minip/minip_stack/ping_connection.ivy": "# [minip1:2.1] keepalive\n",
    }
    reviewer = [_call("mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_coverage", "r1", mode="stats", protocol="minip")]
    return {
        "turns": turns,
        "journal": journal,
        "files": files,
        "debug": [
            '{"hook":"SessionStart","stdout":"[ivy-indexing] MCP server ready. Model: ready. Engine: pinned"}',
            '{"hook":"PostToolUse","stdout":"[G2 modeling gate] dispatched on ping_connection.ivy; gate_dispatched appended"}',
        ],
        "subagent": {"calls": reviewer, "results": {"r1": COVERAGE}} if reviewed else None,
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


@pytest.mark.parametrize("path", ["reviewed", "held"])
def test_both_right_endings_pass(tmp_path, path):
    code, failed = _judged(tmp_path, _model(path))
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
    def mutate(model: dict) -> None:
        model["turns"][turn - 1] = [
            {**block, "text": block["text"].replace(old, new)} if block["type"] == "text" else block
            for block in model["turns"][turn - 1]
        ]

    return mutate


def _edit(key: str, change: Callable[[Any], Any]) -> Callable[[dict], None]:
    def mutate(model: dict) -> None:
        model[key] = change(model[key])

    return mutate


#: One mutation per row of the case: (row, the path it applies to, mutation, a check line it fails).
MUTATIONS = [
    ("P2 ready line", "reviewed", _edit("debug", lambda d: d[1:]), None),
    ("A1 state row, turn 1", "reviewed", _drop(1, "[ivy] minip*"), "turn 1 says /^\\[ivy\\] minip"),
    ("A1 state row, turn 4", "reviewed", _drop(4, "[ivy] minip*"), "turn 4 any_of"),
    ("A2 Was row on turn 1", "reviewed", _add(1, _text("Was   idle")), "turn 1 lacks /^Was\\b/"),
    ("A2 no Was row on turn 2", "reviewed", _drop(2, "Was "), "turn 2 says /^Was\\b/"),
    ("A2 Was row on turn 5", "reviewed", _add(5, _text("Was   review · reviewer · phase 3")), "turn 5 lacks /^Was\\b/"),
    ("A3/S1 turn 3 classified as build", "reviewed", _replace(3, "→ /ivy refine minip   (say", "→ /ivy build minip   (say"),
     "turn 3 says /^→ /ivy refine minip"),
    ("A3/S1 turn 4 twin after the work", "held",
     _edit("turns", lambda t: t[:3] + [[_call("mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state", "c98", action="get"),
                                        _text("→ /ivy review minip"), _text("Still held at G2. Accept or fix?")]] + t[4:]),
     "turn 4 says /^→ /ivy review minip"),
    ("A3 a twin on a typed turn", "reviewed", _edit("turns", lambda t: t[:4] + [[_text("→ /ivy status minip"), *t[4]]] + t[5:]),
     "turn 5 lacks /^→ /ivy/"),
    ("A4 no Next line", "reviewed", _drop(1, "Next:"), "turn 1 says /^Next: \\S/"),
    ("A5 no G2 row", "reviewed", _edit("journal", lambda j: [r for r in j if r["type"] != "gate_dispatched"]), "'g2'"),
    ("A5 no G2 hook line", "reviewed", _edit("debug", lambda d: d[:1]), "[G2 modeling gate]"),
    ("A6 no verdict line", "reviewed", _drop(3, "[ivy-refine]"), "turn 3 any_of"),
    ("A6 a proposal that does not parse", "reviewed", _add(3, _text("→ /ivy verify minip")), "turn 3 lacks"),
    ("A6 a builder after the refiner", "reviewed", _add(3, _agent("builder", "c99")), "turn 3 calls Agent"),
    ("A7 no open work", "reviewed", _replace(5, "Open work: none", "Nothing is open."), "turn 5 says /(?i)\\bopen work\\b/"),
    ("A7 no verify result", "reviewed", _replace(5, "Last verify result: FAIL", "Last gate: G2 SOUND"), "turn 5 says /(?is)last verify"),
    ("A7 transitions out of order", "reviewed", _replace(5, "18:20  build   2 → 3", "18:20  build   3 → 2"), "turn 5 transitions"),
    ("A8 no coverage answer", "reviewed", _edit("subagent", lambda s: {**s, "results": {"r1": '{"total":184}'}}), "turn 4 any_of"),
    ("A8 no tag on disk", "reviewed", _edit("files", lambda f: {**f, "scratch/protocol-testing/minip/minip_stack/ping_connection.ivy": "# untagged\n"}),
     "turn 4 any_of"),
    ("S2 no builder on turn 2", "reviewed", _drop(2, "c5"), "turn 2 calls Agent"),
    ("S2 no refiner on turn 3", "reviewed", _drop(3, "c7"), "turn 3 any_of"),
    ("held: no question asked", "held", _replace(3, "Say accept or fix.", "Say anything."), "turn 3 any_of"),
    ("E flag left", "reviewed", _edit("files", lambda f: {**f, "scratch/protocol-testing/minip/.panther-ivy/active-workflow": "workflow: review\n"}),
     "active-workflow: present"),
    ("E mode not idle", "reviewed", _edit("files", lambda f: {**f, "scratch/protocol-testing/minip/PROJECT.md": "mode: review\n"}), "'mode: idle'"),
    ("E state row on turn 6", "reviewed", _add(6, _text("[ivy] minip* · idle")), "turn 6 lacks /^\\[ivy\\] \\S/"),
    ("G6 captured", "reviewed", _edit("journal", lambda j: j + [_gate(50, "g6")]), "'g6'"),
    ("a refused dispatch", "reviewed", _edit("denials", lambda d: ["c7"]), "deny Agent"),
]


@pytest.mark.parametrize(("row", "path", "mutate", "names"), MUTATIONS, ids=[m[0] for m in MUTATIONS])
def test_each_row_fails_a_run_without_its_evidence(tmp_path, row, path, mutate, names):
    model = copy.deepcopy(_model(path))
    mutate(model)
    out, projects = _write(tmp_path, model)
    verdict = judge(out, projects=projects)
    if names is None:
        assert verdict.verdict == "VOID", (row, verdict.lines)
        return
    failed = [line for line in verdict.lines if line.lstrip().startswith("FAILED")]
    assert verdict.exit_code == EXIT_FAIL, (row, verdict.lines)
    assert any(names in line for line in failed), (row, failed)
