"""The PROJECT.md warm-resume branch must fire when, and only when, work is resumable.

Consumer under test: skills/ivy/SKILL.md:81, which gates on
`mode != "idle"` alone. The journal records that a phase ended, not that a
workflow completed, so terminality can't be derived from `mode`/`phase`;
the AskUserQuestion prompt (Resume/Switch/Idle) is the arbiter instead.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

from tests._hook_run import plugin_python

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.project_md_state import VALID_MODES, write_project_md  # noqa: E402
from lib.workflow_state.context import _KNOWN_WORKFLOWS  # noqa: E402


def _derive_state(protocol_dir):
    """Import render-project-md.py by path -- it is a script, not a module."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "render_project_md", PLUGIN_ROOT / "scripts" / "render-project-md.py"
    )
    assert (
        spec is not None and spec.loader is not None
    ), "render-project-md.py must be loadable by path"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.derive_state(protocol_dir)


def test_project_md_modes_are_the_workflows_plus_idle():
    modes = VALID_MODES - {"idle"}
    assert modes == _KNOWN_WORKFLOWS, (
        "a workflow absent from VALID_MODES renders as mode=idle "
        "(render-project-md.py:158-165), and warm-resume is gated on "
        f"mode != idle, so it can never fire for: {sorted(_KNOWN_WORKFLOWS - modes)}; "
        f"a mode that is no workflow can never be set: {sorted(modes - _KNOWN_WORKFLOWS)}"
    )


def test_stale_clear_leaves_project_md_consistent(tmp_path):
    """A SessionStart stale-clear must not leave PROJECT.md advertising the
    workflow it just cleared -- warm-resume would offer to resume it.
    """
    import os
    import subprocess

    proto = tmp_path / "protocol-testing" / "bgp"
    panther = proto / ".panther-ivy"
    panther.mkdir(parents=True)
    (panther / "workflow-journal.yaml").write_text(yaml.safe_dump([]))
    # started well past the 2h staleness window
    (panther / "active-workflow").write_text(
        yaml.safe_dump(
            {
                "workflow": "build",
                "phase": "phase-3-types",
                "started": "2020-01-01T00:00:00+00:00",
            }
        )
    )

    # The journal above is empty, so render-project-md.py's mode derivation
    # (journaling-contract.md #10.2, derive_state() in render-project-md.py)
    # always yields "idle" regardless of whether regeneration ran correctly
    # -- an empty journal alone would make a post-hook "mode: idle" check
    # trivially true even under a bug that never re-renders at all. Seeding
    # a STALE PROJECT.md that still shows the workflow about to be cleared
    # is what makes the assertion below actually discriminate: P3's real
    # defect is that this stale content survives the clear untouched, so
    # only a fix that truly re-renders overwrites "build" with "idle".
    project_md = proto / "PROJECT.md"
    write_project_md(
        project_md,
        {
            "protocol": "bgp",
            "version": "unknown",
            "mode": "build",
            "phase": "phase-3-types",
            "journal_pointer": ".panther-ivy/workflow-journal.yaml#null",
            "last_verify": {"status": "NOT_RUN", "timestamp": None, "isolate": None},
            "rfc_sections_covered": [],
            "open_counterexamples": [],
            "last_iut_run": None,
        },
    )

    hook = PLUGIN_ROOT / "hooks" / "scripts" / "cleanup" / "stale-workflow.py"
    # Isolate the subprocess from the ambient environment: _find_protocol_testing_root()
    # (lib/workflow_state/context.py) checks IVY_WORKSPACE_ROOT before any
    # cwd-based fallback, and would resolve to a real workspace instead of
    # tmp_path if that var happened to be set ambiently. Matches the
    # convention in test_cleanup_stale_workflow.py:26-28 for this same hook.
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    proc = subprocess.run(
        [plugin_python(), str(hook)],
        input="{}",
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    assert not (panther / "active-workflow").exists(), "the clear must happen"
    assert project_md.exists(), "a cleared workflow must leave a regenerated view"
    assert "mode: idle" in project_md.read_text(), (
        "PROJECT.md still advertises the cleared workflow; warm-resume "
        "(skills/ivy/SKILL.md:81) would offer to resume it"
    )


def test_progressing_workflow_is_not_stale(tmp_path):
    """Phase progress must reset the staleness clock.

    A workflow that started 3h ago but advanced a phase a minute ago is
    active, not abandoned. Clearing it discards a resumable workflow. A phase
    change rewrites ``last_activity`` (the engine's ``set`` stamps it), so the
    flag below keeps the old ``started`` beside a fresh ``last_activity``.
    """
    from datetime import datetime, timedelta, timezone

    from lib.workflow_state.active import is_workflow_stale

    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    long_ago = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    (panther / "active-workflow").write_text(
        yaml.safe_dump(
            {"workflow": "build", "phase": "phase-1", "started": long_ago}
        )
    )

    assert is_workflow_stale(str(tmp_path)), "3h with no progress is stale"

    now = datetime.now(timezone.utc).isoformat()
    (panther / "active-workflow").write_text(
        yaml.safe_dump(
            {
                "workflow": "build",
                "phase": "phase-2",
                "started": long_ago,
                "last_activity": now,
            }
        )
    )

    assert not is_workflow_stale(str(tmp_path)), (
        "advancing a phase is activity; the workflow is not abandoned"
    )


def test_staleness_falls_back_to_started_for_pre_existing_files(tmp_path):
    """An active-workflow written before last_activity existed still ages out."""
    from datetime import datetime, timedelta, timezone

    from lib.workflow_state.active import is_workflow_stale

    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    long_ago = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    (panther / "active-workflow").write_text(
        yaml.safe_dump(
            {"workflow": "build", "phase": "phase-1", "started": long_ago}
        )
    )

    assert is_workflow_stale(str(tmp_path))


def test_terminal_phases_constant_is_gone():
    """Pins Option C: warm-resume no longer gates on a phase set.

    Warm-resume now fires on `mode != "idle"` alone (skills/ivy/SKILL.md:81);
    the AskUserQuestion prompt (Resume/Switch/Idle) arbitrates terminality
    instead, since the journal records phase completion, not workflow
    completion. This pins the removal so a future reintroduction of
    TERMINAL_PHASES has to confront that decision rather than silently
    restoring it.

    Does not exercise the orchestrator's `mode != "idle"` branch itself --
    that is prose in skills/ivy/SKILL.md the harness executes, not Python
    this suite can import.
    """
    import lib.project_md_state as project_md_state

    assert not hasattr(project_md_state, "TERMINAL_PHASES")


def test_mode_is_idle_after_a_clear_even_though_the_journal_still_has_a_transition(
    tmp_path,
):
    """F3 case 1: a stale-clear must not re-advertise the cleared workflow.

    The journal keeps its phase_transition forever -- clear_active_workflow
    never writes one, and the next set finds no previous_phase so writes
    none either. Deriving mode from the state file makes the clear
    authoritative, which is what "cleared" means.
    """
    from lib.workflow_state.journal import append_journal_event

    protocol_dir = tmp_path / "protocol-testing" / "bgp"
    (protocol_dir / ".panther-ivy").mkdir(parents=True)
    append_journal_event(
        str(protocol_dir),
        "phase_transition",
        {"from": "phase-1", "to": "t3-decision-process"},
        "build",
        "t3-decision-process",
    )
    # No active-workflow file: this is exactly the post-clear state.

    state = _derive_state(protocol_dir)

    assert state["mode"] == "idle", state
    assert state["phase"] == "0", state


def test_first_phase_workflow_is_resumable_though_it_wrote_no_transition(tmp_path):
    """F3 case 2: a workflow interrupted in its first phase is still resumable.

    It wrote no phase_transition (there was no previous phase), so the old
    derivation rendered it idle and warm-resume could never offer it.
    """
    import yaml

    protocol_dir = tmp_path / "protocol-testing" / "bgp"
    (protocol_dir / ".panther-ivy").mkdir(parents=True)
    (protocol_dir / ".panther-ivy" / "active-workflow").write_text(
        yaml.safe_dump({"workflow": "refine", "phase": "phase-1-types"})
    )
    # Journal deliberately empty: no transition was ever written.

    state = _derive_state(protocol_dir)

    assert state["mode"] == "refine", state
    assert state["phase"] == "phase-1-types", state


def test_a_workflow_at_its_opening_phase_is_resumable(tmp_path):
    """A workflow that has just started sits at phase "0" and is still a workflow.

    Every specialist's opening write is "0": no phase is finished yet. The
    flag's presence is what says a workflow is outstanding, so the render names
    the workflow, and warm-resume, gated on ``mode != "idle"``, offers it.
    """
    protocol_dir = tmp_path / "protocol-testing" / "bgp"
    (protocol_dir / ".panther-ivy").mkdir(parents=True)
    (protocol_dir / ".panther-ivy" / "active-workflow").write_text(
        yaml.safe_dump({"workflow": "build", "phase": "0"})
    )

    state = _derive_state(protocol_dir)

    assert state["mode"] == "build", state
    assert state["phase"] == "0", state
