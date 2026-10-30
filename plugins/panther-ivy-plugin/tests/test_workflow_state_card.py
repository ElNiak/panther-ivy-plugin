"""The workflow-state card appended to ``workspace/detect.py``'s context.

Ruled by hook-to-tool-contract ticket 10 (2026-09-11). Measured on the wire
that day against a real compaction: of the seven plugin registrations that
fire on SessionStart source ``compact``, only ``workspace/detect.py`` and
``prompt/using-plugin.py`` reach the model at all -- the other five emit
``systemMessage``, which never does.

The card therefore carries **state the model cannot recover by looking** --
which workflow is mid-flight, in what phase, whether verification has run --
and deliberately nothing else. Re-injected *prose* is measurably
delivered-and-ignored after a compaction (wayfinder map
``what-actually-fires`` ticket 02), so adding routing or exhortation here
would add ignored text; adding state does not.

These cases drive the hook as a subprocess against a temp workspace, so they
touch no live state and do not join the ``/bin/ps`` sandbox baseline.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

OWNER = "11111111-1111-1111-1111-111111111111"
PEER = "22222222-2222-2222-2222-222222222222"

_NOT_RUN = "last_verify:\n  status: NOT_RUN\n  timestamp: null\n  isolate: null\n"


def _project_md(
    *, mode: str = "idle", phase: str = "0", last_verify: str = _NOT_RUN
) -> str:
    """Return a schema-valid PROJECT.md frontmatter block.

    Args:
        mode: The ``mode`` field. Only the foreign-owner case varies it, to
            prove the card does not fall back to it.
        phase: The ``phase`` field. ``_validate`` rejects a non-idle ``mode``
            paired with phase ``'0'``, so the two must move together.
        last_verify: The whole ``last_verify`` mapping, as YAML lines.

    Returns:
        Frontmatter text carrying all ten ``PROJECT_MD_KEYS``.
    """
    return (
        "---\n"
        "protocol: bgp\n"
        "version: unknown\n"
        f"mode: {mode}\n"
        f"phase: '{phase}'\n"
        "journal_pointer: .panther-ivy/workflow-journal.yaml#none\n"
        f"{last_verify}"
        "rfc_sections_covered: []\n"
        "open_counterexamples: []\n"
        "last_iut_run: null\n"
        "---\n"
    )


@pytest.fixture(autouse=True)
def _starting_workspace(monkeypatch: pytest.MonkeyPatch) -> None:
    """No session here chose a group: each takes the starting workspace ``bgp``.

    It counts only where the root's ``.ivyworkspace`` defines ``bgp``, which
    ``_workspace`` writes unless told not to.
    """
    monkeypatch.setenv("IVY_STARTING_WORKSPACE", "bgp")


def _workspace(
    tmp_path: Path,
    *,
    active_workflow: str | None = None,
    project_md: str | None = None,
    set_workspace: bool = True,
) -> Path:
    """Build a minimal PANTHER layout with an explicit ``bgp`` workspace.

    Args:
        tmp_path: The test's temp directory, used as the session cwd.
        active_workflow: YAML body for
            ``protocol-testing/bgp/.panther-ivy/active-workflow``, or None
            to leave the file absent.
        project_md: Body for ``protocol-testing/bgp/PROJECT.md``, or None
            to leave it absent.
        set_workspace: Whether the root defines ``bgp``, which every session
            here takes as its starting workspace (``_starting_workspace``).

    Returns:
        The detected panther_ivy root.
    """
    root = tmp_path / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
    proto = root / "protocol-testing" / "bgp"
    proto.mkdir(parents=True)
    if set_workspace:
        (root / ".ivyworkspace").write_text(
            json.dumps({"workspace_groups": {"bgp": ["bgp"]}})
        )
    if active_workflow is not None:
        state_dir = proto / ".panther-ivy"
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "active-workflow").write_text(active_workflow)
    if project_md is not None:
        (proto / "PROJECT.md").write_text(project_md)
    return root


def _context(run_hook, hook_scripts_dir: Path, tmp_path: Path, session_id: str) -> str:
    """Run detect.py and return the ``additionalContext`` it injected."""
    out = run_hook(
        hook_scripts_dir / "workspace/detect.py",
        {"session_id": session_id, "hook_event_name": "SessionStart"},
        cwd=tmp_path,
    )
    return out.get("hookSpecificOutput", {}).get("additionalContext", "")


def test_workflow_owned_by_this_session_is_reported_as_mine(
    run_hook, hook_scripts_dir, tmp_path
):
    """A matching ``session_id`` renders the plain ``Workflow:`` form."""
    _workspace(
        tmp_path,
        active_workflow=(
            "workflow: refine\nphase: '4'\n"
            "started: '2026-09-11T05:40:00+00:00'\n"
            f"session_id: {OWNER}\n"
        ),
    )
    ctx = _context(run_hook, hook_scripts_dir, tmp_path, OWNER)
    assert "Workflow: refine / phase 4 (this session" in ctx
    assert "Outstanding workflow" not in ctx


def test_foreign_session_is_reported_as_outstanding_and_attributed(
    run_hook, hook_scripts_dir, tmp_path
):
    """A peer's workflow is surfaced and attributed -- not hidden.

    ``journaling-internals.md`` §4.3 forbids *composing session-scoped state*
    from a foreign owner (the live style-overlay bug, where a build
    overlay arrived in a plugin-maintenance session). It does not require
    suppressing the fact that outstanding work exists, and suppressing it
    would be wrong twice over: the orchestrator's warm-resume reads
    ``mode != idle`` one step later and offers Resume / Switch / Idle, so a
    card claiming "none" contradicts what the user is about to be asked; and
    "another session holds one" asserts a liveness this hook cannot know.

    ``mode`` is set to ``review`` here specifically to prove the card does
    not fall back to PROJECT.md, which carries no session identity at all.
    """
    _workspace(
        tmp_path,
        active_workflow=(
            "workflow: review\nphase: init\n"
            "started: '2026-09-11T06:35:47+00:00'\n"
            f"session_id: {PEER}\n"
        ),
        project_md=_project_md(mode="review", phase="init"),
    )
    ctx = _context(run_hook, hook_scripts_dir, tmp_path, OWNER)
    assert "Outstanding workflow: review / phase init" in ctx
    assert f"set by session {PEER[:8]}, not this one" in ctx
    assert not _claims_this_session(ctx)


def test_absent_session_id_is_not_a_match(run_hook, hook_scripts_dir, tmp_path):
    """Absence reads as "not mine" -- the counter-intuitive half of §4.3.

    ``session_id`` is absent by construction between the MCP tool's write and
    the stamping PostToolUse hook, so a consumer treating absence as a match
    would claim a peer's workflow during exactly that window.
    """
    _workspace(
        tmp_path,
        active_workflow=(
            "workflow: build\nphase: '2'\n" "started: '2026-09-11T05:40:00+00:00'\n"
        ),
    )
    ctx = _context(run_hook, hook_scripts_dir, tmp_path, OWNER)
    assert "Outstanding workflow: build / phase 2" in ctx
    assert "owner unrecorded" in ctx


def _claims_this_session(ctx: str) -> bool:
    """Whether the card's workflow line marks the flag as this session's.

    The marker is ``(this session)`` or ``(this session, <started>)``. Other clauses on the
    card may say ``(this session's …`` (the ``Engine:`` clause does), which is no such claim.
    """
    return "(this session)" in ctx or "(this session," in ctx


def _workflow_segment(ctx: str) -> str:
    """Return the card's workflow line: from ``Workflow`` to ``Last verify:``."""
    start = ctx.index("Workflow flag MALFORMED:")
    end = ctx.index("Last verify:", start)
    return ctx[start:end].strip()


def test_unparseable_flag_is_reported_malformed_not_none_active(
    run_hook, hook_scripts_dir, tmp_path
):
    """A corrupt flag is named, never read as "no workflow".

    ``get_active_workflow`` returns None for an absent AND a corrupt file, so
    reading only it renders a corrupt flag as ``Workflow: none active.`` --
    an uninformed state converted into a misinformed one. The flag is
    validated first, and a malformed one costs exactly one line: PyYAML's
    multi-line error is collapsed so the card stays a single line.
    """
    _workspace(
        tmp_path,
        active_workflow="workflow: refine\nphase: p\nstarted: '2020-01-01T00:",
    )
    ctx = _context(run_hook, hook_scripts_dir, tmp_path, OWNER)
    line = _workflow_segment(ctx)
    assert line.startswith("Workflow flag MALFORMED:")
    assert "YAML parse error" in line
    assert "\n" not in line
    assert "active-workflow" in line
    # The reason is PyYAML's problem and position, not its full message: that
    # message embeds the file path, which pushed the problem itself past the
    # cap on the wire (probe workflow-flag-malformed, 2026-09-23). The path is
    # the card's to add, once.
    assert "found unexpected end of stream" in line
    assert "line 3" in line
    assert line.count("active-workflow") == 1
    assert "none active" not in ctx


def test_unknown_workflow_name_is_reported_malformed(
    run_hook, hook_scripts_dir, tmp_path
):
    """A well-formed flag naming no known workflow is malformed on purpose.

    The engine agrees: an unknown name rolls PROJECT.md to ``mode: idle`` and
    warm-resume will not offer it, so reporting it as outstanding work would
    promise a resume that never comes.
    """
    _workspace(
        tmp_path,
        active_workflow=(
            "workflow: workflow-verify\nphase: '1'\n"
            "started: '2026-09-11T05:40:00+00:00'\n"
            f"session_id: {OWNER}\n"
        ),
    )
    ctx = _context(run_hook, hook_scripts_dir, tmp_path, OWNER)
    line = _workflow_segment(ctx)
    assert "unknown workflow 'workflow-verify'" in line
    assert "Outstanding workflow" not in ctx
    assert not _claims_this_session(ctx)


def test_no_active_workflow_still_renders_the_verify_line(
    run_hook, hook_scripts_dir, tmp_path
):
    """Idle is stated explicitly, per workflow-navigation's "nothing goes quiet".

    The card is never empty, so a missing line means the hook did not run --
    which is the only observable signature of a hook timeout.
    """
    _workspace(
        tmp_path,
        project_md=_project_md(
            last_verify=(
                "last_verify:\n  status: PASS\n"
                "  timestamp: '2026-09-10T09:22:00+00:00'\n"
                "  isolate: bgp_connection\n"
            )
        ),
    )
    ctx = _context(run_hook, hook_scripts_dir, tmp_path, OWNER)
    assert "Workflow: none active." in ctx
    assert "Last verify: PASS on isolate bgp_connection, 2026-09-10T09:22:00" in ctx
    assert "Open counterexamples: 0 (as of 2026-09-10T09:22:00+00:00)." in ctx


def test_not_run_carries_no_date_and_is_not_rendered_as_failure(
    run_hook, hook_scripts_dir, tmp_path
):
    """``NOT_RUN`` means "no verification recorded", never failure.

    And it carries **no** date. PROJECT.md regenerates only via the
    ``ivy_workflow_state`` PostToolUse hook (§10.2), so an ``ivy_verify`` run
    alone does not refresh it -- and the file is tracked, so its mtime is
    checkout time after any checkout or pull. Dating the line from the mtime
    would be a lie dressed as honesty, which is the precise failure the
    dating exists to prevent.
    """
    _workspace(tmp_path, project_md=_project_md())
    ctx = _context(run_hook, hook_scripts_dir, tmp_path, OWNER)
    assert "Last verify: NOT_RUN (no verification recorded)." in ctx
    assert "FAIL" not in ctx


def test_counterexample_count_is_dated_from_the_same_snapshot(
    run_hook, hook_scripts_dir, tmp_path
):
    """The count is dated too, because it comes from the same stale file.

    ``open_counterexamples`` is read from the same PROJECT.md snapshot as
    ``last_verify``, and §10.2 regenerates that only on an
    ``ivy_workflow_state`` call -- so an ``ivy_verify`` that opens a
    counterexample mid-workflow leaves the count reading its old value. A
    bare ``Open counterexamples: 0`` would be the same uninformed-to-
    misinformed conversion the verify line is guarded against, one line
    lower down. It borrows the verify timestamp when there is one, and says
    what it is dated from when there is not.
    """
    _workspace(tmp_path, project_md=_project_md())
    ctx = _context(run_hook, hook_scripts_dir, tmp_path, OWNER)
    assert "Open counterexamples: 0 (as of last workflow-state change)." in ctx


def test_unreadable_project_md_costs_one_line_not_the_card(
    run_hook, hook_scripts_dir, tmp_path
):
    """A schema-invalid PROJECT.md must not cost the workspace context.

    detect.py also writes the env file that later Bash tool calls source, so
    a raise here would be expensive; and silence would be misleading, since
    an absent ``[ivy-*]`` line is how a timeout looks.

    Each line is guarded separately, so the failure is confined to the line
    whose file is unreadable. Measured on apt, whose PROJECT.md carries
    ``phase: 0``: under the previous single shared guard, that one defect also
    suppressed the index line, which had a real ``stale_minor`` to report.
    The error is still *named* rather than swallowed -- the intent this test
    has always carried.
    """
    _workspace(tmp_path, project_md="not frontmatter at all\n")
    ctx = _context(run_hook, hook_scripts_dir, tmp_path, OWNER)
    assert "ProjectMdSchemaError:" in ctx
    assert "[ivy-workspace] Detected PANTHER project at:" in ctx
    # The lines that do not read PROJECT.md still speak.
    assert "Index:" in ctx
    assert "Last tool result (engine ledger):" in ctx


def test_an_action_scoped_last_verify_is_labelled_with_its_action(
    run_hook, hook_scripts_dir, tmp_path
):
    """Engine Landing 67 R10: a per-action row is "on action X of isolate I".

    A per-action check verifies one action's preservation of the invariants,
    never the isolate, so "on isolate c" alone would read as an isolate PASS.
    """
    _workspace(
        tmp_path,
        project_md=_project_md(
            last_verify=(
                "last_verify:\n"
                "  status: PASS\n"
                "  timestamp: '2026-10-04T09:00:00+00:00'\n"
                "  isolate: this\n"
                "  action: hold_timer_expired\n"
            )
        ),
    )
    ctx = _context(run_hook, hook_scripts_dir, tmp_path, OWNER)
    assert (
        "Last verify: PASS on action hold_timer_expired of isolate this, "
        "2026-10-04T09:00:00+00:00." in ctx
    )


def _ledger(root: Path, key_tail: str) -> None:
    """Record one fresh ``ivy_verify`` fingerprint for ``bgp/conn.ivy``.

    Args:
        root: The panther_ivy root `_workspace` returned.
        key_tail: The key's parts after the path, NUL-joined as the engine
            writes them (Engine Landing 67 R5).
    """
    proto = root / "protocol-testing" / "bgp"
    entry = proto / "conn.ivy"
    entry.write_text("#lang ivy1.7\n")
    index = proto / ".ivy-index"
    index.mkdir(parents=True, exist_ok=True)
    record = {
        "key": f"{entry}{key_tail}",
        "tool": "ivy_verify",
        "status": "PASS",
        "ts": "2026-10-04T09:00:00+00:00",
        "file_mtime": entry.stat().st_mtime,
        "content_sha": "",
        "include_mtimes": {},
        "closure_complete": True,
    }
    (index / "result_fingerprints.jsonl").write_text(json.dumps(record) + "\n")


@pytest.mark.parametrize(
    ("key_tail", "named"),
    [
        ("\x00c\x00hit\x000", "on action hit of isolate c in conn.ivy"),
        ("\x00*fan_out\x00\x000", "on the isolate fan-out in conn.ivy"),
        ("\x00c\x00\x000", "on conn.ivy"),
    ],
    ids=["action", "fan-out", "whole-isolate"],
)
def test_the_ledger_line_labels_the_recorded_results_scope(
    run_hook, hook_scripts_dir, tmp_path, key_tail, named
):
    """Engine Landing 67 R6: the latest record whatever its scope, labelled.

    An action-scoped record is "action A of isolate I"; a fan-out's merge slot
    is a fan-out and never an isolate or action name.
    """
    root = _workspace(tmp_path, project_md=_project_md())
    _ledger(root, key_tail)
    ctx = _context(run_hook, hook_scripts_dir, tmp_path, OWNER)
    assert (
        f"Last tool result (engine ledger): ivy_verify PASS {named}, "
        "2026-10-04T09:00:00+00:00." in ctx
    )
    assert "*" not in ctx.split("Last tool result (engine ledger):", 1)[1]


def test_a_lost_card_line_is_also_a_warning_on_the_users_line(
    run_hook, hook_scripts_dir, tmp_path
):
    """The guard fails open and says so to the user (Engine Landing 22's P3).

    The stand-in ``(ProjectMdSchemaError: …)`` reaches only the model, through
    ``additionalContext``. Map #9's ticket 16 ruling 1, which P3 extends to this
    file, forbids a broad handler that neither logs at WARNING nor raises, and
    a hook's WARNING channel is ``push_warning``: it rides the ``systemMessage``
    as ``WARN: …``, naming the line that was lost.
    """
    _workspace(tmp_path, project_md="not frontmatter at all\n")
    out = run_hook(
        hook_scripts_dir / "workspace/detect.py",
        {"session_id": OWNER, "hook_event_name": "SessionStart"},
        cwd=tmp_path,
    )
    ctx = out.get("hookSpecificOutput", {}).get("additionalContext", "")
    assert "(ProjectMdSchemaError:" in ctx
    assert out["systemMessage"].startswith("WARN: ")
    assert (
        "[ivy-workspace] card's last-verify line lost for bgp: ProjectMdSchemaError:"
        in out["systemMessage"]
    )


def test_absent_project_md_is_stated_not_raised(run_hook, hook_scripts_dir, tmp_path):
    """A protocol with no PROJECT.md is a normal state, not a failure (§10.5)."""
    _workspace(
        tmp_path,
        active_workflow=(
            "workflow: refine\nphase: '4'\n" "started: '2026-09-11T05:40:00+00:00'\n"
        ),
    )
    ctx = _context(run_hook, hook_scripts_dir, tmp_path, OWNER)
    assert "Last verify: (no PROJECT.md for bgp)." in ctx
    assert "unavailable" not in ctx


def test_no_workspace_set_is_not_an_error(run_hook, hook_scripts_dir, tmp_path):
    """An unscoped session gets a plain statement, not the error line.

    Routing it to "unavailable" would make that text noise on every unscoped
    session, and noise stops being read.
    """
    _workspace(tmp_path, set_workspace=False)
    ctx = _context(run_hook, hook_scripts_dir, tmp_path, OWNER)
    assert "Workflow: none active. Last verify: (no workspace set)." in ctx
    assert "unavailable" not in ctx


def test_card_is_source_neutral(run_hook, hook_scripts_dir, tmp_path):
    """The card never says "after compact".

    ``workspace/detect.py`` carries no matcher, so it fires on ``startup``,
    ``resume``, ``fork`` and ``compact`` alike. Compaction-specific wording
    would be false three times in four.
    """
    _workspace(tmp_path, project_md=_project_md())
    for source in ("startup", "resume", "compact"):
        out = run_hook(
            hook_scripts_dir / "workspace/detect.py",
            {
                "session_id": OWNER,
                "hook_event_name": "SessionStart",
                "source": source,
            },
            cwd=tmp_path,
        )
        ctx = out.get("hookSpecificOutput", {}).get("additionalContext", "")
        assert "Workflow: none active." in ctx, source
        assert "compact" not in ctx.lower(), source
