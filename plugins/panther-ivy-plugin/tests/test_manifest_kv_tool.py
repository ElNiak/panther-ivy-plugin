"""``ivy_manifest`` is a parsed key/value tool: a FAIL is a finding; the digest counts manifests.

The PostToolUse hooks that parse ivy-tools results take their tools from
``lib/hook_utils/parsed_tools.py``. ``ivy_manifest`` is one of the key/value
tools there, so:

* ``record/workflow-error.py``, inside an active workflow, journals a validate
  FAIL in the tool's own words (``FINDING_PHRASES``) with ``"finding": true``:
  a manifest that is not valid is the tool working. An ERROR, and a reply with a
  false ``success`` and no reason (a refused ``refresh``), are still tool
  failures and keep "MCP tool returned failure". A PASS or VACUOUS journals
  nothing.
* ``render/tool-result.py`` prints a one-line user digest built from the
  reply's own keys: ``Manifests`` (the reply's ``total_manifests``) for validate
  and info; ``Not valid`` and ``Not checked`` for validate; ``Measured``, ``Not
  measured`` and ``No metadata`` for staleness, plus ``Stale`` naming the stale
  manifests on a staleness PASS, at most ``NAMES_SHOWN_PER_LINE`` of them and the
  rest counted. Every count is printed at zero. The reply's ``all_valid`` is
  never read: it is true when nothing was checked. A reply carrying none of
  these keys digests to the renderer's no-pairs line.
* The cap on names per line is one public constant in
  ``lib/hook_utils/rendered_result.py``, which the renderer's nothing-to-prove
  cut imports rather than keeping its own copy.

Result dicts are either verbatim server results (``fixtures/ivy_manifest/``) or
built by the engine's own outcome builders and wrapped in the handler's own
top-level keys, so no outcome here is written by hand. Each reaches the hooks
as the reply Claude Code delivers: the engine's own ``_format_result`` text,
opening with the reply header the hooks read.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
RECORD_WORKFLOW_ERROR = HOOK_SCRIPTS / "record" / "workflow-error.py"
RECORD_JOURNAL_STAMP = HOOK_SCRIPTS / "record" / "journal-stamp.py"
RENDER_TOOL_RESULT = HOOK_SCRIPTS / "render" / "tool-result.py"
HOOKS_JSON = PLUGIN_ROOT / "hooks" / "hooks.json"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ivy_manifest"

TOOL = "ivy_manifest"
_TOOL_PREFIX = "mcp__plugin_panther-ivy-plugin_ivy-tools__"
_SESSION_ID = "manifest-kv-test-1"
_STAMP_SESSION_ID = "1a163885-b717-437a-bbe4-ee84a8e05c1a"

# The engine's builders need a root only for a call that matched no manifest.
_NO_ROOT = "/nonexistent-workspace-root"

REFRESH_REFUSAL = "rfc_source is required for mode='refresh'"
FIVE_MANIFESTS = (
    "protocol-testing/bgp/rfc4271_requirements.yaml",
    "protocol-testing/quic/rfc9000_requirements.yaml",
    "protocol-testing/quic/rfc9001_requirements.yaml",
    "protocol-testing/coap/rfc7252_requirements.yaml",
    "protocol-testing/minip/minip1_requirements.yaml",
)


# ---------------------------------------------------------------- the replies


def _live(name: str) -> dict:
    """A verbatim server result from ``fixtures/ivy_manifest/<name>.json``."""
    return json.loads((FIXTURES / f"{name}.json").read_text())


def _wire(result: dict, tool: str = TOOL) -> list[dict]:
    """``result`` as the runtime hands it to a hook: the engine's reply text.

    The engine's ``_format_result`` puts the reply header on the body, and
    gives a result with no ``outcome`` its floor first, as the server does.
    """
    format_result = _parity.import_engine("ivy_lsp.mcp.tools")._format_result
    return [{"type": "text", "text": format_result(tool, json.loads(json.dumps(result)))}]


def _traceability() -> ModuleType:
    return _parity.import_engine("ivy_lsp.mcp.tools.traceability_extraction")


def _validate_reply(readings: list) -> dict:
    """A validate reply as the handler builds it around the engine's outcome.

    Args:
        readings: The engine's ``_ManifestReading``s, in the reply's order.

    Returns:
        ``results``, ``total_manifests``, ``all_valid`` and ``outcome``, each
        result shaped as the handler writes it: a refuted manifest carries a
        warning, any other none (an unchecked one is still ``valid``).
    """
    t = _traceability()
    results = []
    for reading in readings:
        warnings = ["Missing metadata section"] if reading.verdict == t._REFUTED else []
        results.append(
            {"path": reading.path, "warnings": warnings, "info": [], "valid": not warnings}
        )
    return {
        "results": results,
        "total_manifests": len(results),
        "all_valid": all(r["valid"] for r in results),
        "outcome": t._validate_outcome(readings, _NO_ROOT, ""),
    }


def _staleness_reply(readings: list) -> dict:
    """A staleness reply as the handler builds it around the engine's outcome.

    Args:
        readings: The engine's ``_ManifestReading``s, in the reply's order.

    Returns:
        ``reports`` and ``outcome``: a manifest with nothing to measure gets the
        handler's ``no_metadata`` report, every other one its full report.
    """
    t = _traceability()
    reports: list[dict] = []
    for reading in readings:
        if reading.verdict == t._NO_OBLIGATIONS:
            reports.append(
                {
                    "path": reading.path,
                    "status": "no_metadata",
                    "info": ["No metadata section; cannot check staleness."],
                }
            )
            continue
        measured = reading.verdict == t._DISCHARGED
        reports.append(
            {
                "path": reading.path,
                "is_stale": reading.stale,
                "reasons": ["Content hash differs from source document."] if reading.stale else [],
                "info": [] if measured else [reading.cause],
                "content_hash_match": (not reading.stale) if measured else None,
                "obsoleted_by": "",
                "updated_by": "",
            }
        )
    return {"reports": reports, "outcome": t._staleness_outcome(readings, _NO_ROOT, "")}


def _reading(path: str, verdict_name: str, cause: str = "", stale: bool = False):
    """One engine ``_ManifestReading``; ``verdict_name`` names the engine constant."""
    t = _traceability()
    return t._ManifestReading(path, getattr(t, verdict_name), cause, stale)


def _validate_fail() -> dict:
    return _validate_reply([_reading("a.yaml", "_REFUTED"), _reading("b.yaml", "_DISCHARGED")])


def _validate_error() -> dict:
    return _validate_reply([_reading("a.yaml", "_UNEVALUATED", "RFC offline")])


def _refresh_refused_bare() -> dict:
    """The refused refresh as the handler returns it: no outcome."""
    return _traceability().error_response(REFRESH_REFUSAL)


def _refresh_refused_typed() -> dict:
    """The same refusal as the server delivers it, its floor outcome attached (live)."""
    reply = _live("refresh_refused")
    assert reply["message"] == REFRESH_REFUSAL
    return reply


def _staleness_refused() -> dict:
    """Staleness refused before its loop: no reports, a typed ERROR."""
    t = _traceability()
    h = _parity.import_engine("ivy_lsp.mcp.tools._helpers")
    o = _parity.import_engine("ivy_lsp.mcp.outcome")
    return h._typed(
        t.error_response("RFC service not initialized."),
        t._MANIFEST_TOOL,
        o.ERROR,
        "environment_missing",
    )


# ---------------------------------------------------------------- the hooks, as subprocesses


def _error_payloads(result: dict, *, active: bool = True, mode: str = "validate") -> list[dict]:
    """Drive ``record/workflow-error.py`` once and return the ``error`` payloads it wrote.

    Args:
        result: The tool's reply.
        active: Whether a workflow is active in the workspace.
        mode: The call's ``mode``, passed in ``tool_input``.

    Returns:
        The payload of every ``error`` row in the workspace's journal.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        state_dir = Path(tmpdir) / "protocol-testing" / "bgp" / ".panther-ivy"
        state_dir.mkdir(parents=True)
        if active:
            (state_dir / "active-workflow").write_text(
                yaml.safe_dump(
                    {
                        "workflow": "review",
                        "phase": "1",
                        "started": "2026-01-01T00:00:00+00:00",
                        "session_id": _SESSION_ID,
                    }
                )
            )
        env = os.environ.copy()
        env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        env["IVY_WORKSPACE_ROOT"] = tmpdir
        run = subprocess.run(
            [sys.executable, str(RECORD_WORKFLOW_ERROR)],
            input=json.dumps(
                {
                    "session_id": _SESSION_ID,
                    "tool_name": _TOOL_PREFIX + TOOL,
                    "tool_input": {"protocol": "bgp", "mode": mode},
                    "tool_response": _wire(result),
                }
            ),
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )
        assert run.returncode == 0, run.stderr
        journal = state_dir / "workflow-journal.yaml"
        entries = yaml.safe_load(journal.read_text()) if journal.exists() else []
        return [e["payload"] for e in entries or [] if e["type"] == "error"]


def _digest(
    result: dict,
    *,
    tool: str = TOOL,
    tool_input: dict | None = None,
    replied_by: str | None = None,
) -> str | None:
    """Drive ``render/tool-result.py`` once and return its status line.

    ``replied_by`` names the tool whose formatter rendered the reply, when it
    is not the tool the hook is told ran.
    """
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    run = subprocess.run(
        [sys.executable, str(RENDER_TOOL_RESULT)],
        input=json.dumps(
            {
                "session_id": _SESSION_ID,
                "tool_name": _TOOL_PREFIX + tool,
                "tool_input": tool_input or {"protocol": "bgp"},
                "tool_response": _wire(result, replied_by or tool),
            }
        ),
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
    )
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout) if run.stdout.strip() else {}
    return out.get("systemMessage")


def _load_hook(monkeypatch: pytest.MonkeyPatch, path: Path, name: str) -> ModuleType:
    """Import a hook script (its file name has a hyphen) as a module."""
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def parsed_tools(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    from lib.hook_utils import parsed_tools

    return parsed_tools


@pytest.fixture
def rendered_result(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    from lib.hook_utils import rendered_result

    return rendered_result


# ---------------------------------------------------------------- the tables


def test_the_manifest_tool_is_a_parsed_key_value_tool(parsed_tools):
    assert TOOL in parsed_tools.KV_SUMMARY_TOOLS
    assert TOOL in parsed_tools.PARSED_TOOLS
    assert TOOL not in parsed_tools.VERDICT_TOOLS
    assert TOOL not in parsed_tools.FAILURE_PHRASES


def test_the_manifest_tools_fail_has_its_own_finding_phrase(parsed_tools):
    assert parsed_tools.FINDING_PHRASES.get(TOOL) == "the manifest validation failed"


def test_the_parsed_tools_matcher_runs_on_the_manifest_tool():
    """The matcher the renderer is registered on is the one the journal writer shares."""
    entries = json.loads(HOOKS_JSON.read_text())["hooks"]["PostToolUse"]
    (matcher,) = [
        entry["matcher"]
        for entry in entries
        if any(h["command"].endswith("/render/tool-result.py") for h in entry["hooks"])
    ]
    assert re.fullmatch(matcher, _TOOL_PREFIX + TOOL)


# ---------------------------------------------------------------- the journal


def test_a_validate_fail_journals_a_finding_in_the_tools_words():
    assert _error_payloads(_validate_fail()) == [
        {
            "pattern": "the manifest validation failed: 1 of 2 manifest(s) not valid",
            "tool": TOOL,
            "recoverable": True,
            "finding": True,
        }
    ]


def test_a_validate_error_is_still_a_tool_failure():
    """No manifest could be checked: the tool did not work, so it is no finding."""
    assert _error_payloads(_validate_error()) == [
        {"pattern": "MCP tool returned failure: RFC offline", "tool": TOOL, "recoverable": True}
    ]


@pytest.mark.parametrize(
    "build",
    [_refresh_refused_bare, _refresh_refused_typed],
    ids=["no-outcome", "floor-outcome"],
)
def test_a_refused_refresh_is_still_a_tool_failure(build: Callable[[], dict]):
    assert _error_payloads(build(), mode="refresh") == [
        {
            "pattern": f"MCP tool returned failure: {REFRESH_REFUSAL}",
            "tool": TOOL,
            "recoverable": True,
        }
    ]


@pytest.mark.parametrize(
    ("fixture", "mode"),
    [
        ("validate_pass", "validate"),
        ("validate_vacuous_empty_scope", "validate"),
        ("staleness_pass", "staleness"),
        ("info", "info"),
    ],
)
def test_a_reply_that_reports_no_failure_journals_nothing(fixture: str, mode: str):
    assert _error_payloads(_live(fixture), mode=mode) == []


def test_a_validate_fail_outside_a_workflow_journals_nothing():
    assert _error_payloads(_validate_fail(), active=False) == []


# ---------------------------------------------------------------- the digest

_LINE = f"[ivy-render] {TOOL}: "


def test_the_digest_counts_a_live_validate_pass():
    assert _digest(_live("validate_pass")) == (_LINE + "Manifests=3, Not valid=0, Not checked=0")


def test_the_digest_counts_the_manifests_a_validate_fail_found_not_valid():
    assert _digest(_validate_fail()) == _LINE + "Manifests=2, Not valid=1, Not checked=0"


def test_the_digest_counts_a_not_valid_and_an_unchecked_manifest_apart():
    reply = _validate_reply(
        [
            _reading("a.yaml", "_REFUTED"),
            _reading("b.yaml", "_DISCHARGED"),
            _reading("c.yaml", "_UNEVALUATED", "RFC offline"),
        ]
    )
    assert _digest(reply) == _LINE + "Manifests=3, Not valid=1, Not checked=1"


def test_the_digest_of_a_validate_error_says_nothing_was_checked():
    """The reply's ``all_valid`` is true here, which is why the digest never reads it."""
    reply = _validate_reply(
        [
            _reading("a.yaml", "_UNEVALUATED", "RFC offline"),
            _reading("b.yaml", "_UNEVALUATED", "RFC offline"),
        ]
    )
    assert reply["all_valid"] is True
    assert reply["outcome"]["status"] == "ERROR"
    assert _digest(reply) == _LINE + "Manifests=2, Not valid=0, Not checked=2"


def test_the_digest_prints_zero_counts_for_a_live_vacuous_validate():
    assert _digest(_live("validate_vacuous_empty_scope")) == (
        _LINE + "Manifests=0, Not valid=0, Not checked=0"
    )


def test_the_digest_of_one_valid_manifest_names_no_isolate():
    reply = _validate_reply(
        [_reading("protocol-testing/bgp/rfc4271_requirements.yaml", "_DISCHARGED")]
    )
    assert _digest(reply) == _LINE + "Manifests=1, Not valid=0, Not checked=0"


def test_the_digest_of_a_live_staleness_pass_says_none_is_stale():
    assert _digest(_live("staleness_pass"), tool_input={"mode": "staleness"}) == (
        _LINE + "Measured=2, Not measured=0, No metadata=1, Stale=none"
    )


def test_the_digest_names_the_one_stale_manifest():
    path = "protocol-testing/bgp/rfc4271_requirements.yaml"
    reply = _staleness_reply([_reading(path, "_DISCHARGED", stale=True)])
    assert _digest(reply, tool_input={"mode": "staleness"}) == (
        _LINE + f"Measured=1, Not measured=0, No metadata=0, Stale={path}"
    )


def test_the_digest_caps_the_stale_names_at_three_and_counts_the_rest():
    reply = _staleness_reply([_reading(p, "_DISCHARGED", stale=True) for p in FIVE_MANIFESTS])
    first, second, third = FIVE_MANIFESTS[:3]
    assert _digest(reply, tool_input={"mode": "staleness"}) == (
        _LINE
        + "Measured=5, Not measured=0, No metadata=0, "
        + f"Stale={first}; {second}; {third}; +2 more"
    )


def test_the_digest_names_exactly_three_stale_manifests_with_no_remainder():
    reply = _staleness_reply([_reading(p, "_DISCHARGED", stale=True) for p in FIVE_MANIFESTS[:3]])
    first, second, third = FIVE_MANIFESTS[:3]
    assert _digest(reply, tool_input={"mode": "staleness"}) == (
        _LINE + f"Measured=3, Not measured=0, No metadata=0, Stale={first}; {second}; {third}"
    )


def test_the_digest_of_a_vacuous_staleness_names_no_stale_list():
    reply = _staleness_reply(
        [_reading("protocol-testing/minip/minip1_requirements.yaml", "_NO_OBLIGATIONS")]
    )
    assert reply["outcome"]["status"] == "VACUOUS"
    assert _digest(reply, tool_input={"mode": "staleness"}) == (
        _LINE + "Measured=0, Not measured=0, No metadata=1"
    )


def test_the_digest_of_a_staleness_error_names_no_stale_list():
    """``witness.stale`` is present and empty here: only a PASS says what is stale."""
    reply = _staleness_reply(
        [_reading("protocol-testing/bgp/rfc4271_requirements.yaml", "_UNEVALUATED", "RFC offline")]
    )
    assert reply["outcome"]["status"] == "ERROR"
    assert reply["outcome"]["evidence"]["witness"]["stale"] == []
    assert _digest(reply, tool_input={"mode": "staleness"}) == (
        _LINE + "Measured=0, Not measured=1, No metadata=0"
    )


def test_the_digest_counts_the_manifests_a_live_info_listed():
    assert _digest(_live("info"), tool_input={"mode": "info"}) == _LINE + "Manifests=3"


@pytest.mark.parametrize(
    ("build", "mode"),
    [
        (_refresh_refused_bare, "refresh"),
        (_refresh_refused_typed, "refresh"),
        (_staleness_refused, "staleness"),
    ],
    ids=["refresh-no-outcome", "refresh-floor-outcome", "staleness-refused"],
)
def test_a_reply_with_nothing_to_count_digests_to_the_no_pairs_line(
    build: Callable[[], dict], mode: str
):
    assert _digest(build(), tool_input={"mode": mode}) == (
        f"[ivy-noop] {TOOL} rendered no key/value pairs"
    )


def test_the_manifest_pairs_belong_to_the_manifest_tool_alone():
    """The same live reply, read as another key/value tool's, gains no manifest pair."""
    assert _digest(_live("validate_pass"), tool="ivy_coverage", replied_by=TOOL) == (
        "[ivy-noop] ivy_coverage rendered no key/value pairs"
    )


def test_another_key_value_tools_digest_is_unchanged():
    audit_file = "protocol-testing/bgp/bgp_utils/bgp_type.ivy"
    reply: dict[str, Any] = {
        "axioms": [],
        "axiom_count": 0,
        "uninterpreted_sorts": [],
        "isolates": [],
        "trusted": False,
        "summary": "the model did not compile",
        "file": audit_file,
        "mode": "audit",
        "outcome": {
            "tool": "ivy_assumptions",
            "status": "FAIL",
            "reason": "diagnostic_error",
            "detail": "the model did not compile",
        },
    }
    assert (
        _digest(
            reply, tool="ivy_assumptions", tool_input={"relative_path": audit_file, "mode": "audit"}
        )
        == f"[ivy-render] ivy_assumptions: File={audit_file}, Trusted=False, Axioms=0"
    )


# ---------------------------------------------------------------- the shared cap


def test_the_names_shown_per_line_is_one_public_constant(rendered_result):
    assert rendered_result.NAMES_SHOWN_PER_LINE == 3


def test_the_renderer_keeps_no_copy_of_the_cap():
    """The renderer binds no module-level number of its own, under any name.

    Read from the source, so a copy re-added beside the import is caught
    whatever it is called.
    """
    numbers = [
        node
        for node in ast.parse(RENDER_TOOL_RESULT.read_text()).body
        if isinstance(node, (ast.Assign, ast.AnnAssign))
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, int)
        and not isinstance(node.value.value, bool)
    ]
    assert numbers == [], [ast.unparse(node) for node in numbers]


def test_the_renderer_imports_the_shared_cap(monkeypatch, rendered_result):
    """Equal small ints are one object anyway, so the import itself is checked too."""
    renderer = _load_hook(monkeypatch, RENDER_TOOL_RESULT, "render_tool_result_cap_shared")
    assert renderer.NAMES_SHOWN_PER_LINE is rendered_result.NAMES_SHOWN_PER_LINE
    imported = {
        alias.name
        for node in ast.walk(ast.parse(RENDER_TOOL_RESULT.read_text()))
        if isinstance(node, ast.ImportFrom) and node.module == "lib.hook_utils.rendered_result"
        for alias in node.names
    }
    assert "NAMES_SHOWN_PER_LINE" in imported


# ---------------------------------------------------------------- the stamp


def test_the_stamp_writes_nothing_for_a_manifest_reply(tmp_path):
    """The reply names no journal row, so the stamp writes none and ends on its no-op line."""
    state = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy"
    state.mkdir(parents=True)
    journal = state / "workflow-journal.yaml"
    journal.write_text(
        yaml.safe_dump(
            [
                {
                    "ts": "2026-09-21T12:00:00+00:00",
                    "type": "progress",
                    "workflow": "review",
                    "phase": "1",
                    "payload": {"detail": "aaaaaaaaaaaa"},
                    "event_id": "aaaaaaaaaaaa",
                    "session_id": None,
                }
            ]
        )
    )
    # The hook's own run record lands under observability/; the workspace's
    # protocol tree, where every journal and record lives, must stay as it was.
    protocol_tree = tmp_path / "protocol-testing"
    before = {p: p.read_bytes() for p in protocol_tree.rglob("*") if p.is_file()}
    env = dict(os.environ)
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    proc = subprocess.run(
        [sys.executable, str(RECORD_JOURNAL_STAMP)],
        input=json.dumps(
            {
                "session_id": _STAMP_SESSION_ID,
                "tool_name": _TOOL_PREFIX + TOOL,
                "tool_input": {"mode": "validate", "protocol": "bgp"},
                "tool_response": _wire(_live("validate_pass")),
            }
        ),
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["systemMessage"].startswith("[ivy-noop]")
    assert {p: p.read_bytes() for p in protocol_tree.rglob("*") if p.is_file()} == before
