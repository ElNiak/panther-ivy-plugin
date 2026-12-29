"""Documented MCP calls must use parameter names the tools actually accept.

`.claude/rules/plan-mode.md` Step 4 documented the `plan_approved` append as
``ivy_workflow_state(..., payload={...})`` for months. There is no ``payload``
parameter; the keyword is ``state``. That block is the single call the whole
plan-mode hand-off chain depends on, and the error surfaces only when someone
actually makes the call -- a plan-mode session is rare, and the failure is silent
from the reader's point of view.

Every other documented `append_journal` call in the plugin already used `state`,
so this was one outlier among many correct sites. That is precisely the shape a
grep-based guard catches and a human review does not.

The parameter sets are the MCP tools' own, extracted by AST from
``ivy_lsp/mcp/tools/`` and covering **all 21 tools** in ``_TOOL_METADATA``. When
a tool gains a parameter, add it to ``DOCUMENTED_TOOL_PARAMS``
(``tests/_shared_helpers.py``) in the same change -- a rejected doc is a louder
failure than a doc that silently teaches a broken call.

The snapshot is committed so that the scan runs in every checkout, the engine's
or not. ``tests/test_parity_guard.py`` holds it equal to the hooks' table
``TOOL_PARAMS`` always, and to the engine's own declarations wherever an ivy-lsp
checkout is found; a missing checkout fails there unless ``IVY_LSP_ABSENT=1``
states the absence.
"""

import json
import re
import sys
from pathlib import Path

import pytest

from tests._shared_helpers import DOCUMENTED_TOOL_PARAMS

pytestmark = pytest.mark.unit

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(_PLUGIN_ROOT / "hooks" / "scripts"))
from lib.workflow_state.context import _KNOWN_WORKFLOWS  # noqa: E402

# Directories that are a historical record, or vendored third-party code, rather
# than live instruction. `.venv` and `site-packages` matter since this guard began
# scanning `*.py`: walking a vendored `.venv` took the scan from ~5 s to ~94 s
# while contributing no plugin doc.
_SKIP_DIRS = {
    ".harness-audit",
    ".backup",
    "node_modules",
    ".git",
    ".venv",
    "site-packages",
    "__pycache__",
}

_CALL_RE = {
    tool: re.compile(rf"\b{tool}\s*\(", re.MULTILINE) for tool in DOCUMENTED_TOOL_PARAMS
}
_KWARG_RE = re.compile(r"(\w+)\s*=")


def _scanned_files():
    """Markdown docs and Python sources both teach these calls.

    Scanning only ``*.md`` left this guard blind to the exact defect it was
    written for. The ``payload=`` sites are Python *string literals*: hook
    scripts under ``hooks/scripts/`` embed whole directives instructing the model
    to make the call, so the broken invocation ships to the model from a ``.py``
    file that no markdown scan can see.

    This file is skipped -- its docstring quotes the broken call the scan was
    written for.
    """
    self_path = Path(__file__).resolve()
    for suffix in ("*.md", "*.py"):
        for path in _PLUGIN_ROOT.rglob(suffix):
            if any(part in _SKIP_DIRS for part in path.parts):
                continue
            if path.resolve() == self_path:
                continue
            yield path


def _call_bodies(text: str, pattern: re.Pattern):
    """Yield ``(offset, argument_text)`` per call, matching parens so nesting is safe.

    The offset is each call's own position. Deriving it later from
    ``text.index(body)`` instead finds the *first* occurrence, so N identical
    calls all report the first one's line and ``set()`` then collapses them to
    one entry. Repeated directive strings are exactly that shape -- three gate
    dispatches in ``gate_handlers.py`` embed the same call -- and the offenders
    list is the completion checklist for a rename, so under-reporting it lets an
    executor fix one site and believe the job is done.
    """
    for match in pattern.finditer(text):
        depth = 0
        start = match.end()
        for index in range(match.end() - 1, len(text)):
            char = text[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    yield match.start(), text[start:index]
                    break
        # An unterminated call (a truncated snippet) yields nothing rather than
        # running to end-of-file and reporting every later kwarg as this call's.


@pytest.mark.parametrize("tool", sorted(DOCUMENTED_TOOL_PARAMS))
def test_documented_calls_use_real_parameter_names(tool):
    allowed = DOCUMENTED_TOOL_PARAMS[tool]
    offenders = []
    for path in _scanned_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for offset, body in _call_bodies(text, _CALL_RE[tool]):
            for kwarg in _KWARG_RE.findall(body):
                if kwarg not in allowed:
                    line = text[:offset].count("\n") + 1
                    offenders.append(
                        f"{path.relative_to(_PLUGIN_ROOT)}:{line} "
                        f"{tool}(... {kwarg}=...) -- not a parameter of {tool}"
                    )
    assert not offenders, (
        f"{tool} documented with unknown parameter(s):\n  "
        + "\n  ".join(sorted(set(offenders)))
        + f"\nValid parameters: {sorted(allowed)}"
    )


# A quoted literal after `workflow=` or `target_workflow=`. A placeholder such as
# `workflow="<name>"` holds a character outside the class and is not a value.
# The quote may be backslash-escaped: hook scripts embed these calls in strings.
_WORKFLOW_VALUE_RE = re.compile(r"""\bworkflow\s*=\s*\\?["']([A-Za-z_-]+)\\?["']""")
_TARGET_WORKFLOW_VALUE_RE = re.compile(
    r"""\btarget_workflow\s*=\s*\\?["']([A-Za-z_-]+)\\?["']"""
)

# Not instruction: tests seed unknown names on purpose.
_NOT_INSTRUCTION = {"tests"}

_PROBE_CASES = _PLUGIN_ROOT / "scripts" / "probe" / "cases"
_SEEDED_WORKFLOW_RE = re.compile(r"\bworkflow(?::| set to) ([a-z][a-z_-]*)")


def _instruction_files():
    """The scanned files a model or a maintainer reads as instruction."""
    for path in _scanned_files():
        parts = path.relative_to(_PLUGIN_ROOT).parts
        if not any(part in _NOT_INSTRUCTION for part in parts):
            yield path


def test_documented_workflow_values_are_known_workflows():
    """A documented ``ivy_workflow_state(... workflow="X" ...)`` is a write of X.

    The engine warns on an unknown name and writes it anyway. The hooks then
    treat the flag as naming no workflow: the edit gates skip, PROJECT.md
    renders ``mode: idle`` and no overlay loads. A skill that teaches a name
    outside the set switches all of that off for whoever follows it. A
    ``target_workflow=`` value is held to the same set, because the
    orchestrator validates it against the set before it dispatches.
    """
    offenders = []
    for path in _instruction_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        found = [
            (offset, match.group(1))
            for offset, body in _call_bodies(text, _CALL_RE["ivy_workflow_state"])
            for match in _WORKFLOW_VALUE_RE.finditer(body)
        ]
        found += [
            (match.start(), match.group(1))
            for match in _TARGET_WORKFLOW_VALUE_RE.finditer(text)
        ]
        for offset, name in found:
            if name not in _KNOWN_WORKFLOWS:
                line = text[:offset].count("\n") + 1
                offenders.append(
                    f"{path.relative_to(_PLUGIN_ROOT)}:{line} names workflow {name!r}"
                )
    assert not offenders, (
        "documented calls name a workflow the value set does not hold:\n  "
        + "\n  ".join(sorted(set(offenders)))
        + f"\nKnown workflows: {sorted(_KNOWN_WORKFLOWS)}"
    )


# A quoted literal after `phase=`. `phase_hint=` and the other phase-bearing keys
# are different words and do not match. A placeholder such as `phase="<phase>"`
# holds a character outside the class and is not a value.
_PHASE_VALUE_RE = re.compile(r"""\bphase\s*=\s*\\?["']([A-Za-z0-9_.-]+)\\?["']""")
# An unquoted value in prose, as in `(workflow=refine, phase=preflight)`.
_BARE_PHASE_VALUE_RE = re.compile(r"\bphase\s*=\s*([A-Za-z0-9][A-Za-z0-9_.-]*)")
_PHASE_VALUES = frozenset("01234567")


def test_documented_phase_values_are_numerals():
    """A documented ``ivy_workflow_state(... phase="X" ...)`` is a write of X.

    A phase value is the number of the last phase a specialist finished,
    written as a string from "0" to "7". Nothing downstream refuses another
    string: the engine stores it and the status row prints it, while the hook
    that owes G1 on the builder's "2" never fires for a label. The skills are
    therefore where the rule holds, and a skill that teaches a label switches
    that gate off for whoever follows it. Inside ``skills/`` an unquoted
    ``phase=<word>`` in prose is held to the same set, because a reader takes
    it for the value to write.
    """
    offenders = []
    for path in _instruction_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(_PLUGIN_ROOT)
        found = [
            (offset, match.group(1))
            for offset, body in _call_bodies(text, _CALL_RE["ivy_workflow_state"])
            for match in _PHASE_VALUE_RE.finditer(body)
        ]
        if rel.parts[0] == "skills":
            found += [
                (match.start(), match.group(1))
                for match in _BARE_PHASE_VALUE_RE.finditer(text)
            ]
        for offset, value in found:
            if value not in _PHASE_VALUES:
                line = text[:offset].count("\n") + 1
                offenders.append(f"{rel}:{line} names phase {value!r}")
    assert not offenders, (
        "documented calls name a phase that is not a numeral string:\n  "
        + "\n  ".join(sorted(set(offenders)))
        + f"\nPhase values: {sorted(_PHASE_VALUES)}"
    )


def _strings(value):
    """Yield every string inside a decoded JSON value.

    A case is decoded before it is searched because a seeded flag sits inside
    a JSON string. In the raw text its line breaks are backslash-n escapes, so
    the escape's ``n`` touches ``workflow`` and no word boundary separates
    them: a search of the raw text never sees a value on the flag's first line.
    """
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def test_probe_cases_seed_known_workflows():
    """A wire case that seeds or sets a workflow must name one that exists.

    A case seeding a retired name still runs, but it then exercises the
    unknown-name path instead of the behaviour it was written to observe.
    """
    cases = sorted(_PROBE_CASES.glob("*.json"))
    assert cases, f"no wire case found under {_PROBE_CASES}"
    offenders = [
        f"{case.name} names workflow {name!r}"
        for case in cases
        for text in _strings(json.loads(case.read_text(encoding="utf-8")))
        for name in _SEEDED_WORKFLOW_RE.findall(text)
        if name not in _KNOWN_WORKFLOWS
    ]
    assert not offenders, "\n  ".join(offenders)
