"""The ivy-tools whose results the hooks parse, kept in one place.

One PostToolUse matcher in ``hooks.json`` names six ivy-tools, and two hooks
registered on it read each result through
:func:`lib.hook_utils.rendered_result.parse_rendered_result`:
``render/tool-result.py`` writes a verdict line or a key/value digest, and
``record/workflow-error.py`` journals a failure. Both take their tools from
here, so neither can watch a tool the other does not. The matcher itself is a
string in ``hooks.json`` that names the same six, and
``tests/test_parity_guard.py`` holds it equal to this list.

The six split the way the renderer treats them:

* :data:`VERDICT_TOOLS` -- ``ivy_verify``, ``ivy_compile`` and ``ivy_iut_test``
  return an outcome with a status, so a result is a verdict.
* :data:`KV_SUMMARY_TOOLS` -- ``ivy_coverage``, ``ivy_diagnostics`` and
  ``ivy_quality`` return no verdict the parser models, only key/value pairs.

Stdlib only, like every module the hooks import.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

# What a failure of each verdict tool is called: the verdict line's fallback
# when the result carries no better description, and the start of the journal
# pattern when the outcome's status is FAIL. A FAIL means the check ran and
# refuted something, so the words name what was refuted, never the tool call.
FAILURE_PHRASES: Mapping[str, str] = MappingProxyType(
    {
        "ivy_verify": "verification failed",
        "ivy_compile": "compilation failed",
        "ivy_iut_test": "the run failed against the implementation",
    }
)

VERDICT_TOOLS: frozenset[str] = frozenset(FAILURE_PHRASES)

KV_SUMMARY_TOOLS: frozenset[str] = frozenset(
    {"ivy_coverage", "ivy_diagnostics", "ivy_quality"}
)

PARSED_TOOLS: frozenset[str] = VERDICT_TOOLS | KV_SUMMARY_TOOLS
