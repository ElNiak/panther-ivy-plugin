"""``lib/ai_stamp.py``: which models produced an act, read from the session's transcript.

The stamp is computed by a hook, the only writer that can reach the transcript. What is pinned:

* the transcript read: the payload's own file, or a subagent's file beside it named by
  ``agent_id``;
* the issuing row is the assistant row holding the call's ``tool_use_id``, and its
  ``message.model`` and ``version`` are read;
* the models are the issuer plus every advisor that answered in the same turn, read from
  ``message.usage.iterations``; an advisor of an earlier turn is not counted, and a tool
  result does not end the turn;
* the read starts from the file's tail and grows until it finds the row and the turn's start;
* one subagent's advisors are read over its whole run, and a run longer than the read
  says so;
* a row not on disk is waited for, briefly, and then the stamp is partial and says so, with
  the Claude Code version of the newest earlier row that holds one, and nothing else of it;
* a caller that knows the act's models itself waits for no row;
* the plugin's version, commit and dirty flag, and a root that is not a checkout.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SCRIPTS = Path(__file__).resolve().parent.parent / "hooks" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from lib import ai_stamp  # noqa: E402

SID = "0123abcd-4567-489a-bcde-f0123456789a"
CALL = "toolu_01ABCDEFGHIJ"
OPUS = "claude-opus-5-5"
FABLE = "claude-fable-5-1"


@pytest.fixture(autouse=True)
def _no_checkout_above(tmp_path, monkeypatch):
    """Keep git's search for a repository inside the test's own directory."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))


def _prompt(text: str = "go") -> dict:
    return {"type": "user", "message": {"role": "user", "content": text}}


def _tool_result(call: str) -> dict:
    return {
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": call, "content": "ok"}],
        },
    }


def _assistant(*, call: str | None = None, model: str = OPUS, advisor: str | None = None) -> dict:
    content: list[dict] = [{"type": "text", "text": "thinking aloud"}]
    if call is not None:
        content = [{"type": "tool_use", "id": call, "name": "mcp__x__ivy_workflow_state", "input": {}}]
    usage: dict = {"input_tokens": 1}
    if advisor is not None:
        usage["iterations"] = [
            {"type": "message", "input_tokens": 1},
            {"type": "advisor_message", "input_tokens": 9, "model": advisor},
        ]
    return {
        "type": "assistant",
        "version": "2.1.296",
        "message": {"role": "assistant", "model": model, "content": content, "usage": usage},
    }


def _write(path: Path, rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def _payload(transcript: Path, **extra) -> dict:
    payload = {"session_id": SID, "transcript_path": str(transcript), "tool_use_id": CALL}
    payload.update(extra)
    return payload


# --- the transcript file ---------------------------------------------------------


def test_the_main_sessions_file_is_the_payloads_own(tmp_path):
    path = tmp_path / f"{SID}.jsonl"
    assert ai_stamp.transcript_file(_payload(path)) == path


def test_a_subagents_file_sits_beside_it_under_the_session(tmp_path):
    path = tmp_path / f"{SID}.jsonl"
    assert ai_stamp.transcript_file(_payload(path, agent_id="a5555555555555555")) == (
        tmp_path / SID / "subagents" / "agent-a5555555555555555.jsonl"
    )


def test_no_transcript_path_names_no_file():
    assert ai_stamp.transcript_file({"session_id": SID, "tool_use_id": CALL}) is None


# --- the models of the turn ----------------------------------------------------------


def test_the_issuers_model_and_version_are_read(tmp_path):
    path = _write(tmp_path / "t.jsonl", [_prompt(), _assistant(call=CALL)])
    found = ai_stamp.find_issuing_turn(path, CALL, wait_s=0)
    assert found == ai_stamp.Turn(models=(OPUS,), claude_code_version="2.1.296")


def test_an_advisor_in_the_same_turn_is_counted_once(tmp_path):
    path = _write(
        tmp_path / "t.jsonl",
        [
            _prompt(),
            _assistant(advisor=FABLE),
            _assistant(advisor=FABLE),
            _tool_result("toolu_other"),
            _assistant(call=CALL),
        ],
    )
    found = ai_stamp.find_issuing_turn(path, CALL, wait_s=0)
    assert found is not None and found.models == (OPUS, FABLE)


def test_an_advisor_of_an_earlier_turn_is_not_counted(tmp_path):
    path = _write(
        tmp_path / "t.jsonl",
        [_prompt("first"), _assistant(advisor=FABLE), _prompt("second"), _assistant(call=CALL)],
    )
    found = ai_stamp.find_issuing_turn(path, CALL, wait_s=0)
    assert found is not None and found.models == (OPUS,)


def test_the_read_grows_from_the_tail_until_the_turn_starts(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_stamp, "TAIL_START_BYTES", 512)
    filler = [_tool_result(f"toolu_{n:04d}") for n in range(200)]
    path = _write(
        tmp_path / "t.jsonl",
        [_prompt(), _assistant(advisor=FABLE), *filler, _assistant(call=CALL), *filler[:3]],
    )
    assert path.stat().st_size > 20 * 512
    found = ai_stamp.find_issuing_turn(path, CALL, wait_s=0)
    assert found is not None and found.models == (OPUS, FABLE)


def test_a_row_not_on_disk_is_waited_for(tmp_path):
    path = _write(tmp_path / "t.jsonl", [_prompt()])

    def land() -> None:
        time.sleep(0.15)
        with path.open("a") as f:
            f.write(json.dumps(_assistant(call=CALL)) + "\n")

    writer = threading.Thread(target=land)
    writer.start()
    found = ai_stamp.find_issuing_turn(path, CALL, wait_s=2.0)
    writer.join()
    assert found is not None and found.models == (OPUS,)


def test_a_row_never_written_ends_the_wait(tmp_path):
    path = _write(tmp_path / "t.jsonl", [_prompt()])
    started = time.monotonic()
    assert ai_stamp.find_issuing_turn(path, CALL, wait_s=0.3) is None
    assert time.monotonic() - started < 1.5


# --- the advisors inside one subagent ------------------------------------------------


def test_every_advisor_of_a_subagents_run_is_read_whatever_the_turn(tmp_path):
    path = _write(
        tmp_path / "agent-a1.jsonl",
        [
            _prompt("first"),
            _assistant(advisor=FABLE),
            _prompt("again"),
            _assistant(advisor="claude-other"),
            _assistant(advisor=FABLE),
        ],
    )
    assert ai_stamp.advisors_inside(path) == ((FABLE, "claude-other"), True)


def test_a_subagents_run_longer_than_the_read_says_so(tmp_path, monkeypatch):
    rows = [_assistant(advisor=FABLE), *(_assistant() for _ in range(20))]
    path = _write(tmp_path / "agent-a1.jsonl", rows)
    monkeypatch.setattr(ai_stamp, "TAIL_CAP_BYTES", 1024)
    assert ai_stamp.advisors_inside(path) == ((), False)


def test_a_subagents_transcript_that_is_not_there_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        ai_stamp.advisors_inside(tmp_path / "agent-a1.jsonl")


# --- the call's input as issued ------------------------------------------------------


def _issuing(call: str, call_input: object) -> dict:
    row = _assistant(call=call)
    row["message"]["content"][0]["input"] = call_input
    return row


def test_the_calls_input_is_read_from_its_issuing_row(tmp_path):
    issued = {"questions": [{"question": "Q?", "multiSelect": False}], "metadata": {"source": "{}"}}
    path = _write(
        tmp_path / "t.jsonl",
        [_prompt(), _issuing(CALL, issued), _tool_result(CALL), _issuing("toolu_later", {"x": 1})],
    )
    assert ai_stamp.find_call_input(path, CALL, wait_s=0) == issued


def test_the_input_needs_no_turn_start_in_the_tail(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_stamp, "TAIL_START_BYTES", 512)
    filler = [_tool_result(f"toolu_{n:04d}") for n in range(200)]
    path = _write(tmp_path / "t.jsonl", [_prompt(), *filler, _issuing(CALL, {"k": "v"})])
    assert path.stat().st_size > 20 * 512
    assert ai_stamp.find_call_input(path, CALL, wait_s=0) == {"k": "v"}


def test_a_block_with_no_object_input_reads_as_empty(tmp_path):
    path = _write(tmp_path / "t.jsonl", [_prompt(), _issuing(CALL, "not an object")])
    assert ai_stamp.find_call_input(path, CALL, wait_s=0) == {}


def test_a_call_never_written_has_no_input(tmp_path):
    path = _write(tmp_path / "t.jsonl", [_prompt()])
    started = time.monotonic()
    assert ai_stamp.find_call_input(path, CALL, wait_s=0.3) is None
    assert time.monotonic() - started < 1.5


# --- the plugin's identity -------------------------------------------------------------


def _git(root: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@e")
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True, env=env
    ).stdout.strip()


def _plugin(root: Path, version: str = "1.2.3") -> Path:
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": version}))
    return root


def test_a_checkout_names_its_commit_and_dirt(tmp_path):
    root = _plugin(tmp_path / "repo")
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    head = _git(root, "rev-parse", "HEAD")

    clean = ai_stamp.plugin_identity(root)
    assert (clean.version, clean.commit, clean.dirty, clean.not_a_checkout) == (
        "1.2.3", head, False, False)

    (root / "new.py").write_text("x = 1\n")
    assert ai_stamp.plugin_identity(root).dirty is True


def test_a_root_outside_any_checkout_says_so(tmp_path):
    root = _plugin(tmp_path / "installed")
    identity = ai_stamp.plugin_identity(root)
    assert identity.version == "1.2.3"
    assert identity.commit is None and identity.not_a_checkout is True


def test_a_missing_manifest_is_a_gap(tmp_path):
    identity = ai_stamp.plugin_identity(tmp_path)
    assert identity.version is None
    assert any("plugin.json" in gap for gap in identity.gaps)


SNAP_SHA = "dd29f8029f3058e83b1d94ac6b701e7cc936ab27"


def _snapshot_in_a_checkout(tmp_path: Path, manifest: str | None) -> Path:
    """A session snapshot inside an enclosing repository, as the launcher lays it out.

    The snapshot is an export, not a checkout, so ``git`` run in it would answer for the
    enclosing repository: its commit, and dirty with the untracked snapshot. A stamp that
    names the snapshot's commit, clean, therefore did not ask ``git``.
    """
    outer = tmp_path / "panther"
    outer.mkdir()
    (outer / "README").write_text("outer\n")
    _git(outer, "init", "-q")
    _git(outer, "add", ".")
    _git(outer, "commit", "-q", "-m", "outer")
    root = _plugin(outer / ".plugin-snapshots" / SNAP_SHA)
    if manifest is not None:
        (root / ".session-snapshot.json").write_text(manifest)
    return root


def test_a_snapshot_names_its_own_commit_not_the_enclosing_repository(tmp_path):
    root = _snapshot_in_a_checkout(tmp_path, json.dumps({"sha": SNAP_SHA}))
    identity = ai_stamp.plugin_identity(root)
    assert (identity.version, identity.commit, identity.dirty, identity.not_a_checkout) == (
        "1.2.3", SNAP_SHA, False, False)
    assert identity.gaps == ()


def test_a_snapshot_stamp_is_clean_and_names_no_checkout_gap(tmp_path):
    path = _write(tmp_path / "t.jsonl", [_prompt(), _assistant(call=CALL)])
    root = _snapshot_in_a_checkout(tmp_path, json.dumps({"sha": SNAP_SHA}))
    result = ai_stamp.compute_ai_stamp(_payload(path), root, wait_s=0)
    assert result.stamp["plugin_commit"] == SNAP_SHA
    assert result.stamp["plugin_dirty"] is False
    assert "plugin_not_a_checkout" not in result.stamp


@pytest.mark.parametrize(
    ("manifest", "why"),
    [
        ("{not json", "could not be read"),
        (json.dumps({"sha": "0" * 40}), "names commit 0000000"),
    ],
)
def test_a_snapshot_whose_identity_cannot_be_read_names_no_commit_and_says_why(
    tmp_path, manifest, why
):
    # A fallback to git would name the enclosing repository's commit here.
    root = _snapshot_in_a_checkout(tmp_path, manifest)
    identity = ai_stamp.plugin_identity(root)
    assert identity.commit is None and identity.dirty is None
    assert identity.not_a_checkout is False
    assert any(".session-snapshot.json" in gap and why in gap for gap in identity.gaps), (
        identity.gaps)


# --- the whole stamp ---------------------------------------------------------------------


def test_the_stamp_has_the_schema_shape(tmp_path):
    path = _write(tmp_path / "t.jsonl", [_prompt(), _assistant(call=CALL, advisor=FABLE)])
    root = _plugin(tmp_path / "installed")
    result = ai_stamp.compute_ai_stamp(_payload(path), root, wait_s=0)
    assert result.stamp == {
        "models": [OPUS, FABLE],
        "claude_code_version": "2.1.296",
        "plugin_version": "1.2.3",
        "plugin_commit": None,
        "plugin_not_a_checkout": True,
    }
    assert result.gaps == ()


def test_a_stamp_without_its_row_is_partial_and_says_so(tmp_path):
    path = _write(tmp_path / "t.jsonl", [_prompt()])
    root = _plugin(tmp_path / "installed")
    result = ai_stamp.compute_ai_stamp(_payload(path), root, wait_s=0.1)
    assert result.stamp["models"] == [] and result.stamp["claude_code_version"] is None
    assert any(CALL in gap for gap in result.gaps)


def _of_version(row: dict, version: str | None) -> dict:
    """The row as the Claude Code of ``version`` wrote it; ``None`` leaves the version out."""
    return {**{key: value for key, value in row.items() if key != "version"},
            **({"version": version} if version is not None else {})}


#: A transcript whose call row has not landed: another turn's rows, by two versions, then a
#: row that holds none.
_NOT_LANDED = [
    _of_version(_prompt("first"), "2.1.100"),
    _of_version(_assistant(advisor=FABLE), "2.1.200"),
    _of_version(_prompt("second"), "2.1.300"),
    {"type": "queue-operation", "operation": "enqueue"},
]


def test_a_stamp_without_its_row_takes_the_version_of_the_newest_earlier_row(tmp_path):
    path = _write(tmp_path / "t.jsonl", _NOT_LANDED)
    result = ai_stamp.compute_ai_stamp(_payload(path), _plugin(tmp_path / "installed"), wait_s=0)
    assert result.stamp["claude_code_version"] == "2.1.300"
    assert result.stamp["models"] == [], "an earlier row's model did not make this act"
    (gap,) = result.gaps
    assert CALL in gap and "2.1.300" in gap, gap


def test_the_version_is_sought_further_back_than_the_first_read(tmp_path):
    """One row can be longer than the whole first read of the transcript's end."""
    long = {"type": "attachment", "text": "x" * (ai_stamp.TAIL_START_BYTES + 1)}
    path = _write(tmp_path / "t.jsonl", [*_NOT_LANDED, long])
    result = ai_stamp.compute_ai_stamp(_payload(path), _plugin(tmp_path / "installed"), wait_s=0)
    assert result.stamp["claude_code_version"] == "2.1.300"


@pytest.mark.parametrize("held", ["", None, 2, ["2.1.300"]])
def test_a_version_that_is_no_text_is_passed_over(tmp_path, held):
    rows = [*_NOT_LANDED, {"type": "attachment", "version": held}]
    path = _write(tmp_path / "t.jsonl", rows)
    result = ai_stamp.compute_ai_stamp(_payload(path), _plugin(tmp_path / "installed"), wait_s=0)
    assert result.stamp["claude_code_version"] == "2.1.300"


def test_a_subagents_stamp_takes_no_version_from_the_parents_transcript(tmp_path):
    path = _write(tmp_path / f"{SID}.jsonl", _NOT_LANDED)
    _write(tmp_path / SID / "subagents" / "agent-a1.jsonl", [_prompt()])
    result = ai_stamp.compute_ai_stamp(
        _payload(path, agent_id="a1"), _plugin(tmp_path / "installed"), wait_s=0
    )
    assert result.stamp["claude_code_version"] is None


def test_models_the_caller_knows_are_stamped_without_waiting_for_the_row(tmp_path):
    """Only the version is read then, and an earlier row holds it, so nothing is missing."""
    path = _write(tmp_path / "t.jsonl", _NOT_LANDED)
    root = _plugin(tmp_path / "installed")
    started = time.monotonic()
    result = ai_stamp.compute_ai_stamp(_payload(path), root, wait_s=30, models=[FABLE])
    assert time.monotonic() - started < 15
    assert result.stamp["models"] == [FABLE]
    assert result.stamp["claude_code_version"] == "2.1.300"
    assert result.gaps == ()


def test_models_the_caller_knows_replace_the_issuers(tmp_path):
    path = _write(
        tmp_path / "t.jsonl", [_prompt(), _assistant(call=CALL), _of_version(_prompt(), "9")])
    root = _plugin(tmp_path / "installed")
    result = ai_stamp.compute_ai_stamp(_payload(path), root, wait_s=0, models=[FABLE])
    assert result.stamp["models"] == [FABLE]
    assert result.stamp["claude_code_version"] == "2.1.296"
    assert result.gaps == ()


def test_a_version_no_row_holds_is_a_gap_also_when_the_models_are_known(tmp_path):
    path = _write(tmp_path / "t.jsonl", [_prompt()])
    root = _plugin(tmp_path / "installed")
    result = ai_stamp.compute_ai_stamp(_payload(path), root, models=[FABLE])
    assert result.stamp["claude_code_version"] is None
    (gap,) = result.gaps
    assert CALL in gap and "version" in gap, gap


def test_a_payload_without_a_call_id_is_partial_and_says_so(tmp_path):
    root = _plugin(tmp_path / "installed")
    result = ai_stamp.compute_ai_stamp({"session_id": SID}, root, wait_s=0)
    assert result.stamp["models"] == []
    assert any("tool_use_id" in gap for gap in result.gaps)
