"""The ivy-tools whose results the hooks parse, kept in one place.

One PostToolUse matcher in ``hooks.json`` names eight ivy-tools, and two hooks
registered on it read each result through
:func:`lib.hook_utils.rendered_result.parse_rendered_result`:
``render/tool-result.py`` writes a verdict line or a key/value digest, and
``record/workflow-error.py`` journals a failure. Both take their tools from
here, so neither can watch a tool the other does not. The matcher itself is a
string in ``hooks.json`` that names the same eight, and
``tests/test_parity_guard.py`` holds it equal to this list.

The eight split the way the renderer treats them:

* :data:`VERDICT_TOOLS` -- ``ivy_verify``, ``ivy_compile`` and ``ivy_iut_test``
  return an outcome with a status, so a result is a verdict.
* :data:`KV_SUMMARY_TOOLS` -- ``ivy_coverage``, ``ivy_diagnostics``,
  ``ivy_quality``, ``ivy_assumptions`` and ``ivy_manifest`` return no verdict
  the parser models, only key/value pairs.

Four of the key/value tools can still read FAIL, and :data:`FINDING_PHRASES`
says what each FAIL is called in the journal. Naming a tool there does not
make it a verdict tool: the renderer still digests its key/value pairs.
:data:`UNTESTED_IUT_PHRASE` names the one verdict-tool result journalled as a
finding in words of its own. A refused argument of any tool, ERROR
``invalid_argument``, is marked as a finding too and has no phrase here.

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
    {
        "ivy_coverage",
        "ivy_diagnostics",
        "ivy_quality",
        "ivy_assumptions",
        "ivy_manifest",
    }
)

# What a FAIL of each key/value tool that can read one is called: the start of
# the journal pattern, followed by the outcome's detail. Such a FAIL is a
# finding the tool reports about the spec -- a gate check that did not pass,
# an error diagnostic, an intra-layer collision, an axiom that makes the
# generated tester unsolvable, a model the audit could not compile, a
# requirements manifest that is not valid -- so the tool worked; it is
# journalled as a finding, which knowledge capture skips. Kept apart from
# `FAILURE_PHRASES` because a tool listed there is a verdict tool. One phrase
# per tool; `ivy_coverage` never reads FAIL, so it has none.
FINDING_PHRASES: Mapping[str, str] = MappingProxyType(
    {
        "ivy_quality": "the quality gate failed",
        "ivy_diagnostics": "diagnostics found errors",
        "ivy_assumptions": "the assumptions audit failed",
        "ivy_manifest": "the manifest validation failed",
    }
)

# What an `ivy_iut_test` run that ended without testing the implementation is
# called: the start of the journal pattern when its outcome is INCOMPLETE
# `aborted`, followed by the cause. The tool worked and the implementation was
# not judged, so it is journalled as a finding, not as a failure of either.
UNTESTED_IUT_PHRASE = "the run did not test the implementation"

PARSED_TOOLS: frozenset[str] = VERDICT_TOOLS | KV_SUMMARY_TOOLS
