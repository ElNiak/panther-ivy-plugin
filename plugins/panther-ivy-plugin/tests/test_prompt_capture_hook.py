"""``record/prompt-capture.py``: the prompt a model was given is kept whole.

A determination that cites an AI output must cite the prompt that produced it
beside it. The text a hook sees is the user's prompt for the turn
(UserPromptSubmit) and a plugin specialist's or critic's dispatch prompt (the
Agent call's PreToolUse). This hook keeps each as a preserved output of the
``prompt`` sub-kind, in the home whose workflow flag the payload's session
owns, and in no other. What is pinned here:

* a prompt is written whole, named by the SHA-256 of its UTF-8 bytes, under
  ``<home>/.panther-ivy/preserved/prompt/``, and the line says where;
* a session that owns no flag, or a payload naming no session, keeps nothing,
  and the line says why; a peer's flag is not this session's;
* of the dispatches, only a specialist's or a critic's prompt is kept, and it
  is ``tool_input.prompt`` alone;
* an empty prompt keeps nothing;
* the hook never denies and never speaks to the model.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "record" / "prompt-capture.py"
SID = "4c1e8a2b-7d3f-4e90-b6a5-2f8c9d0e1b47"
PEER = "0b9d7c6e-1a2f-4b3c-8d4e-5f6a7b8c9d0e"


def _home(tmp_path: Path, name: str = "bgp") -> Path:
    home = tmp_path / "protocol-testing" / name
    (home / ".panther-ivy").mkdir(parents=True, exist_ok=True)
    return home


def _own_flag(home: Path, session_id: str = SID) -> None:
    now = datetime.now(timezone.utc).isoformat()
    (home / ".panther-ivy" / "active-workflow").write_text(
        yaml.safe_dump(
            {
                "workflow": "refine",
                "phase": "1",
                "started": now,
                "last_activity": now,
                "session_id": session_id,
            }
        )
    )


def _store(home: Path) -> Path:
    return home / ".panther-ivy" / "preserved" / "prompt"


def _kept(home: Path) -> list[Path]:
    store = _store(home)
    return sorted(store.iterdir()) if store.exists() else []


def _run(tmp_path: Path, payload: dict, event: str) -> dict:
    (tmp_path / "protocol-testing").mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["IVY_OBSERVABILITY_DIR"] = str(tmp_path / "obs")
    env["TMPDIR"] = str(tmp_path)
    proc = subprocess.run(
        [sys.executable, str(HOOK), "--event", event],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _prompt_payload(prompt: object = "verify bgp_connection.ivy", session_id: str | None = SID) -> dict:
    payload: dict = {"hook_event_name": "UserPromptSubmit", "prompt": prompt}
    if session_id is not None:
        payload["session_id"] = session_id
    return payload


def _agent_payload(subagent_type: str, prompt: object = "Dispatch: verify the model.") -> dict:
    return {
        "session_id": SID,
        "hook_event_name": "PreToolUse",
        "tool_name": "Agent",
        "tool_use_id": "toolu_01",
        "tool_input": {
            "description": "refine bgp",
            "subagent_type": subagent_type,
            "prompt": prompt,
        },
    }


def _message(out: dict) -> str:
    return out.get("systemMessage", "")


def _assert_never_speaks_to_the_model(out: dict) -> None:
    specific = out.get("hookSpecificOutput") or {}
    assert "additionalContext" not in specific
    assert "permissionDecision" not in specific


# --- UserPromptSubmit ---------------------------------------------------------------


def test_the_users_prompt_is_kept_in_the_home_this_session_owns(tmp_path):
    home = _home(tmp_path)
    _own_flag(home)
    prompt = "verify bgp_connection.ivy — the hold timer"
    out = _run(tmp_path, _prompt_payload(prompt), "UserPromptSubmit")
    data = prompt.encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()
    assert [p.name for p in _kept(home)] == [digest]
    assert (_store(home) / digest).read_bytes() == data
    message = _message(out)
    assert message.startswith(f"[ivy-prompt] recorded 1 prompt ({len(data)} B) to ")
    assert str(_store(home) / digest) in message
    _assert_never_speaks_to_the_model(out)


def test_a_session_that_owns_no_flag_keeps_nothing_and_says_why(tmp_path):
    home = _home(tmp_path)
    out = _run(tmp_path, _prompt_payload(), "UserPromptSubmit")
    assert _kept(home) == []
    assert "prompt not preserved (this session owns no workflow flag)" in _message(out)


def test_a_peers_flag_is_not_this_sessions_home(tmp_path):
    home = _home(tmp_path)
    _own_flag(home, PEER)
    out = _run(tmp_path, _prompt_payload(), "UserPromptSubmit")
    assert _kept(home) == []
    assert "this session owns no workflow flag" in _message(out)


def test_a_payload_naming_no_session_keeps_nothing(tmp_path):
    home = _home(tmp_path)
    _own_flag(home)
    out = _run(tmp_path, _prompt_payload(session_id=None), "UserPromptSubmit")
    assert _kept(home) == []
    # The hook's own clause: the outcome record's warning on the same line
    # names a sessionless payload too, in other words.
    assert (
        "[ivy-noop] the hook input names no session — prompt not preserved" in _message(out)
    )


@pytest.mark.parametrize("prompt", ["", None])
def test_an_empty_prompt_keeps_nothing(tmp_path, prompt):
    home = _home(tmp_path)
    _own_flag(home)
    out = _run(tmp_path, _prompt_payload(prompt), "UserPromptSubmit")
    assert _kept(home) == []
    assert "the prompt is empty" in _message(out)


# --- PreToolUse on Agent -------------------------------------------------------------


@pytest.mark.parametrize(
    "subagent_type",
    ["panther-ivy-plugin:ivy-refiner-agent", "panther-ivy-plugin:g-fidelity-critic"],
)
def test_a_specialists_or_critics_dispatch_prompt_is_kept(tmp_path, subagent_type):
    home = _home(tmp_path)
    _own_flag(home)
    prompt = "Dispatch: verify the model.\n<dispatch-context>…</dispatch-context>"
    out = _run(tmp_path, _agent_payload(subagent_type, prompt), "PreToolUse")
    data = prompt.encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()
    # tool_input.prompt alone: not the description, not the agent's name.
    assert [p.name for p in _kept(home)] == [digest]
    assert (_store(home) / digest).read_bytes() == data
    assert _message(out).startswith(f"[ivy-prompt] recorded 1 prompt ({len(data)} B) to ")
    _assert_never_speaks_to_the_model(out)


@pytest.mark.parametrize(
    ("subagent_type", "kind"),
    [
        ("panther-ivy-plugin:ivy-readback-auditor", "auditor"),
        ("Explore", "non-plugin"),
        ("pr-review-toolkit:code-reviewer", "non-plugin"),
    ],
)
def test_any_other_dispatch_keeps_nothing_and_names_the_kind(tmp_path, subagent_type, kind):
    home = _home(tmp_path)
    _own_flag(home)
    out = _run(tmp_path, _agent_payload(subagent_type), "PreToolUse")
    assert _kept(home) == []
    message = _message(out)
    assert f"{kind} agent" in message
    assert "not preserved" in message
    _assert_never_speaks_to_the_model(out)


@pytest.mark.parametrize(
    "tool_input",
    [
        {"description": "search", "prompt": "Find X."},
        {"description": "search", "subagent_type": "   ", "prompt": "Find X."},
    ],
)
def test_a_dispatch_naming_no_type_names_the_default_agent(tmp_path, tool_input):
    home = _home(tmp_path)
    _own_flag(home)
    payload = _agent_payload("")
    payload["tool_input"] = tool_input
    out = _run(tmp_path, payload, "PreToolUse")
    assert _kept(home) == []
    message = _message(out)
    assert (
        "prompt not preserved (general-purpose is a non-plugin agent; only a "
        "specialist's or a critic's dispatch prompt is kept)"
    ) in message
    assert "absent" not in message
    _assert_never_speaks_to_the_model(out)


def test_an_empty_dispatch_prompt_keeps_nothing(tmp_path):
    home = _home(tmp_path)
    _own_flag(home)
    out = _run(
        tmp_path, _agent_payload("panther-ivy-plugin:g-plan-critic", ""), "PreToolUse"
    )
    assert _kept(home) == []
    assert "the prompt is empty" in _message(out)


def test_three_identical_critic_dispatches_keep_one_file(tmp_path):
    home = _home(tmp_path)
    _own_flag(home)
    payload = _agent_payload("panther-ivy-plugin:g-fidelity-critic", "judge G2 " * 5000)
    with ThreadPoolExecutor(3) as pool:
        outs = list(pool.map(lambda _: _run(tmp_path, payload, "PreToolUse"), range(3)))
    assert len(_kept(home)) == 1
    assert [p.name for p in _store(home).parent.rglob("*.tmp")] == []
    for out in outs:
        assert _message(out).startswith("[ivy-prompt] recorded 1 prompt (")
