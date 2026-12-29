#!/usr/bin/env python3
"""Tests for adversarial-gate dispatch hooks (G2-G5).

Verifies the trigger-detector hooks emit the expected `additionalContext`
directive when their conditions are met and stay silent otherwise. Also
verifies they write `gate_dispatched` breadcrumbs to the workflow journal.

After PR3, G2/G3/G5 are dispatched via the parametric runner
`posttooluse/gates/run-gate.py --id g{2,3,5}` (logic in
`posttooluse/gates/gate_handlers.py`). G4 remains in
`record/workflow-error.py` (not collapsed; G4 is a verify-time gate
not part of the G2/G3/G5 pattern).
"""

import json
import os
import tempfile
from pathlib import Path

import pytest
import yaml

from hooks.scripts.posttooluse.gates import gate_handlers as gh
from tests._shared_helpers import (
    GATE_SESSION_ID as _SESSION_ID,
    IVY_VERIFY,
    RECORD_WORKFLOW_ERROR,
    make_workspace as _make_workspace,
    read_journal as _read_journal,
    run_gate_hook as _run,
)

PLUGIN_ROOT = str(Path(__file__).resolve().parent.parent)
SCRIPTS = Path(PLUGIN_ROOT) / "hooks" / "scripts"

RUN_GATE = str(SCRIPTS / "posttooluse/gates/run-gate.py")


# ----- posttooluse/gates/run-gate.py --id g2 (G2 modeling) -----

def test_g2_emits_on_layer_edit_during_build():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="build", phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws["layer_file"]}},
            extra_argv=["--id", "g2"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert "[G2 modeling gate]" in ctx
        assert "g2_modeling.md" in ctx
        events = _read_journal(ws["journal"])
        assert any(e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g2" for e in events)


def _is_noop_envelope(out: "dict | None") -> bool:
    """True for the strict-literal `[ivy-noop]` envelope (no additionalContext)."""
    if out is None:
        return False
    sm = out.get("systemMessage", "")
    if not sm.startswith("[ivy-noop]"):
        return False
    hook = out.get("hookSpecificOutput") or {}
    return "additionalContext" not in hook


def test_g2_silent_on_test_spec_edit():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="build", phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws["test_file"]}},
            extra_argv=["--id", "g2"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)


def test_g2_silent_when_no_workflow():
    with tempfile.TemporaryDirectory() as tmpdir:
        proto = Path(tmpdir) / "protocol-testing" / "bgp"
        (proto / "bgp_stack").mkdir(parents=True)
        layer = proto / "bgp_stack" / "bgp_open.ivy"
        layer.write_text("#lang ivy1.7\n")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": str(layer)}},
            extra_argv=["--id", "g2"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)


# ----- posttooluse/gates/run-gate.py --id g3 (G3 test-spec) -----

def test_g3_emits_on_test_spec_edit_during_build():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="build", phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws["test_file"]}},
            extra_argv=["--id", "g3"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert "[G3 test-spec gate]" in ctx
        assert "g3_testspec.md" in ctx
        events = _read_journal(ws["journal"])
        assert any(e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g3" for e in events)


def test_g3_silent_on_layer_edit():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="build", phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws["layer_file"]}},
            extra_argv=["--id", "g3"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)


def test_g3_card_gathers_the_test_files_coverage_against_its_own_protocol():
    """The card asks `stats` for the test file and its protocol, uncut, never the matrix.

    Without a full index a test-file path fails, and the card says what to do then.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="build", phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws["test_file"]}},
            extra_argv=["--id", "g3"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert (
            'ivy_coverage(mode="stats", protocol=<protocol>, relative_path=<file_path>, compact=False)'
            in ctx
        )
        # compact=False renders every uncovered id under this heading; the
        # result key `_uncovered_ids_full` is never in the text the model reads.
        assert "with every uncovered id listed under its `### Uncovered (all N)` heading" in ctx
        assert "_uncovered_ids_full" not in ctx
        assert 'mode="matrix"' not in ctx
        assert "get_test_scope" in ctx
        assert "`ivy_index()` and call again" in ctx
        assert "the figure is protocol-wide" in ctx


# ----- G2 and G3 follow the edit, not one workflow -----

_EDIT_GATES = [
    ("g2", "layer_file", "[G2 modeling gate]"),
    ("g3", "test_file", "[G3 test-spec gate]"),
]


@pytest.mark.parametrize("gate,target,marker", _EDIT_GATES)
@pytest.mark.parametrize("workflow", ["build", "refine", "review"])
def test_an_edit_gate_fires_under_every_workflow_that_edits_model_code(
    gate, target, marker, workflow
):
    """A model edit is audited wherever it is made.

    Tied to one workflow, the gate let a fix applied during refine or review
    reach no critic. The directive names the workflow that is active, because
    the same text is delivered under three.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow=workflow, phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws[target]}},
            extra_argv=["--id", gate],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert marker in ctx
        assert f"`{workflow}` workflow is active" in ctx
        events = _read_journal(ws["journal"])
        assert any(
            e["type"] == "gate_dispatched" and e["payload"]["gate"] == gate for e in events
        )


@pytest.mark.parametrize("gate,target,marker", _EDIT_GATES)
@pytest.mark.parametrize("workflow", ["triage", "experiment", "scaffold"])
def test_an_edit_gate_skips_outside_the_edit_path_workflows(gate, target, marker, workflow):
    """Outside build, refine and review the gate records nothing and says why.

    Triage and experiment author no model code. ``scaffold`` is not a workflow
    name, so a flag that still carries it gates nothing.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow=workflow, phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws[target]}},
            extra_argv=["--id", gate],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)
        assert workflow in out["systemMessage"], out["systemMessage"]
        assert not any(e["type"] == "gate_dispatched" for e in _read_journal(ws["journal"]))


# ----- G2 and G3 audit only the files of the workflow's own protocol -----


def _home(root: Path, protocol: str, workflow: str = "build") -> Path:
    """A protocol directory whose active workflow is this session's."""
    home = root / "protocol-testing" / protocol
    (home / ".panther-ivy").mkdir(parents=True)
    flag = {
        "workflow": workflow,
        "phase": "write",
        "started": "2026-01-01T00:00:00+00:00",
        "session_id": _SESSION_ID,
    }
    (home / ".panther-ivy" / "active-workflow").write_text(yaml.safe_dump(flag))
    return home


def _ivy_file(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#lang ivy1.7\n")
    return path


def _edit(root: Path, path: Path) -> dict:
    """What the hook answers an edit of ``path``, run as ``hooks.json`` registers it."""
    out = _run(
        RUN_GATE,
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "Edit",
            "tool_input": {
                "file_path": str(path),
                "old_string": "#lang ivy1.7",
                "new_string": "#lang ivy1.7\n",
            },
        },
        extra_argv=["--id", "g2,g3"],
        env_overrides={"IVY_WORKSPACE_ROOT": str(root)},
    )
    assert out is not None
    return out


def _owed(home: Path) -> "list[tuple[str, str]]":
    """The (gate, artifact) pair of each gate the home's journal records as owed."""
    return [
        (e["payload"]["gate"], e["payload"]["artifact"])
        for e in _read_journal(str(home / ".panther-ivy" / "workflow-journal.yaml"))
        if e["type"] == "gate_dispatched"
    ]


def _assert_not_audited(out: dict, tag: str, path: Path, directory: str) -> str:
    """The write is reported to the user and, in one plain sentence, to the model."""
    line = out["systemMessage"]
    assert line.startswith(
        f"{tag} not owed on {path.name}: it lies outside this checkout's "
        f"{directory}, so no gate audits it"
    ), line
    context = out["hookSpecificOutput"]["additionalContext"]
    assert os.path.realpath(path) in context
    assert f"outside this checkout's `{directory}`" in context
    assert context.endswith("so no gate audits it.")
    assert "\n" not in context and ". " not in context and "**" not in context
    assert len(context.encode()) <= 4096
    return context


@pytest.mark.parametrize("workflow", ["build", "refine", "review"])
@pytest.mark.parametrize(
    "tag,relative",
    [
        ("[G2 modeling gate]", "protocol-testing/quic/quic_stack/quic_frame.ivy"),
        ("[G3 test-spec gate]", "protocol-testing/quic/quic_tests/quic_test_max.ivy"),
        # A directory whose name only begins with the protocol's name.
        ("[G2 modeling gate]", "protocol-testing/bgp_old/bgp_open.ivy"),
    ],
)
def test_a_file_of_another_protocol_raises_no_gate_and_says_so(
    tmp_path, tag, relative, workflow
):
    home = _home(tmp_path, "bgp", workflow)
    path = _ivy_file(tmp_path / relative)
    context = _assert_not_audited(
        _edit(tmp_path, path), tag, path, "protocol-testing/bgp/"
    )
    assert "standard library" not in context
    assert _owed(home) == []


def test_a_standard_library_file_raises_no_gate_and_is_named_as_shared(tmp_path):
    home = _home(tmp_path, "bgp")
    path = _ivy_file(tmp_path / "ivy" / "include" / "1.7" / "udp_impl.ivy")
    context = _assert_not_audited(
        _edit(tmp_path, path), "[G2 modeling gate]", path, "protocol-testing/bgp/"
    )
    assert "the standard library, which every protocol shares" in context
    assert _owed(home) == []


_NESTED = "protocol-testing/apt/apt_protocols/quic/quic_stack/quic_frame.ivy"


def test_the_attack_models_own_workflow_audits_the_protocols_it_holds(tmp_path):
    """``apt`` holds a copy of several protocols, and all of them are its own files."""
    home = _home(tmp_path, "apt")
    path = _ivy_file(tmp_path / _NESTED)
    out = _edit(tmp_path, path)
    assert out["systemMessage"].startswith("[G2 modeling gate] dispatched on ")
    assert _owed(home) == [("g2", str(path))]


def test_a_protocols_workflow_does_not_audit_its_copy_in_the_attack_model(tmp_path):
    """The copy shares the protocol's name, not its directory."""
    home = _home(tmp_path, "quic")
    path = _ivy_file(tmp_path / _NESTED)
    _assert_not_audited(
        _edit(tmp_path, path), "[G2 modeling gate]", path, "protocol-testing/quic/"
    )
    assert _owed(home) == []


def test_a_protocol_directory_reached_through_a_link_still_holds_its_files(tmp_path):
    """The two spellings of one directory are one directory, whichever the edit used."""
    real = tmp_path / "models"
    home = _home(real, "bgp")
    root = tmp_path / "checkout"
    root.mkdir()
    (root / "protocol-testing").symlink_to(real / "protocol-testing")
    path = _ivy_file(home / "bgp_stack" / "bgp_open.ivy")
    linked = root / "protocol-testing" / "bgp" / "bgp_stack" / "bgp_open.ivy"
    _edit(root, path)
    _edit(root, linked)
    assert _owed(home) == [("g2", str(path)), ("g2", str(linked))]


def test_a_file_spelled_in_another_case_is_still_the_protocols(tmp_path):
    """Where the disk ignores case, two spellings of a directory are one directory."""
    home = _home(tmp_path, "bgp")
    path = _ivy_file(home / "bgp_stack" / "bgp_open.ivy")
    other_case = tmp_path / "Protocol-Testing" / "BGP" / "bgp_stack" / "bgp_open.ivy"
    if not other_case.exists():
        pytest.skip("this disk tells the two spellings apart")
    out = _edit(tmp_path, other_case)
    assert out["systemMessage"].startswith("[G2 modeling gate] dispatched on ")
    assert _owed(home) == [("g2", str(other_case))]
    assert path.exists()


def test_a_file_that_does_not_exist_is_measured_by_its_directories(tmp_path):
    home = _home(tmp_path, "bgp")
    inside = home / "new_layer" / "bgp_new.ivy"
    _edit(tmp_path, inside)
    assert _owed(home) == [("g2", str(inside))]
    outside = tmp_path / "protocol-testing" / "quic" / "new_layer" / "quic_new.ivy"
    _assert_not_audited(
        _edit(tmp_path, outside), "[G2 modeling gate]", outside, "protocol-testing/bgp/"
    )
    assert _owed(home) == [("g2", str(inside))]


def test_the_same_protocol_in_another_checkout_raises_no_gate(tmp_path):
    """The line says whose directory it means: the file's own path names one like it."""
    home = _home(tmp_path / "ours", "bgp")
    path = _ivy_file(tmp_path / "theirs" / "protocol-testing" / "bgp" / "bgp_open.ivy")
    _assert_not_audited(
        _edit(tmp_path / "ours", path),
        "[G2 modeling gate]",
        path,
        "protocol-testing/bgp/",
    )
    assert _owed(home) == []


@pytest.mark.parametrize(
    "relative",
    [
        "ivy/include_extra/udp_impl.ivy",
        "my_ivy/include/udp_impl.ivy",
        "ivy/models/include/udp_impl.ivy",
    ],
)
def test_a_path_that_only_resembles_the_librarys_is_not_called_shared(
    tmp_path, relative
):
    _home(tmp_path, "bgp")
    path = _ivy_file(tmp_path / relative)
    context = _assert_not_audited(
        _edit(tmp_path, path), "[G2 modeling gate]", path, "protocol-testing/bgp/"
    )
    assert "standard library" not in context


def test_a_link_in_the_protocol_to_a_shared_file_raises_no_gate(tmp_path):
    """The edit changes the file the link leads to, and the sentence names that file."""
    home = _home(tmp_path, "bgp")
    shared = _ivy_file(tmp_path / "ivy" / "include" / "1.7" / "udp_impl.ivy")
    link = home / "udp_impl.ivy"
    link.symlink_to(shared)
    context = _assert_not_audited(
        _edit(tmp_path, link), "[G2 modeling gate]", link, "protocol-testing/bgp/"
    )
    assert "the standard library, which every protocol shares" in context
    assert _owed(home) == []


def test_the_plugin_homes_workflow_audits_every_protocol(tmp_path):
    """Its directory is ``protocol-testing/``, so only a file beyond it is outside."""
    home = _home(tmp_path, ".")
    inside = _ivy_file(tmp_path / "protocol-testing" / "bgp" / "bgp_open.ivy")
    _edit(tmp_path, inside)
    assert _owed(home) == [("g2", str(inside))]
    outside = _ivy_file(tmp_path / "scratch" / "bgp_open.ivy")
    _assert_not_audited(
        _edit(tmp_path, outside), "[G2 modeling gate]", outside, "protocol-testing/"
    )


@pytest.mark.parametrize("workflow,active", [("triage", "triage"), (None, "none")])
def test_a_file_outside_the_protocol_is_reported_only_where_a_gate_would_be_owed(
    tmp_path, workflow, active
):
    """Without a workflow that audits edits the line gives the workflow as the reason.

    A session that owns no flag has no protocol directory to measure against. No
    gate can be recorded for it, inside a protocol or out, and the line says so.
    """
    _home(tmp_path, "bgp", workflow or "build")
    if workflow is None:
        flag = tmp_path / "protocol-testing/bgp/.panther-ivy/active-workflow"
        flag.write_text(flag.read_text().replace(_SESSION_ID, "another-session"))
    path = _ivy_file(tmp_path / "protocol-testing" / "quic" / "quic_frame.ivy")
    out = _edit(tmp_path, path)
    assert _is_noop_envelope(out)
    assert (
        f"g2 fires only under build, refine, review; active workflow: {active}"
        in out["systemMessage"]
    )


def test_a_session_with_two_flags_is_told_so_not_that_no_workflow_is_active(tmp_path):
    """Two flags of one session name no single home, so no gate can be filed."""
    homes = [_home(tmp_path, "bgp"), _home(tmp_path, "quic", "refine")]
    out = _edit(tmp_path, _ivy_file(homes[0] / "bgp_open.ivy"))
    assert _is_noop_envelope(out)
    assert (
        "g2 fires only under build, refine, review; active workflow: undecided, "
        "this session has more than one (build in bgp, refine in quic)"
        in out["systemMessage"]
    )
    assert "active workflow: none" not in out["systemMessage"]
    assert [_owed(home) for home in homes] == [[], []]


def test_the_flags_of_other_sessions_are_not_counted_as_this_ones(tmp_path):
    """Two peers at work leave this session with no workflow, not with two."""
    homes = [_home(tmp_path, "bgp"), _home(tmp_path, "quic", "refine")]
    for home in homes:
        flag = home / ".panther-ivy" / "active-workflow"
        flag.write_text(flag.read_text().replace(_SESSION_ID, f"peer-{home.name}"))
    out = _edit(tmp_path, _ivy_file(homes[0] / "bgp_open.ivy"))
    assert _is_noop_envelope(out)
    assert "active workflow: none" in out["systemMessage"]
    assert "more than one" not in out["systemMessage"]


# ----- posttooluse/gates/run-gate.py --id g5 (G5 trace-analysis) -----

IVY_COMPILE = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_compile"
IVY_IUT_TEST = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_iut_test"
SERENA_DIAGNOSTICS = "mcp__plugin_panther-ivy-plugin_serena__ivy_diagnostics"


def test_g5_emits_on_iut_test_completion(posttooluse_seeds):
    """G5 fires on an ivy_iut_test reply, its artifacts read from the reply header.

    The runtime hands the hook the reply's text blocks, opening with the
    header the engine writes: the run's ``output_dir``,
    ``verdict``, ``test_name`` and ``iut_name`` are header lines.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="iut-pass")
        output_dir = str(Path(tmpdir) / "outputs" / "run-001")
        tool_response = posttooluse_seeds.blocks(
            posttooluse_seeds.reply("ivy_iut_test_fail", output_dir=output_dir)
        )
        out = _run(
            RUN_GATE,
            {"tool_name": IVY_IUT_TEST,
             "tool_response": tool_response},
            extra_argv=["--id", "g5"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert "[G5 trace-analysis gate]" in ctx
        assert "g5_trace.md" in ctx
        assert "must NOT invoke `ivy_iut_test`" in ctx
        events = _read_journal(ws["journal"])
        g5 = [e for e in events
              if e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g5"]
        assert g5
        assert g5[0]["payload"]["artifact"] == str(Path(tmpdir) / "outputs" / "run-001")
        assert g5[0]["payload"]["artifacts"]["verdict"] == "fail"
        assert g5[0]["payload"]["artifacts"]["test_name"] == "bgp_server_test_session"
        assert g5[0]["payload"]["artifacts"]["iut_name"] == "frr_bgp"


_POINTER = {"digest": "cd" * 32, "size": 42, "sub_kind": "tool_output", "protocol": "bgp"}


@pytest.mark.parametrize("preserved", [_POINTER, None], ids=["kept", "absent"])
def test_g5_dispatch_carries_the_runs_preserved_output(posttooluse_seeds, preserved):
    """The gate's determination cites the run its critics judged; the row names it."""
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="iut-pass")
        tool_response = posttooluse_seeds.blocks(
            posttooluse_seeds.reply(
                "ivy_iut_test_fail",
                output_dir=str(Path(tmpdir) / "outputs" / "run-001"),
                preserved_output=preserved,
            )
        )
        _run(
            RUN_GATE,
            {"tool_name": IVY_IUT_TEST, "tool_response": tool_response},
            extra_argv=["--id", "g5"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        (g5,) = [e for e in _read_journal(ws["journal"])
                 if e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g5"]
        if preserved is None:
            assert "preserved_output" not in g5["payload"]
        else:
            assert g5["payload"]["preserved_output"] == preserved


def test_g5_survives_a_non_dict_experiment_summary(capsys):
    """A scalar where a dict was expected must not crash the directive.

    ``experiment_summary`` comes from the tool's own output, so its shape
    is not guaranteed. The read happens *after* the ``gate_dispatched``
    journal append, so an AttributeError here would leave a recorded gate
    dispatch with no directive telling anyone to run it.
    """
    gh.dispatch_g5(
        {
            "artifacts": {
                "output_dir": "/tmp/run-001",
                "protocol": "bgp",
                "test_name": "bgp_server_test_session",
                "iut_name": "frr_bgp",
                "verdict": "fail",
                "experiment_summary": "test_passed=True",
            },
            "protocol_dir": "",
            "workflow_ctx": None,
        }
    )

    out = json.loads(capsys.readouterr().out)
    ctx = out["hookSpecificOutput"]["additionalContext"]
    assert "test_passed=<unknown>" in ctx


def test_g5_dispatches_on_a_reply_the_server_cut(posttooluse_seeds):
    """A long run's artifacts survive the server's cut, so G5 still dispatches.

    An IUT reply carries up to 10 KB of captured log tails against an
    8000-char default cap. The cut applies to the body alone and the reply
    header is put on after it, so the run's output directory and verdict are
    always whole and G5 has them to dispatch on.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="iut-pass")
        text = posttooluse_seeds.truncate(
            posttooluse_seeds.text("ivy_iut_test_fail"), at=10
        )
        _run(
            RUN_GATE,
            {"tool_name": IVY_IUT_TEST,
             "tool_response": posttooluse_seeds.blocks(text)},
            extra_argv=["--id", "g5"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        (g5,) = [e for e in _read_journal(ws["journal"])
                 if e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g5"]
        assert g5["payload"]["artifacts"]["output_dir"] == "outputs/ivy-iut-run-001"
        assert g5["payload"]["artifacts"]["verdict"] == "fail"


def test_g5_silent_on_other_tools(posttooluse_seeds):
    with tempfile.TemporaryDirectory() as tmpdir:
        out = _run(
            RUN_GATE,
            {"tool_name": IVY_VERIFY,
             "tool_response": posttooluse_seeds.payload(
                 "ivy_verify_pass")["tool_response"]},
            extra_argv=["--id", "g5"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)


def test_g5_ignores_a_bare_tool_name(posttooluse_seeds):
    """PostToolUse delivers the FULL MCP name; a bare one is not an ivy call.

    Asserted on the noop *reason*, not merely on noop-ness: an unfixed
    ``run-gate.py`` also no-ops here, but only because ``parse_input``
    returned ``None`` after failing to JSON-parse the content blocks. The
    watched-tools check is what must reject it.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        _make_workspace(tmpdir, workflow="refine", phase="iut-pass")
        out = _run(
            RUN_GATE,
            {"tool_name": "ivy_iut_test",
             "tool_response": posttooluse_seeds.blocks(
                 posttooluse_seeds.text("ivy_iut_test_fail"))},
            extra_argv=["--id", "g5"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)
        assert "not watched by g5" in out["systemMessage"], out["systemMessage"]


# ----- record/workflow-error.py G4 branch -----

def test_g4_emits_with_pass_status_hint_on_the_verify_fixture(posttooluse_seeds):
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="executed")
        payload = posttooluse_seeds.payload("ivy_verify_pass")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": payload["tool_name"],
             "tool_response": payload["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert "[G4 verification gate]" in ctx
        assert "g4_verification.md" in ctx
        assert "has returned (PASS)" in ctx
        assert "(PASS)" in out["systemMessage"]
        events = _read_journal(ws["journal"])
        assert any(e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g4"
                   for e in events)


def test_g4_does_not_audit_an_error_envelope(posttooluse_seeds):
    """A tool that broke has refuted nothing: its reply reads ERROR, never FAIL.

    ``_format_result`` routes a falsy ``success`` with a message to
    ``format_error``, and the reply header states the outcome ``safe_tool``
    derives for it, ERROR ``internal_error``. Read as a failure, it would send
    three G4 critics to audit a verification that never ran. The error is
    still journalled.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="executed")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": IVY_VERIFY,
             "tool_response": posttooluse_seeds.blocks(
                 posttooluse_seeds.error_render())},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        assert "not dispatched" in out["systemMessage"], out["systemMessage"]
        events = _read_journal(ws["journal"])
        assert not any(e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g4"
                       for e in events)
        errors = [e for e in events if e["type"] == "error"]
        assert errors and errors[0]["payload"]["pattern"] == (
            "MCP tool returned failure: Unknown error"
        )


def test_g4_reports_fail_on_the_reply_the_runtime_delivers(
    posttooluse_seeds,
):
    """A failing verify's reply header says FAIL, and G4 audits it.

    The fixture's ``_result`` is a failing verify's dict, verbatim from the
    ivy-mcp log, with the outcome the engine computes for it (FAIL
    ``diagnostic_error``), and
    its reply is the engine's render: the hint must be FAIL and the error
    event must name the failure in the tool's own words with the real detail.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="executed")
        payload = posttooluse_seeds.payload("ivy_verify_error_structured")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": payload["tool_name"],
             "tool_input": payload["tool_input"],
             "tool_response": payload["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert "has returned (FAIL)" in ctx
        assert "(FAIL)" in out["systemMessage"]
        events = _read_journal(ws["journal"])
        assert any(e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g4"
                   for e in events)
        errors = [e for e in events if e["type"] == "error"]
        assert errors and errors[0]["payload"]["pattern"] == (
            "verification failed: ping_application.ivy:5: unknown type: ip.endpoint"
        )


@pytest.mark.parametrize("preserved", [_POINTER, None], ids=["kept", "absent"])
def test_g4_dispatch_carries_the_verify_runs_preserved_output(
    posttooluse_seeds, preserved
):
    """The verify run the G4 critics judge is cited by the pointer the engine returned."""
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="executed")
        payload = posttooluse_seeds.payload("ivy_verify_error_structured")
        reply = posttooluse_seeds.reply(
            "ivy_verify_error_structured", preserved_output=preserved
        )
        _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": payload["tool_name"],
             "tool_input": payload["tool_input"],
             "tool_response": posttooluse_seeds.blocks(reply)},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        (g4,) = [e for e in _read_journal(ws["journal"])
                 if e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g4"]
        if preserved is None:
            assert "preserved_output" not in g4["payload"]
        else:
            assert g4["payload"]["preserved_output"] == preserved


def _iut_failure_payload(posttooluse_seeds, **outcome_changes) -> dict:
    """The structured failed-run seed, its outcome edited by ``outcome_changes``."""
    payload = posttooluse_seeds.payload("ivy_iut_test_fail_structured")
    outcome = dict(payload["_result"]["outcome"], **outcome_changes)
    payload["tool_response"] = posttooluse_seeds.blocks(
        posttooluse_seeds.reply("ivy_iut_test_fail_structured", outcome=outcome)
    )
    return payload


def _journalled_patterns(posttooluse_seeds, payload: dict) -> "list[str]":
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="experiment", phase="2")
        _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": payload["tool_name"],
             "tool_input": payload["tool_input"],
             "tool_response": payload["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        return [e["payload"]["pattern"] for e in _read_journal(ws["journal"])
                if e["type"] == "error"]


def test_a_failed_iut_run_is_journalled_in_its_own_words(posttooluse_seeds):
    """A run the implementation failed is a refuted check, not a tool that broke.

    On the shape the runtime delivers, a FAIL fills ``error`` from the
    outcome's detail, so the journal used to read ``MCP tool returned
    failure: <test> failed against <iut>`` -- the prefix a tool that raised
    gets too.
    """
    patterns = _journalled_patterns(
        posttooluse_seeds, posttooluse_seeds.payload("ivy_iut_test_fail_structured")
    )
    assert patterns == [
        "the run failed against the implementation: "
        "bgp_speaker_test_update failed against frr_bgp"
    ]


def test_an_iut_run_that_raised_is_still_a_tool_failure(posttooluse_seeds):
    """The contract's ERROR means the tool broke before reaching a verdict."""
    payload = _iut_failure_payload(
        posttooluse_seeds,
        status="ERROR",
        reason="internal_error",
        detail="the run raised before reaching a verdict",
    )
    assert _journalled_patterns(posttooluse_seeds, payload) == [
        "MCP tool returned failure: the run raised before reaching a verdict"
    ]


def test_a_failed_run_whose_detail_mentions_a_timeout_is_still_a_failure(posttooluse_seeds):
    """A contract FAIL is never a timeout; a timeout is INCOMPLETE."""
    payload = _iut_failure_payload(
        posttooluse_seeds,
        detail="bgp_speaker_test_update failed against frr_bgp: hold timer timed out",
    )
    assert _journalled_patterns(posttooluse_seeds, payload) == [
        "the run failed against the implementation: "
        "bgp_speaker_test_update failed against frr_bgp: hold timer timed out"
    ]


def test_g4_silent_when_no_workflow(posttooluse_seeds):
    with tempfile.TemporaryDirectory() as tmpdir:
        proto = Path(tmpdir) / "protocol-testing" / "bgp"
        proto.mkdir(parents=True)
        payload = posttooluse_seeds.payload("ivy_verify_pass")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": payload["tool_name"],
             "tool_response": payload["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)


def test_g4_silent_on_other_tools(posttooluse_seeds):
    with tempfile.TemporaryDirectory() as tmpdir:
        _make_workspace(tmpdir, workflow="refine", phase="compiled")
        payload = posttooluse_seeds.payload("ivy_compile_fail")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": payload["tool_name"],
             "tool_response": payload["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        # ivy_compile is in WATCHED_TOOLS but G4 directive is gated on ivy_verify only.
        if out is not None:
            ctx = out["hookSpecificOutput"].get("additionalContext", "")
            assert "[G4 verification gate]" not in ctx


def test_a_passing_iut_run_whose_logs_say_timed_out_journals_nothing(
    posttooluse_seeds,
):
    """Captured evidence is not a diagnosis.

    An ``ivy_iut_test`` reply's body embeds the tails of ``test_stdout`` /
    ``test_stderr`` / ``iut_logs``. BGP logs say "hold timer expired" and
    "connection timed out" on entirely healthy runs, so a timeout search over
    the whole reply turns a PASS into a durable ``error`` event in the
    workflow journal.
    """
    from lib.outcome_contract import PASS, evidence, make

    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="experiment", phase="iut-pass")
        passed = make(
            "ivy_iut_test",
            PASS,
            evidence_=evidence("checks", evaluated=1, discharged=1),
        )
        text = posttooluse_seeds.reply(
            "ivy_iut_test_fail", verdict="pass", outcome=passed
        ).replace(
            "bgpd: NOTIFICATION sent", "bgpd: hold timer expired, connection timed out"
        )
        assert "hold timer expired" in text
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": IVY_IUT_TEST,
             "tool_response": posttooluse_seeds.blocks(text)},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)
        assert not [e for e in _read_journal(ws["journal"]) if e["type"] == "error"]


def test_a_compile_failure_mentioning_a_timeout_is_still_a_compile_failure(
    posttooluse_seeds,
):
    """The Error Summary is evidence about the failure, not its classification."""
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="compile")
        text = posttooluse_seeds.text("ivy_compile_fail").replace(
            "bgp_open_message.ivy: line 42: error: unresolved symbol: hold_time",
            "z3 timed out while solving the isolate",
        )
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": IVY_COMPILE,
             "tool_response": posttooluse_seeds.blocks(text)},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)
        errors = [e for e in _read_journal(ws["journal"]) if e["type"] == "error"]
        assert errors and errors[0]["payload"]["pattern"] == (
            "compilation failed: z3 timed out while solving the isolate"
        )


def test_a_real_timeout_render_is_journalled_as_a_timeout(posttooluse_seeds):
    """Both of ivy-lsp's timeout paths, including the one that never says so."""
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="executed")
        text = posttooluse_seeds.timeout_render(
            "Tool queued too long (>30s). Other tools may be stuck.", "ivy_verify"
        )
        _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": IVY_VERIFY,
             "tool_response": posttooluse_seeds.blocks(text)},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        errors = [e for e in _read_journal(ws["journal"]) if e["type"] == "error"]
        assert errors and errors[0]["payload"]["pattern"] == "Operation timed out"


def test_workflow_error_ignores_a_bare_tool_name(posttooluse_seeds):
    """Same as the G5 case: the bare name is what the May refactor left behind.

    Asserted on the noop reason so the test cannot pass for the wrong
    reason — an unfixed hook also no-ops, but with the *same* message, so
    this one discriminates only together with its full-name twin above.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        _make_workspace(tmpdir, workflow="refine", phase="executed")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": "ivy_verify",
             "tool_response": posttooluse_seeds.payload(
                 "ivy_verify_pass")["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)
        assert "not watched for errors" in out["systemMessage"], out["systemMessage"]


def test_workflow_error_ignores_serenas_same_named_tool(posttooluse_seeds):
    """Serena also exposes ``ivy_diagnostics``; its result is not ivy-lsp markdown.

    This case is GREEN before and after B3b — the unfixed hook rejects every
    full MCP name, Serena's included. It is a regression guard against a
    base-name-only match, not evidence of the bug being fixed; the positive
    evidence is the ivy-tools twin above.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="executed")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": SERENA_DIAGNOSTICS,
             "tool_response": posttooluse_seeds.blocks(
                 posttooluse_seeds.error_render())},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)
        assert "not watched for errors" in out["systemMessage"], out["systemMessage"]
        assert not _read_journal(ws["journal"])


# ---------------------------------------------------------------------------
# A deferred gate's ABSTAIN holds its protocol; nothing re-dispatches
# ---------------------------------------------------------------------------
# G2, G3, G4 and G5 are drained by the orchestrator, and for them every vote
# that is not SOUND ends with the loop's reading of the dissent and the user's
# accept or fix. The directive each gate's hook writes says so, and no longer
# asks for a second round of critics or a re-run.

_HELD = "ask the user accept or fix"


def _assert_held_routing(ctx: str) -> None:
    abstain = ctx[ctx.index("On VERDICT_ABSTAIN"):]
    assert _HELD in abstain
    assert "the gate is held" in abstain
    assert "Re-dispatch" not in abstain
    assert "ABSTAIN cycles" not in abstain


def test_g2_abstain_holds_the_gate():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="build", phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws["layer_file"]}},
            extra_argv=["--id", "g2"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        _assert_held_routing(out["hookSpecificOutput"]["additionalContext"])


def test_g3_abstain_holds_the_gate():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="build", phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws["test_file"]}},
            extra_argv=["--id", "g3"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        _assert_held_routing(out["hookSpecificOutput"]["additionalContext"])


def test_g4_abstain_holds_the_gate(posttooluse_seeds):
    with tempfile.TemporaryDirectory() as tmpdir:
        _make_workspace(tmpdir, workflow="refine", phase="executed")
        payload = posttooluse_seeds.payload("ivy_verify_pass")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": payload["tool_name"], "tool_response": payload["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]
        _assert_held_routing(ctx)
        assert "NOT authoritative" in ctx[ctx.index("On VERDICT_ABSTAIN"):]


def test_g5_abstain_holds_the_gate(posttooluse_seeds):
    with tempfile.TemporaryDirectory() as tmpdir:
        _make_workspace(tmpdir, workflow="refine", phase="iut-pass")
        output_dir = str(Path(tmpdir) / "outputs" / "run-001")
        out = _run(
            RUN_GATE,
            {
                "tool_name": IVY_IUT_TEST,
                "tool_response": posttooluse_seeds.blocks(
                    posttooluse_seeds.reply("ivy_iut_test_fail", output_dir=output_dir)
                ),
            },
            extra_argv=["--id", "g5"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]
        _assert_held_routing(ctx)
        assert "never licenses reporting the run as clean" in ctx
