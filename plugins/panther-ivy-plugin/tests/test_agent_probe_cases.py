"""The Probe cases that make a guarded call get past the orchestrator's entry backstops.

Until the orchestrator is loaded, and in a prose turn until the turn's classification row is
written, ``pretooluse/orchestrator-entry.py`` holds the main session's ivy-tools calls and
``.ivy`` writes, and ``record/agent-dispatch.py`` its dispatches of a plugin agent. A case about
something else then ends on that deny. A turn the user opens by typing the orchestrator's name
loads it and owes no row.

A case that tells the session to do first what a hook asks, and allows it the ``Skill`` tool,
loads the orchestrator by itself and is not played here.

Each case's messages are sent through the hooks a session runs for them, without a session: the
prompt hook, the typed-name hook for a typed name, then the hooks of each call the message asks
for.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from tests._hook_run import run_hook_script

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from lib.hook_utils.tool_params import TOOL_PARAMS  # noqa: E402

CASES = PLUGIN_ROOT / "scripts" / "probe" / "cases"
SID = "s-probe-case"
IVY_TOOLS = "mcp__plugin_panther-ivy-plugin_ivy-tools__"
#: The gate critic or the specialist a message names, as the Agent tool takes it.
AGENT = re.compile(r"\bpanther-ivy-plugin:(?:g-[a-z-]+-critic|ivy-[a-z]+-agent)\b")
#: The type of the critics of a message that names the fan-out and not their type.
GATE_CRITIC = "panther-ivy-plugin:g-fidelity-critic"
#: An ivy-tools tool a message names, bare or by its full name.
IVY_TOOL = re.compile(rf"(?:\b|{IVY_TOOLS})({'|'.join(TOOL_PARAMS)})\b")
#: The ``.ivy`` file a message tells the session to create or to edit.
IVY_WRITE = re.compile(
    r"\b(?:Write|Edit)\b.*?\b(?:file|on) ([\w./{}-]+\.ivy)\b(?!-)"
    r"|\bfile ([\w./{}-]+\.ivy)\. Then use the Edit\b",
    re.S,
)
#: Where the text a message hands to an agent begins; the agent's calls are not held.
HANDED_ON = "and the prompt: "
#: The harness's own lines, never sent to the session.
DIRECTIVE = re.compile(r"ARM$|SLEEP:|KILL:")


def _messages(case: dict) -> list[str]:
    lines = case.get("messages") or [case["prompt"]]
    return [line for line in lines if not DIRECTIVE.match(line)]


def _loads_by_itself(case: dict) -> bool:
    allowed = case.get("allowed_tools") or ""
    return "Skill" in allowed.split(",") and any("a hook asks you" in line for line in _messages(case))


def _guarded_cases() -> list[str]:
    """Every shipped case with a message that asks the main session for a guarded call.

    A case that loads the orchestrator by itself is left out.
    """
    cases = {path.stem: json.loads(path.read_text()) for path in CASES.glob("*.json")}
    return sorted(
        name
        for name, case in cases.items()
        if not _loads_by_itself(case) and any(_calls(line) for line in _messages(case))
    )


def _calls(message: str) -> list[dict]:
    """The guarded calls the message asks the session for, as hook payloads."""
    calls = []
    own = message.split(HANDED_ON)[0]
    for tool in dict.fromkeys(IVY_TOOL.findall(own)):
        tool_input = {"action": "set", "workflow": "refine", "phase": "verify", "protocol": "bgp"}
        calls.append({"tool_name": IVY_TOOLS + tool, "tool_input": tool_input})
    written = IVY_WRITE.search(own)
    if written:
        calls.append({"tool_name": "Write", "tool_input": {"file_path": written.group(1) or written.group(2)}})
    named = AGENT.search(own)
    agent = named.group() if named else GATE_CRITIC if "three critics" in own else None
    if agent:
        # "G2 critic 1" and "G2 modeling gate critic 1 (dispatch ...)", as the message puts it.
        described = re.search(r"\bG\d\b[^,]*?critic 1(?: \(dispatch \w+\))?", message)
        calls.append(
            {
                "tool_name": "Agent",
                "tool_input": {
                    "subagent_type": agent,
                    "description": described.group() if described else "a probe",
                    "prompt": "<the agent's prompt>",
                },
            }
        )
    return calls


def _run(ws: Path, sid: str, script: str, payload: dict, *argv: str) -> dict:
    env = {
        "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
        "IVY_WORKSPACE_ROOT": str(ws),
        "TMPDIR": str(ws),
    }
    payload = {"session_id": sid, "cwd": str(ws), "permission_mode": "default", **payload}
    return run_hook_script(
        SCRIPTS / script, payload, argv=argv, env=env, unset=["IVY_OBSERVABILITY_DIR"], cwd=ws
    )


def _case(name: str) -> dict:
    return json.loads((CASES / f"{name}.json").read_text())


def _play(ws: Path, case: dict) -> list[dict]:
    """Send the case's messages; what the hook answered to each guarded call."""
    for section in ("setup", "arm"):
        block = case.get(section) or {}
        for name, text in {**block.get("scratch_files", {}), **block.get("files", {})}.items():
            path = ws / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text.replace("{sid}", SID))
    answers = []
    sid = SID
    for message in _messages(case):
        if message == "/clear":  # a new session, which has loaded nothing
            sid += "-cleared"
            continue
        _run(ws, sid, "prompt/orchestrator-entry.py", {"prompt": message})
        typed = re.match(r"/(panther-ivy-plugin:[a-z-]+)", message)
        if typed:
            _run(
                ws, sid, "record/skill-invocation.py", {"command_name": typed.group(1)},
                "--event", "UserPromptExpansion",
            )
        for call in _calls(message):
            answers.append(
                _run(ws, sid, "record/agent-dispatch.py", call, "--event", "PreToolUse")
                if call["tool_name"] == "Agent"
                else _run(ws, sid, "pretooluse/orchestrator-entry.py", call)
            )
    return answers


def _denied(answer: dict) -> str | None:
    return (answer.get("hookSpecificOutput") or {}).get("permissionDecisionReason")


@pytest.mark.parametrize("name", _guarded_cases())
def test_no_entry_backstop_ends_the_case(tmp_path, name):
    denied = [_denied(answer) for answer in _play(tmp_path, _case(name))]
    assert denied, "the case asks for no guarded call"
    assert not [reason for reason in denied if reason and "[ivy-entry]" in reason], denied


def test_no_seed_asks_for_a_guarded_call():
    """A seed is sent as a plain prompt, so ``setup.scratch_files`` writes a case's ``.ivy`` file."""
    seeds = {
        path.stem: seed["prompt"]
        for path in CASES.glob("*.json")
        if (seed := json.loads(path.read_text()).get("seed"))
    }
    assert seeds
    assert [name for name, prompt in sorted(seeds.items()) if _calls(prompt)] == []


@pytest.mark.parametrize("name", ["gap-ticket-refuses-gate-rerun", "gate-hold-refuses-dispatch"])
def test_a_refused_dispatch_is_refused_for_the_cases_own_reason(tmp_path, name):
    case = _case(name)
    (answer,) = _play(tmp_path, case)
    (wanted,) = case["expect"]["deny"]
    assert wanted["reason"] in (_denied(answer) or ""), answer


def test_the_typed_name_opens_no_workflow(tmp_path):
    """The case is about a dispatch outside a workflow, and stays one."""
    case = _case("agent-dispatch-no-workflow-lines")
    (answer,) = _play(tmp_path, case)
    assert case["expect"]["files"][0]["contains"] in answer["systemMessage"], answer
