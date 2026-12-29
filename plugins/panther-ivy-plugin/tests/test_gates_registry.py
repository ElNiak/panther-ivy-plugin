#!/usr/bin/env python3
"""Registry-mechanism tests for `posttooluse/gates/registry.py`.

These tests check static properties of the `GATES` dict and `Gate`
dataclass — they do NOT subprocess into `run-gate.py` to verify
end-to-end dispatch. End-to-end coverage lives in
`tests/test_gate_hooks.py` (subprocess-driven against the runner with
`extra_argv=["--id", "g{2,3,5}"]`). The two test files are
intentionally non-overlapping: deleting either would leave a real
coverage gap.

What we cover here:

- `GATES` keys are exactly `{g2, g3, g5, g0b}` (catches accidental
  additions/removals). This line said `{g2, g3, g5}` until wave 3, while the
  assertion below it has required `g0b` since the gate was registered — the
  docstring was describing the registry as it was before G0b joined it.
- Each `Gate` entry has the expected scalar field types and
  callable handler fields (catches API drift between
  `registry.py` and `gate_handlers.py`).
- `workflow_required` is consistent with the gate's documented
  scope (G2/G3 under the three workflows that edit model code, G5
  unconstrained), and names only workflows that exist.
- The runner's argparse rejects an unknown `--id` (one
  subprocess call — testing the runner shell, not gate dispatch).
- Handler signatures match the runner's expectations (e.g.,
  `parse_input(hook_input)`, `message_builder(ctx, journal_p)`).
"""

import inspect
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests._hook_run import plugin_python

#: The per-test redirects ``conftest.py``'s autouse fixtures set on
#: ``os.environ``: where a spawned hook's outcome record and side-state land.
_REDIRECTS = ("IVY_OBSERVABILITY_DIR",)


def _isolated_env() -> dict[str, str]:
    """An explicit env, per `test_journal_integrity.py`'s subprocess-isolation discipline.

    A hook inheriting the test session's environment can read a real
    workspace root or plugin root and touch state outside tmp_path. These two
    invocations only exercise argument parsing, but "it doesn't reach the
    filesystem today" is not a property a later edit preserves.

    Built per call, not at import (hook-review ticket 46): the redirects are
    monkeypatched per test, so an env captured once at import carried neither
    -- and ``run_hook_main`` wrote the runner's outcome rows into the LIVE
    record (three on 2026-09-29). A missing redirect raises ``KeyError``
    rather than fall back to the live roots.
    """
    env = {"PATH": os.environ.get("PATH", "")}
    for key in _REDIRECTS:
        env[key] = os.environ[key]
    return env


PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
RUN_GATE = SCRIPTS / "posttooluse" / "gates" / "run-gate.py"

sys.path.insert(0, str(SCRIPTS))
from lib.workflow_state.context import _KNOWN_WORKFLOWS
from posttooluse.gates import gate_handlers
from posttooluse.gates.registry import GATES, Gate


def test_the_isolated_env_carries_the_per_test_redirects(tmp_path):
    """Hook-review ticket 46, item 8: a spawned runner writes under tmp_path.

    ``conftest.py`` redirects ``IVY_OBSERVABILITY_DIR`` per test, by
    monkeypatching ``os.environ``; a session's records and its transients
    both land under it. An env built once at import time does not hold it,
    so the runner fell back to the live root -- three ``run-gate.py`` outcome
    rows reached the live record on 2026-09-29. The builder reads it at call
    time.
    """
    env = _isolated_env()
    assert env["IVY_OBSERVABILITY_DIR"] == str(tmp_path / "observability")
    assert env["PATH"] == os.environ.get("PATH", "")


def test_GATES_dict_has_expected_ids():
    """GATES owns exactly g2, g3, g5, g0b — no more, no fewer."""
    assert set(GATES.keys()) == {"g2", "g3", "g5", "g0b"}


def test_Gate_field_types_are_correct():
    """Each Gate entry has the documented scalar + callable shape."""
    for gid, g in GATES.items():
        assert isinstance(g, Gate)
        assert g.id == gid, f"Gate.id ({g.id!r}) must match registry key ({gid!r})"
        assert isinstance(g.name, str) and g.name, f"{gid}: name must be a non-empty str"
        assert isinstance(g.watched_tools, frozenset), f"{gid}: watched_tools must be frozenset"
        assert g.watched_tools, f"{gid}: watched_tools must be non-empty"
        assert g.workflow_required is None or (
            isinstance(g.workflow_required, frozenset)
            and g.workflow_required
            and all(isinstance(name, str) for name in g.workflow_required)
        ), f"{gid}: workflow_required must be a non-empty frozenset of names, or None"
        for field_name in ("parse_input", "predicate", "dispatch"):
            handler = getattr(g, field_name)
            assert callable(handler), f"{gid}.{field_name} must be callable"


def test_workflow_required_consistency():
    """G2/G3 follow the edit; G5 and G0b are unconstrained.

    Build, refine and review are the three workflows that edit model code.
    Triage repairs the tool stack and experiment runs an implementation, so
    neither is in the set.
    """
    assert GATES["g2"].workflow_required == frozenset({"build", "refine", "review"})
    assert GATES["g3"].workflow_required == frozenset({"build", "refine", "review"})
    assert GATES["g5"].workflow_required is None
    assert GATES["g0b"].workflow_required is None


def test_a_gate_requires_only_workflows_that_exist():
    """A gate tied to a name the value set no longer holds never fires.

    Nothing reports that: the runner returns a skip line and exits 0. So a
    rename of a workflow value that misses the registry is caught here.
    """
    for gid, g in GATES.items():
        if g.workflow_required is None:
            continue
        unknown = sorted(g.workflow_required - _KNOWN_WORKFLOWS)
        assert not unknown, f"{gid} requires {unknown}, which no workflow is named"


def test_watched_tools_match_documented_matchers():
    """Watched-tools sets match the hooks.json matcher contract."""
    # G2 / G3: the `Edit|Write|NotebookEdit` matcher in hooks.json.
    # NotebookEdit is on it although it edits only a notebook's cells.
    assert GATES["g2"].watched_tools == frozenset({"Edit", "Write", "NotebookEdit"})
    assert GATES["g3"].watched_tools == frozenset({"Edit", "Write", "NotebookEdit"})
    # G5 fires on the ivy_iut_test MCP tool only.
    assert GATES["g5"].watched_tools == frozenset({"ivy_iut_test"})


def test_handler_signatures_match_runner_expectations():
    """Handlers expose the parameter shape the runner assumes."""
    for gid, g in GATES.items():
        # parse_input takes one positional arg (hook_input dict).
        params = inspect.signature(g.parse_input).parameters
        assert len(params) == 1, f"{gid}.parse_input must take 1 arg"

        # predicate takes one positional arg (ctx dict).
        params = inspect.signature(g.predicate).parameters
        assert len(params) == 1, f"{gid}.predicate must take 1 arg"

        # dispatch takes one positional arg (ctx dict); returns None
        # (side-effect via append_journal_event + emit_hook_output).
        params = inspect.signature(g.dispatch).parameters
        assert len(params) == 1, f"{gid}.dispatch must take 1 arg"


@pytest.mark.parametrize("bad", ["g99", "g2,g99", ""])
def test_run_gate_argparse_rejects_unknown_id(bad):
    """The runner rejects any --id naming a gate the registry does not hold.

    Covers the comma-separated form too: `--id g2,g3` lets several gates that
    share a matcher run in one process, and a typo in the second position must
    fail as loudly as one in the first rather than silently running only g2.

    Asserts the *diagnostic names the offender*, not argparse's own wording --
    this used to require the literal string "invalid choice", which is a fact
    about argparse's `choices=` implementation rather than about the runner,
    and it broke the moment the list form needed a custom parser.
    """
    result = subprocess.run(
        [plugin_python(), str(RUN_GATE), "--id", bad],
        capture_output=True,
        text=True,
        timeout=5,
        env=_isolated_env(),
    )
    assert result.returncode != 0, f"--id {bad!r} should be rejected"
    assert "g99" in result.stderr or "unknown gate id" in result.stderr, (
        f"the error must name what was wrong; got stderr={result.stderr!r}"
    )


def test_run_gate_accepts_a_comma_separated_gate_list():
    """`--id g2,g3` is accepted: the two share a matcher and one process."""
    result = subprocess.run(
        [plugin_python(), str(RUN_GATE), "--id", "g2,g3"],
        input="",
        capture_output=True,
        text=True,
        timeout=5,
        env=_isolated_env(),
    )
    assert result.returncode == 0, result.stderr


def test_gate_handlers_module_exposes_per_gate_functions():
    """The flat module surface registry.py imports actually exists."""
    for prefix in ("parse", "predicate", "dispatch"):
        for gid in ("g2", "g3", "g5", "g0b"):
            attr = f"{prefix}_{gid}"
            assert hasattr(gate_handlers, attr), (
                f"gate_handlers.{attr} missing — registry.py reference would break"
            )
            assert callable(getattr(gate_handlers, attr))


def test_g5_predicate_gates_missing_output_dir(posttooluse_seeds):
    """Missing output_dir: parse_g5 returns a ctx; predicate_g5 blocks dispatch.

    After F1 (parse_g5 no longer enforces non-empty output_dir), the gate
    condition is owned entirely by predicate_g5. A parseable tool_result
    with no output_dir must yield parse_g5(...) != None (parse succeeds)
    and predicate_g5(ctx) == False (gate blocks dispatch).

    The seed is the frozen ``ivy_iut_test`` reply with ``output_dir``
    deleted from the dict its header is written from — the shape the server
    produces when ``_find_output_dir_*`` finds nothing.
    """
    hook_input = {
        "tool_response": posttooluse_seeds.blocks(
            posttooluse_seeds.reply("ivy_iut_test_fail", output_dir=None)
        )
    }
    ctx = gate_handlers.parse_g5(hook_input)
    assert ctx is not None, "parse_g5 must succeed when tool_response is parseable"
    assert ctx.get("artifacts", {}).get("output_dir", "") == "", (
        "output_dir must be empty string when absent from tool_response"
    )
    assert gate_handlers.predicate_g5(ctx) is False, (
        "predicate_g5 must return False (block dispatch) when output_dir is empty"
    )


@pytest.mark.parametrize(
    "path",
    [
        "p/bgp_stack/bgp_open.ivy",
        "p/bgp_tests/bgp_server_test_session.ivy",
        "p/bgp_tests/bgp_test.ivy",
        "p/quic_test_helpers/quic_frame.ivy",
        "p/x_test_.ivy",
        "p/_test_.ivy",
        "p/notes_test.md",
        "p/layer.ivy.bak",
    ],
)
def test_the_g2_and_g3_predicates_partition_every_path(path):
    """Hook-review ticket 30, site 14 -- MOOT, proved here rather than changed.

    ``run-gate.py``'s ``_dispatch_one`` stops at the first gate that fires, so
    with ``--id g2,g3`` a file that was both a layer and a test spec would get
    one gate. No file is both: ``_is_layer_file`` and ``_is_test_spec`` are
    exact complements over ``.ivy`` names and both false otherwise.
    """
    layer = gate_handlers._is_layer_file(path)
    test_spec = gate_handlers._is_test_spec(path)
    if path.endswith(".ivy"):
        assert layer != test_spec, (path, layer, test_spec)
    else:
        assert not layer and not test_spec


@pytest.mark.parametrize("required,expected_calls", [(None, 0), (frozenset({"build"}), 1)])
def test_the_workflow_context_is_read_only_by_a_gate_that_uses_it(
    monkeypatch, capsys, required, expected_calls
):
    """Hook-review ticket 30, site 16: ``WorkflowContext.current()`` was computed for
    every gate, and G0b and G5 -- no ``workflow_required`` -- threw it away.
    """
    import importlib.util
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location("run_gate_site16", RUN_GATE)
    run_gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run_gate)
    calls = []
    monkeypatch.setattr(
        run_gate, "WorkflowContext",
        SimpleNamespace(current=lambda *args, **kwargs: calls.append(args)),
    )
    monkeypatch.setattr(run_gate, "journal_destination", lambda *args, **kwargs: None)
    gate = SimpleNamespace(
        id="gx", watched_tools=frozenset({"Bash"}), workflow_required=required,
        parse_input=lambda hook_input: {}, predicate=lambda ctx: False,
        dispatch=lambda ctx: None,
    )

    monkeypatch.setitem(run_gate.GATES, "gx", gate)
    monkeypatch.setattr(sys, "argv", ["run-gate.py", "--id", "gx"])
    payload = {"tool_name": "Bash", "tool_input": {"command": "x"}}
    monkeypatch.setattr(run_gate, "read_stdin", lambda: payload)

    run_gate.main()

    assert "gx skipped: predicate returned False" in capsys.readouterr().out
    assert len(calls) == expected_calls, calls


def test_g2_g3_is_the_only_registration_that_shares_a_process():
    """The early return matters only where one process hosts several gates."""
    import json
    import re

    manifest = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    shared = sorted(
        m.group(1)
        for groups in manifest["hooks"].values()
        for group in groups
        for hook in group["hooks"]
        if (m := re.search(r'run-gate\.py" --id (\S+)', hook["command"])) and "," in m.group(1)
    )
    assert shared == ["g2,g3"], shared
