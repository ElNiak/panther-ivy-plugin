"""The G2/G3/G4/G5 dispatch directives read as ordered instructions.

Hook-review ticket 30, site 13. G2's list ran 1, 2, 3, 5, 6, 7 and G3's
1, 2, 4, 5, 6, 7, 8. A model reading about a step 4 that does not exist either
goes looking for it or concludes something was withheld, and neither is what
the gate asks for. G3's "Before spawning critics" step also sat AFTER the step
that spawns them; it now comes first.

Hook-review ticket 44 added G4, whose directive lives in
``record/workflow-error.py`` rather than ``gate_handlers``: it ran 1, 2, 3, 3b,
3a, 5, 6, 7, 8 -- no step 4, and 3b before 3a. A lettered step is invisible to a
digits-only pattern, so the check now reads a letter as a step and refuses it.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from hooks.scripts.posttooluse.gates import gate_handlers as gh

pytestmark = pytest.mark.unit

_WORKFLOW_ERROR = (
    Path(__file__).resolve().parent.parent
    / "hooks"
    / "scripts"
    / "record"
    / "workflow-error.py"
)

#: A step marker at the start of a line: its number, and its letter if it has one.
_STEP = re.compile(r"(?m)^(\d+)([a-z]?)\. ")


def _assert_numbered_without_a_gap(directive: str) -> None:
    steps = _STEP.findall(directive)
    assert steps, "the directive lost its numbered steps"
    assert [f"{n}{letter}" for n, letter in steps if letter] == [], steps
    numbers = [int(n) for n, _ in steps]
    assert numbers == list(range(1, len(numbers) + 1)), numbers


def _g4_directive() -> str:
    spec = importlib.util.spec_from_file_location("g4_workflow_error", _WORKFLOW_ERROR)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._build_g4_directive("status: PASS", "bgp", "nct")


def _directive_for(gate: str, capsys) -> str:
    ctx = {"protocol_dir": "", "workflow_ctx": None, "file_path": "/w/bgp_open.ivy"}
    if gate == "g5":
        ctx["artifacts"] = {"output_dir": "/tmp/run-001", "experiment_summary": {}}
    getattr(gh, f"dispatch_{gate}")(ctx)
    return json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]


@pytest.mark.parametrize("gate", ["g2", "g3", "g5"])
def test_every_directive_numbers_its_steps_without_a_gap(gate, capsys):
    _assert_numbered_without_a_gap(_directive_for(gate, capsys))


def test_g4_numbers_its_steps_without_a_gap():
    _assert_numbered_without_a_gap(_g4_directive())


def test_g4_audits_407_before_the_vacuous_hypothesis():
    """The ``ivy_assumptions`` audit is how #407 is checked, so it follows the
    step that lists #407 and precedes the VACUOUS step (the old 3a before 3b).
    """
    directive = _g4_directive()
    assert directive.index("#407 is the one check") < directive.index(
        "A `VACUOUS` status"
    )


def test_g3_gathers_its_inputs_before_the_step_that_spawns_the_critics(capsys):
    directive = _directive_for("g3", capsys)
    assert directive.index("Before spawning critics") < directive.index("asymmetric 2-of-3 vote")
