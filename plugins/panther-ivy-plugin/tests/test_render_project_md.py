"""Tests for scripts/render-project-md.py."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
RENDER_SCRIPT = PLUGIN_ROOT / "scripts" / "render-project-md.py"

sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
from lib.workflow_state.schema import build_entry, dump_entries  # noqa: E402
from tests._active_workflow import seed_active_workflow  # noqa: E402
from tests._hook_run import plugin_python  # noqa: E402


def _seed_journal(protocol_dir: Path, events: list) -> None:
    """Seed via the PRODUCTION writer.

    The previous version wrote ``{"events": [...]}``, a shape no writer has
    ever produced, so every test passed against an imaginary schema while
    the renderer crashed on real journals.
    """
    panther_dir = protocol_dir / ".panther-ivy"
    panther_dir.mkdir(parents=True, exist_ok=True)
    entries = [
        build_entry(e["type"], e.get("payload", {}), e.get("workflow"), e.get("phase"))
        for e in events
    ]
    dump_entries(panther_dir / "workflow-journal.yaml", entries)


def _read_state(project_md: Path) -> dict:
    text = project_md.read_text()
    fence = text.split("---\n", 2)
    return yaml.safe_load(fence[1])


def _run_render(protocol_dir: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [plugin_python(), str(RENDER_SCRIPT), "--protocol-dir", str(protocol_dir)],
        capture_output=True,
        text=True,
        check=False,
        env=os.environ.copy(),
    )


def test_renders_real_writer_output_without_crashing(tmp_path):
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir,
        [
            {
                "type": "phase_transition",
                "workflow": "build",
                "phase": "phase-3-manifest",
                "payload": {"from": "phase-3-types", "to": "phase-3-manifest"},
            }
        ],
    )
    seed_active_workflow(protocol_dir, "build", "phase-3-manifest")
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["mode"] == "build"
    assert state["phase"] == "phase-3-manifest"
    assert not state["journal_pointer"].endswith("#null")


def test_derives_idle_when_no_events(tmp_path):
    protocol_dir = tmp_path / "bgp"
    _seed_journal(protocol_dir, [])
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["mode"] == "idle"
    assert state["phase"] == "0"
    assert state["rfc_sections_covered"] == []
    assert state["last_verify"]["status"] == "NOT_RUN"
    assert state["last_iut_run"] is None


def test_a_defer_layer_row_puts_no_deferred_layers_in_the_view(tmp_path):
    """A deferred layer is a work ticket marked deferred; the view lists none.

    A ``progress{kind: defer_layer}`` row is no longer read, so even one in
    the journal leaves the rendered frontmatter without the key.
    """
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir,
        [{"type": "progress", "payload": {"kind": "defer_layer", "layer": "bgp_fsm"}}],
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert "deferred_layers" not in state


def test_derives_scaffold_phase_3_from_active_workflow_file(tmp_path):
    """Formerly test_derives_scaffold_phase_3_from_phase_transition_event.

    Renamed: mode/phase now come from .panther-ivy/active-workflow, not
    from this phase_transition event -- the event is kept only so
    journal_pointer still has real history to point at.
    """
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir,
        [
            {
                "type": "phase_transition",
                "workflow": "build",
                "phase": "3",
                "payload": {"from": "2", "to": "3"},
            }
        ],
    )
    seed_active_workflow(protocol_dir, "build", "3")
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["mode"] == "build"
    assert state["phase"] == "3"
    assert not state["journal_pointer"].endswith("#null")


def test_last_verify_from_verify_result(tmp_path):
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir,
        [
            {
                "type": "verify_result",
                "workflow": "refine",
                "phase": "4",
                "payload": {"status": "PASS", "isolate": "bgp_connection_test"},
            }
        ],
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["last_verify"]["status"] == "PASS"
    assert state["last_verify"]["isolate"] == "bgp_connection_test"


def test_verify_result_fail_opens_counterexample(tmp_path):
    """A FAIL verify_result opens a tracked counterexample for its isolate.

    ``status`` is the tool-outcome vocabulary (PASS/FAIL/WARN, per
    the Ivy Guided style's "Citation and formatting" section's severity system #1 for a mechanical `ivy_verify`
    run) -- not an SMT-solver SAT/UNSAT literal. A failing ivy_verify run
    is exactly what should surface in PROJECT.md's open_counterexamples
    list.
    """
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir,
        [
            {
                "type": "verify_result",
                "workflow": "refine",
                "phase": "4",
                "payload": {
                    "status": "FAIL",
                    "isolate": "bgp_connection_test",
                    "reason": "check_failed",
                },
            }
        ],
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["last_verify"]["status"] == "FAIL"
    assert len(state["open_counterexamples"]) == 1
    cx = state["open_counterexamples"][0]
    assert cx["isolate"] == "bgp_connection_test"
    assert cx["phase"] == "4"
    assert cx["last_observed"] is not None


def test_verify_result_pass_after_fail_closes_counterexample(tmp_path):
    """A later PASS for the same isolate closes the counterexample an
    earlier FAIL opened; last_verify reflects the latest event, not the
    earliest.
    """
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir,
        [
            {
                "type": "verify_result",
                "workflow": "refine",
                "phase": "4",
                "payload": {
                    "status": "FAIL",
                    "isolate": "bgp_connection_test",
                    "reason": "check_failed",
                },
            },
            {
                "type": "verify_result",
                "workflow": "refine",
                "phase": "7",
                "payload": {"status": "PASS", "isolate": "bgp_connection_test"},
            },
        ],
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["open_counterexamples"] == []
    assert state["last_verify"]["status"] == "PASS"
    assert state["last_verify"]["isolate"] == "bgp_connection_test"


def test_unrecognised_verify_status_drops_to_not_run_and_warns(tmp_path):
    """A garbage/unrecognised status value clamps to NOT_RUN -- and its
    timestamp/isolate must clamp with it, not leak through from the
    discarded event. Otherwise PROJECT.md would assert "no verify ran"
    while still naming the isolate and timestamp of a run that did happen,
    which is worse than just being wrong: it actively misdirects a reader
    toward an isolate that isn't actually the current problem.

    The drop is not silent either: render-project-md.py runs as its own
    subprocess (invoked via subprocess.run by render/project-md.py, not as
    an in-process hook module), so nothing else drains the push_warning
    buffer for it -- the script must drain and print its own warnings, or
    they vanish into a list nobody reads before the process exits.
    """
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir,
        [
            {
                "type": "verify_result",
                "workflow": "refine",
                "phase": "4",
                "payload": {"status": "BOGUS", "isolate": "bgp_connection_test"},
            }
        ],
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    assert "BOGUS" in result.stderr
    assert "NOT_RUN" in result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["last_verify"] == {
        "status": "NOT_RUN",
        "timestamp": None,
        "isolate": None,
    }


def test_gate_verdicts_never_populate_open_counterexamples(tmp_path):
    """gate_verdict's real payload is {gate, verdict: sound|unsound|abstain,
    vote} -- there is no isolate field, so it can never carry per-isolate
    PASS/FAIL data. This is the honest current behaviour, not the old
    test's premise that a G4 vote doubles as an isolate verification result.
    """
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir,
        [
            {
                "type": "gate_verdict",
                "workflow": "refine",
                "phase": "8",
                "payload": {"gate": "g4", "verdict": "unsound", "vote": "2-of-3"},
            },
            {
                "type": "gate_verdict",
                "workflow": "refine",
                "phase": "8",
                "payload": {"gate": "g4", "verdict": "sound", "vote": "3-of-3"},
            },
        ],
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["open_counterexamples"] == []


def test_gate_verdicts_never_populate_last_iut_run(tmp_path):
    """Same gap as open_counterexamples: gate_verdict never carries `iut`."""
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir,
        [
            {
                "type": "gate_verdict",
                "workflow": "experiment",
                "phase": "9",
                "payload": {"gate": "g5", "verdict": "sound", "vote": "3-of-3"},
            },
        ],
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["last_iut_run"] is None


@pytest.mark.parametrize("verdict", ["NO_VIOLATION_FOUND", "INCONCLUSIVE"])
def test_last_iut_run_from_iut_result(tmp_path, verdict):
    """Symmetric positive case to test_last_verify_from_verify_result:
    an iut_result event with a verdict in the closed enum populates
    last_iut_run.
    """
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir,
        [
            {
                "type": "iut_result",
                "workflow": "experiment",
                "phase": "9",
                "payload": {"iut": "picoquic", "verdict": verdict},
            }
        ],
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["last_iut_run"]["iut"] == "picoquic"
    assert state["last_iut_run"]["verdict"] == verdict
    assert state["last_iut_run"]["timestamp"] is not None


def test_unknown_workflow_falls_back_to_idle(tmp_path):
    """An unknown workflow in active-workflow rolls mode to idle.

    "scaffold" is not a workflow name, so a flag that still carries it must
    not render as a resumable mode. Without a seeded active-workflow file this
    test passed vacuously: no file also derives to idle, so nothing here
    actually rejected the name. Seeding the file makes the
    `workflow in VALID_MODES - {"idle"}` guard the mechanism under test.
    """
    protocol_dir = tmp_path / "bgp"
    _seed_journal(protocol_dir, [])
    seed_active_workflow(protocol_dir, "scaffold", "1")
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["mode"] == "idle"


def _version(protocol_dir: Path) -> str:
    """Render the view; the version it names."""
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    return _read_state(protocol_dir / "PROJECT.md")["version"]


def test_the_version_file_is_read_and_one_it_cannot_read_is_unknown(tmp_path):
    protocol_dir = tmp_path / "bgp"
    _seed_journal(protocol_dir, [])
    version = protocol_dir / ".panther-ivy" / "version"
    assert _version(protocol_dir) == "unknown"
    version.write_text("rfc4271\n", encoding="utf-8")
    assert _version(protocol_dir) == "rfc4271"
    version.write_text("\n", encoding="utf-8")
    assert _version(protocol_dir) == "unknown"
    version.write_bytes(b"caf\xe9\n")
    assert _version(protocol_dir) == "unknown"


def test_a_state_folder_it_may_not_search_renders_an_idle_view_and_warns(tmp_path):
    protocol_dir = tmp_path / "bgp"
    _seed_journal(protocol_dir, [])
    seed_active_workflow(protocol_dir, "build", "1")
    folder = protocol_dir / ".panther-ivy"
    folder.chmod(0)
    try:
        result = _run_render(protocol_dir)
    finally:
        folder.chmod(0o755)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert (state["mode"], state["version"]) == ("idle", "unknown")
    assert "cannot read journal at" in result.stderr


def test_protocol_arg_resolves_under_cwd(tmp_path, monkeypatch):
    (tmp_path / "protocol-testing" / "bgp").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    result = subprocess.run(
        [plugin_python(), str(RENDER_SCRIPT), "--protocol", "bgp"],
        capture_output=True,
        text=True,
        check=False,
        env=os.environ.copy(),
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "protocol-testing" / "bgp" / "PROJECT.md").exists()


# ---------------------------------------------------------------------------
# Task 9: the contract vocabulary on the reader side
# ---------------------------------------------------------------------------


def _verify_event(payload: dict) -> dict:
    return {
        "type": "verify_result",
        "workflow": "refine",
        "phase": "4",
        "payload": payload,
    }


def test_contract_incomplete_survives_the_render(tmp_path):
    """An INCOMPLETE event must not be clamped away.

    Before the vocabulary widened, `INCOMPLETE` was outside
    `VALID_VERIFY_STATUS`, so the renderer warned and rewrote the event as
    `NOT_RUN` with a null timestamp and isolate -- PROJECT.md asserting that
    no verification ran, for a run that did.
    """
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir, [_verify_event({"status": "INCOMPLETE", "isolate": "this"})]
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    assert "not in" not in result.stderr, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["last_verify"]["status"] == "INCOMPLETE"
    assert state["last_verify"]["isolate"] == "this"
    assert state["last_verify"]["timestamp"] is not None


def test_contract_vacuous_survives_the_render(tmp_path):
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir, [_verify_event({"status": "VACUOUS", "isolate": "iso_b"})]
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["last_verify"]["status"] == "VACUOUS"
    assert state["last_verify"]["isolate"] == "iso_b"


def test_an_old_not_run_row_is_an_unknown_status(tmp_path):
    """A journal row with the retired status warns and names no run.

    The journal is append-only, so such a row can still be on disk. NOT_RUN is
    PROJECT.md's word for "no verification recorded", so it never stands beside
    the row's timestamp and isolate, and the warning does not list it among the
    statuses a row may carry.
    """
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir, [_verify_event({"status": "NOT_RUN", "isolate": "this"})]
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["last_verify"] == {
        "status": "NOT_RUN",
        "timestamp": None,
        "isolate": None,
    }
    assert (
        "verify_result status 'NOT_RUN' not in "
        "['FAIL', 'INCOMPLETE', 'PASS', 'VACUOUS']" in result.stderr
    ), result.stderr
    assert state["open_counterexamples"] == []


def test_a_load_failure_opens_no_counterexample(tmp_path):
    """FAIL / diagnostic_error refuted the load, not a check.

    Opening a counterexample here would send the orchestrator hunting at
    session entry for a counterexample that does not exist -- the reader
    reads PROJECT.md to drive warm-resume.
    """
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir,
        [
            _verify_event(
                {
                    "status": "FAIL",
                    "isolate": "this",
                    "reason": "diagnostic_error",
                }
            )
        ],
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["last_verify"]["status"] == "FAIL"
    assert state["open_counterexamples"] == []


def test_a_refuted_check_still_opens_a_counterexample(tmp_path):
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir,
        [
            _verify_event(
                {"status": "FAIL", "isolate": "this", "reason": "check_failed"}
            )
        ],
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert [c["isolate"] for c in state["open_counterexamples"]] == ["this"]


def test_a_reasonless_fail_opens_no_counterexample(tmp_path):
    """The contract gives every FAIL a reason; without one, no check is known
    to have been refuted."""
    protocol_dir = tmp_path / "bgp"
    _seed_journal(
        protocol_dir, [_verify_event({"status": "FAIL", "isolate": "this"})]
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    state = _read_state(protocol_dir / "PROJECT.md")
    assert state["last_verify"]["status"] == "FAIL"
    assert state["open_counterexamples"] == []


# ---------------------------------------------------------------------------
# Engine Landing 67 R10: per-action rows -- a scope-matched close, labelled
# ---------------------------------------------------------------------------
#
# A per-action check (`ivy_verify(isolate=I, action=X)`) checks one action's
# preservation of the invariants, never the isolate, and its `verify_result`
# rows carry `action` (and `seed` when non-zero) beside `isolate`.


def _open(state: dict) -> list:
    """The open counterexamples as (isolate, action-or-None) pairs, in order."""
    return [(c["isolate"], c.get("action")) for c in state["open_counterexamples"]]


def _render_events(tmp_path: Path, payloads: list) -> tuple:
    """Seed one verify_result row per payload, render, return (state, run)."""
    protocol_dir = tmp_path / "bgp"
    _seed_journal(protocol_dir, [_verify_event(p) for p in payloads])
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    return _read_state(protocol_dir / "PROJECT.md"), result


_CHECK_FAILED_HIT = {
    "status": "FAIL",
    "isolate": "c",
    "action": "hit",
    "reason": "check_failed",
}


def test_a_per_action_fail_opens_a_counterexample_tagged_with_its_action(tmp_path):
    """R10: a per-action FAIL's counterexample carries its action."""
    state, _ = _render_events(tmp_path, [_CHECK_FAILED_HIT])
    (cx,) = state["open_counterexamples"]
    assert (cx["isolate"], cx["action"]) == ("c", "hit")


def test_a_per_action_pass_never_closes_a_whole_isolate_counterexample(tmp_path):
    """The case a per-isolate pop gets wrong: one action's PASS is not the isolate's."""
    state, _ = _render_events(
        tmp_path,
        [
            {"status": "FAIL", "isolate": "c", "reason": "check_failed"},
            {"status": "PASS", "isolate": "c", "action": "hit"},
        ],
    )
    assert _open(state) == [("c", None)]


def test_a_per_action_pass_closes_only_its_own_actions_counterexample(tmp_path):
    """R10: a per-action PASS closes only that action's counterexample."""
    state, _ = _render_events(
        tmp_path,
        [
            _CHECK_FAILED_HIT,
            dict(_CHECK_FAILED_HIT, action="miss"),
            {"status": "PASS", "isolate": "c", "action": "hit"},
        ],
    )
    assert _open(state) == [("c", "miss")]


def test_a_whole_isolate_pass_closes_every_counterexample_of_its_isolate(tmp_path):
    """R10: a whole-isolate PASS closes the isolate's, per-action ones included."""
    state, _ = _render_events(
        tmp_path,
        [
            _CHECK_FAILED_HIT,
            {"status": "FAIL", "isolate": "c", "reason": "check_failed"},
            dict(_CHECK_FAILED_HIT, isolate="d", action="x"),
            {"status": "PASS", "isolate": "c"},
        ],
    )
    assert _open(state) == [("d", "x")]


def test_a_whole_isolate_counterexample_carries_no_action_key(tmp_path):
    """A whole-isolate counterexample keeps the three keys it always had."""
    state, _ = _render_events(
        tmp_path, [{"status": "FAIL", "isolate": "c", "reason": "check_failed"}]
    )
    assert "action" not in state["open_counterexamples"][0]


@pytest.mark.parametrize(
    "payload",
    [
        {"status": "VACUOUS", "isolate": "c", "action": "hit", "reason": "empty_scope"},
        {"status": "INCOMPLETE", "isolate": "c", "action": "hit", "reason": "timeout"},
        {"status": "ERROR", "isolate": "c", "action": "hit", "reason": "unknown_action"},
        {"status": "FAIL", "isolate": "c", "action": "hit", "reason": "diagnostic_error"},
    ],
    ids=["vacuous", "incomplete", "error", "load-failure"],
)
def test_a_per_action_non_verdict_opens_and_closes_nothing(tmp_path, payload):
    """VACUOUS, INCOMPLETE, ERROR and a load failure neither open nor close one."""
    state, _ = _render_events(tmp_path, [_CHECK_FAILED_HIT, payload])
    assert _open(state) == [("c", "hit")]


def test_the_seed_does_not_key_a_counterexample(tmp_path):
    """A choice R10 leaves open, pinned: a seed says which run, not what was checked."""
    state, _ = _render_events(
        tmp_path,
        [
            dict(_CHECK_FAILED_HIT, seed=5),
            {"status": "PASS", "isolate": "c", "action": "hit"},
        ],
    )
    assert _open(state) == []


def test_last_verify_keeps_the_latest_row_labelled_with_its_action(tmp_path):
    """R10: ``last_verify`` is the latest row, carrying its action."""
    state, _ = _render_events(
        tmp_path,
        [
            {"status": "FAIL", "isolate": "c", "reason": "check_failed"},
            {"status": "PASS", "isolate": "c", "action": "hit"},
        ],
    )
    last = state["last_verify"]
    assert (last["status"], last["isolate"], last["action"]) == ("PASS", "c", "hit")
    assert last["timestamp"] is not None


def test_a_whole_isolate_last_verify_carries_no_action_key(tmp_path):
    """A whole-isolate ``last_verify`` keeps exactly its three keys."""
    state, _ = _render_events(tmp_path, [{"status": "PASS", "isolate": "c"}])
    assert set(state["last_verify"]) == {"status", "timestamp", "isolate"}


# ---------------------------------------------------------------------------
# USER RULING P6: last_verify skips ERROR rows
# ---------------------------------------------------------------------------
#
# An ERROR `verify_result` row (ERROR `unknown_action`, from a mistyped
# `action=`) is a refused call, not a verdict. `last_verify` skips it and keeps
# the latest row whose status PROJECT.md accepts, so a refused call never erases
# the last real verdict. `project_md_state.py`'s status set is unchanged.

_UNKNOWN_ACTION = {
    "status": "ERROR",
    "isolate": "this",
    "action": "nope",
    "reason": "unknown_action",
}


def _seed_at(protocol_dir: Path, rows: list) -> None:
    """Seed ``(ts, payload)`` verify_result rows through the production writer.

    ``build_entry`` stamps the current time; the ts is set afterwards so the
    test can tell one row's timestamp from the next one's.
    """
    panther_dir = protocol_dir / ".panther-ivy"
    panther_dir.mkdir(parents=True, exist_ok=True)
    entries = []
    for ts, payload in rows:
        entry = build_entry("verify_result", payload, "refine", "4")
        entry["ts"] = ts
        entries.append(entry)
    dump_entries(panther_dir / "workflow-journal.yaml", entries)


def _iso(value) -> str:
    """A timestamp as YAML may load it back (a datetime or a string), as ISO."""
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


@pytest.mark.parametrize(
    "real",
    [
        {"status": "PASS", "isolate": "c"},
        {"status": "FAIL", "isolate": "c", "reason": "check_failed"},
        {"status": "PASS", "isolate": "c", "action": "hit"},
    ],
    ids=["whole-isolate-pass", "whole-isolate-fail", "per-action-pass"],
)
def test_an_error_row_never_erases_the_last_real_verdict(tmp_path, real):
    """P6: a real verdict then an ERROR ``unknown_action`` keeps the verdict.

    Its timestamp and isolate (and its action, when it had one) are kept; the
    ERROR row's isolate, action and timestamp never reach ``last_verify``.
    """
    protocol_dir = tmp_path / "bgp"
    _seed_at(
        protocol_dir,
        [
            ("2026-10-04T09:00:00+00:00", real),
            ("2026-10-04T09:05:00+00:00", _UNKNOWN_ACTION),
        ],
    )
    result = _run_render(protocol_dir)
    assert result.returncode == 0, result.stderr
    last = _read_state(protocol_dir / "PROJECT.md")["last_verify"]
    expected = {"status": real["status"], "isolate": "c"}
    if "action" in real:
        expected["action"] = real["action"]
    assert {k: v for k, v in last.items() if k != "timestamp"} == expected
    assert _iso(last["timestamp"]) == "2026-10-04T09:00:00+00:00"
    assert "[ivy-project-md]" not in result.stderr


def test_a_journal_of_only_error_rows_reads_not_run_as_with_no_rows(tmp_path):
    """P6: only ERROR rows give NOT_RUN, exactly as no rows do, with no warning.

    ERROR is in the journal's vocabulary and is skipped by policy; it is not an
    unrecognised status, so it is not reported as one.
    """
    state, result = _render_events(
        tmp_path, [_UNKNOWN_ACTION, dict(_UNKNOWN_ACTION, action="other")]
    )
    assert state["last_verify"] == {
        "status": "NOT_RUN",
        "timestamp": None,
        "isolate": None,
    }
    assert "[ivy-project-md]" not in result.stderr


def test_an_unrecognised_status_after_a_pass_still_clamps_and_warns(tmp_path):
    """Only ERROR is skipped: a garbage status is still an anomaly, and is reported."""
    state, result = _render_events(
        tmp_path,
        [{"status": "PASS", "isolate": "c"}, {"status": "BOGUS", "isolate": "c"}],
    )
    assert state["last_verify"] == {
        "status": "NOT_RUN",
        "timestamp": None,
        "isolate": None,
    }
    assert "BOGUS" in result.stderr and "NOT_RUN" in result.stderr


@pytest.mark.parametrize(
    "error_row",
    [_UNKNOWN_ACTION, dict(_UNKNOWN_ACTION, isolate="c"), {"status": "ERROR", "isolate": "c"}],
    ids=["other-isolate", "same-isolate-per-action", "same-isolate-whole"],
)
def test_error_rows_neither_open_nor_close_a_counterexample(tmp_path, error_row):
    """P6 pin: an ERROR row is no verdict, so the counterexample set ignores it."""
    state, _ = _render_events(
        tmp_path,
        [
            {"status": "FAIL", "isolate": "c", "reason": "check_failed"},
            _CHECK_FAILED_HIT,
            error_row,
        ],
    )
    assert _open(state) == [("c", None), ("c", "hit")]
    alone, _ = _render_events(tmp_path / "alone", [error_row])
    assert alone["open_counterexamples"] == []
