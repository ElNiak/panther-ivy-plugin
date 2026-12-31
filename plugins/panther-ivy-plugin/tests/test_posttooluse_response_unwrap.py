"""Tripwire: a hook that reads ``tool_response`` must unwrap it first.

Sibling of ``tests/test_posttooluse_canonical_field.py``, which pins *which*
stdin field a PostToolUse hook reads. This one pins what the hook may assume
about the field's shape.

The ivy-lsp MCP server renders every tool result to markdown before it leaves
the server, so an ivy-tools ``tool_response`` is a list of content blocks, not
a JSON dict. Two rules follow (ruling R14):

* **Rule A** -- a hook naming the field must import ``unwrap_tool_response``,
  the one helper that reduces every runtime shape to the rendered text.
* **Rule B** -- a file naming the field may not call ``json.loads`` *at all*.

Rule B is deliberately blunt, and the bluntness is the point. The first
version of this tripwire tracked data flow: it counted ``json.loads(x)`` only
where ``x`` was bound from ``.get("tool_response")`` in the same function.
That rule is blind to the shape every consumer in this plugin actually
uses -- ``_parse_output(data.get("tool_response"))`` with the ``json.loads``
one frame down, on a *parameter*. Both real offenders scored zero on it. Worse,
a file that imported the helper but still called ``json.loads`` on the response
scored the same single point as a file that merely lacked the import, so a
half-fixed consumer was indistinguishable from an allowlisted one. Counting the
two rules separately, and counting every ``json.loads`` regardless of what it is
handed, removes both blind spots at the cost of some false positives -- which is
why the allowlist carries an exact pair per file.

``_KNOWN_UNWRAP_OFFENDERS`` is a count-ratchet in the style of
``tests/test_workspace_root_discipline.py``, extended to a ``(missing_import,
json_loads)`` pair. It fails in BOTH directions on BOTH numbers, so a new
offender, a regressed count and a delisted-but-still-broken file all break the
test. Slice B3b emptied the three consumer entries; the ``permanent``
entries stay by design.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOKS_JSON = PLUGIN_ROOT / "hooks" / "hooks.json"

_SCAN_SUBTREE = "hooks/scripts"

# A quoted literal, not the bare word: `unwrap_tool_response` in an __all__
# list must not make the helper's own module look like a reader.
_FIELD_LITERAL_RE = re.compile(r"""(["'])tool_response\1""")

_UNWRAP = "unwrap_tool_response"
_UNWRAP_MODULES = {"lib.hook_utils", "lib.hook_utils.io"}

# Plugin-relative path -> (missing-import count, json.loads count).
# Hand-verified 2026-09-04; see the fix report for the per-file evidence.
#
# permanent:
#   record/askuserquestion.py (1, 2) -- AskUserQuestion is a BUILT-IN tool; its
#     tool_response really is a dict (`answers`, `annotations`), not content
#     blocks. Unwrapping it to text would destroy the structure the hook reads.
#     Both its json.loads are Rule B false positives, and neither touches a
#     tool_response: one reads its own questions.jsonl back to find a dismissed
#     call's row, the other reads back the call's input it kept as issued at
#     PreToolUse (the side-state slot ISSUED_QUESTIONS).
#   observability/observe.py (1, 1) -- records the RAW tool_response verbatim
#     (capped) so the next session captures the wire shape; unwrapping would
#     defeat the capture, which exists precisely because the shape is
#     unconfirmed. Its lone json.loads is a Rule B false positive: it parses the
#     observability JSONL log back in `_session_end_tool_summary`, and never
#     touches a tool_response.
#   lib/ticket_claim.py (1, 0) -- Write and Edit are BUILT-IN tools; their
#     tool_response is a dict, and the claim-line notice reads the lines its
#     `structuredPatch` adds. Unwrapping it to text would destroy the structure
#     the rule reads. It calls no json.loads at all, so only Rule A applies.
#
# B3b cleared the three consumer entries: record/workflow-error.py,
# render/tool-result.py and posttooluse/gates/gate_handlers.py now unwrap and
# hand the text to parse_rendered_result, and `_parse_output` /
# `_parse_tool_result` -- the helpers that carried their json.loads one frame
# down -- are gone rather than merely bypassed.
_KNOWN_UNWRAP_OFFENDERS: dict[str, tuple[int, int]] = {
    "hooks/scripts/record/askuserquestion.py": (1, 2),
    "hooks/scripts/lib/ticket_claim.py": (1, 0),
    # Imports unwrap_tool_response to record `outcome` and `banner` through
    # `rendered_result.reply_header`; the one json.loads left reads its
    # own hook-events.jsonl back at SessionEnd, not a tool_response.
    "hooks/scripts/observability/observe.py": (0, 1),
}


def _imports_unwrap(tree: ast.Module) -> bool:
    """Whether the module imports ``unwrap_tool_response`` from hook_utils."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.module not in _UNWRAP_MODULES:
            continue
        if any(alias.name == _UNWRAP for alias in node.names):
            return True
    return False


def _count_json_loads(tree: ast.Module) -> int:
    """Count every ``json.loads`` call in one parsed module.

    Alias-aware in both directions, mirroring the sibling scanner in
    ``test_workspace_root_discipline.py``: ``import json as j`` makes
    ``j.loads(...)`` count, and ``from json import loads as jl`` makes
    ``jl(...)`` count. What the call is *handed* is deliberately not
    inspected -- see the module docstring.
    """
    json_aliases = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.name == "json"
    }
    loads_names = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "json"
        for alias in node.names
        if alias.name == "loads"
    }

    count = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if (
            isinstance(func, ast.Attribute)
            and func.attr == "loads"
            and isinstance(func.value, ast.Name)
            and func.value.id in json_aliases
        ):
            count += 1
        elif isinstance(func, ast.Name) and func.id in loads_names:
            count += 1
    return count


def scan_unwrap_violations(scan_root: Path) -> dict[str, tuple[int, int]]:
    """Count unwrap-discipline violations per file under ``scan_root``.

    A file is scanned only when its source contains a quoted
    ``"tool_response"`` literal.

    Args:
        scan_root: Plugin root. Only its ``hooks/scripts/`` subtree is walked.

    Returns:
        Mapping of POSIX path relative to ``scan_root`` to a
        ``(missing_import, json_loads)`` pair, for files where at least one of
        the two is non-zero. ``missing_import`` is 1 when the file does not
        import ``unwrap_tool_response`` from ``lib.hook_utils`` /
        ``lib.hook_utils.io``, else 0. ``json_loads`` is the number of
        ``json.loads`` calls anywhere in the file.
    """
    counts: dict[str, tuple[int, int]] = {}
    for path in sorted((scan_root / _SCAN_SUBTREE).rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if not _FIELD_LITERAL_RE.search(source):
            continue
        tree = ast.parse(source)
        pair = (0 if _imports_unwrap(tree) else 1, _count_json_loads(tree))
        if any(pair):
            counts[path.relative_to(scan_root).as_posix()] = pair
    return counts


def test_tool_response_readers_unwrap_before_parsing():
    counts = scan_unwrap_violations(PLUGIN_ROOT)
    drifted = {
        rel: (pair, _KNOWN_UNWRAP_OFFENDERS.get(rel, (0, 0)))
        for rel, pair in counts.items()
        if pair != _KNOWN_UNWRAP_OFFENDERS.get(rel, (0, 0))
    }
    stale = sorted(set(_KNOWN_UNWRAP_OFFENDERS) - set(counts))
    assert not drifted, (
        "tool_response unwrap violations changed -- file: (missing_import, "
        f"json_loads) found vs allowed: {drifted}. Import unwrap_tool_response "
        "from lib.hook_utils and parse the rendered markdown with "
        "parse_rendered_result, or lower the entry in _KNOWN_UNWRAP_OFFENDERS."
    )
    assert not stale, (
        f"_KNOWN_UNWRAP_OFFENDERS lists clean files: {stale}. "
        "Delete those entries -- the ratchet does not tighten itself."
    )


_FIXTURE_MODULES = {
    # Names the field, no unwrap import, no loads -> (1, 0).
    "hooks/scripts/bare.py": 'raw = data.get("tool_response", "")\n',
    # THE CASE THE OLD DATA-FLOW RULE MISSED: the helper is imported and used,
    # but json.loads still runs one frame down on the response -> (0, 1).
    # Under the old rule this scored 1, indistinguishable from a file that
    # merely lacked the import.
    "hooks/scripts/half_fixed.py": (
        "import json\n"
        "from lib.hook_utils import unwrap_tool_response\n"
        "def _parse(raw):\n"
        "    return json.loads(raw)\n"
        "def main(data):\n"
        '    text = unwrap_tool_response(data.get("tool_response"))\n'
        "    return _parse(text)\n"
    ),
    # The other half of the same blind spot: no import AND a helper-level
    # loads -- the real shape of render/tool-result.py -> (1, 1).
    "hooks/scripts/helper_loads.py": (
        "import json\n"
        "def _parse_output(raw):\n"
        "    return json.loads(raw)\n"
        "def main(data):\n"
        '    return _parse_output(data.get("tool_response", ""))\n'
    ),
    # Direct binding then json.loads, still counted -> (1, 1).
    "hooks/scripts/direct_loads.py": (
        "import json\n"
        'raw = data.get("tool_response")\n'
        "parsed = json.loads(raw)\n"
    ),
    # Aliased both ways; two calls -> (1, 2).
    "hooks/scripts/aliased_loads.py": (
        "import json as j\n"
        "from json import loads as jl\n"
        'raw = data.get("tool_response")\n'
        "a = j.loads(raw)\n"
        "b = jl(raw)\n"
    ),
    # json.dumps is not json.loads -> (1, 0).
    "hooks/scripts/dumps_only.py": (
        "import json\n"
        'raw = data.get("tool_response", "")\n'
        "text = json.dumps(raw)\n"
    ),
    # Fully correct: imports the helper, no loads at all -> absent.
    "hooks/scripts/clean.py": (
        "from lib.hook_utils import unwrap_tool_response\n"
        'text = unwrap_tool_response(data.get("tool_response"))\n'
    ),
    # A json.loads in a file that never names the field is not our business.
    "hooks/scripts/unrelated_loads.py": (
        "import json\nparsed = json.loads(open('x').read())\n"
    ),
    # The helper module's own __all__ must not look like a reader.
    "hooks/scripts/lib/hook_utils/__init__.py": (
        '__all__ = ["unwrap_tool_response", "split_tool_name"]\n'
    ),
    # Outside the scanned subtree.
    "tests/outside_the_scan.py": (
        "import json\n"
        'raw = data.get("tool_response")\n'
        "parsed = json.loads(raw)\n"
    ),
}


def test_scanner_counts_both_rules_and_ignores_the_lookalikes(tmp_path):
    for rel, source in _FIXTURE_MODULES.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")

    assert scan_unwrap_violations(tmp_path) == {
        "hooks/scripts/aliased_loads.py": (1, 2),
        "hooks/scripts/bare.py": (1, 0),
        "hooks/scripts/direct_loads.py": (1, 1),
        "hooks/scripts/dumps_only.py": (1, 0),
        "hooks/scripts/half_fixed.py": (0, 1),
        "hooks/scripts/helper_loads.py": (1, 1),
    }


def test_render_matcher_is_anchored_on_the_ivy_tools_server(
    monkeypatch: pytest.MonkeyPatch,
):
    """The render hook must not fire on Serena's same-named tools.

    PostToolUse matches the FULL MCP tool name, and the Serena server also
    exposes ``ivy_diagnostics``. A bare ``ivy_verify|ivy_diagnostics|...``
    alternation matches a Serena result as readily as an ivy-tools one, and
    Serena's result is not ivy-lsp markdown.
    """
    monkeypatch.syspath_prepend(str(PLUGIN_ROOT / "hooks" / "scripts"))
    from lib.hook_utils.parsed_tools import PARSED_TOOLS

    config = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
    # Anchored on the hook command, not on the matcher's own text, so
    # rewriting the matcher cannot make this test select nothing and pass.
    entries = [
        entry
        for entry in config["hooks"]["PostToolUse"]
        if any(
            "render/tool-result.py" in hook.get("command", "")
            for hook in entry.get("hooks", [])
        )
    ]

    assert len(entries) == 1, f"expected one render/tool-result.py entry, got {entries}"
    matcher = entries[0]["matcher"]
    assert "mcp__plugin_panther-ivy-plugin_ivy-tools__" in matcher, (
        f"matcher {matcher!r} is not anchored on the ivy-tools server; a "
        "Serena ivy_diagnostics result would match it."
    )
    for tool in sorted(PARSED_TOOLS):
        name = f"mcp__plugin_panther-ivy-plugin_ivy-tools__{tool}"
        assert re.search(matcher, name), f"matcher {matcher!r} no longer matches {tool}"
    assert not re.search(
        matcher, "mcp__plugin_panther-ivy-plugin_serena__ivy_diagnostics"
    ), f"matcher {matcher!r} still matches Serena's ivy_diagnostics"
