#!/usr/bin/env python3
"""PreToolUse hook: warn when a file edit is outside the active workspace scope.

Warns, permanently. What this hook is: an orientation hint on a
cross-workspace ``.ivy`` edit, and the only live delivery the four iron laws
have during real Ivy work -- ``iron-laws.md``'s own ``paths:`` globs resolve
plugin-root-relative, so they can never match a model under
``panther_ivy/protocol-testing/``. It never denies.

Ruled permanent by hook-review map ticket 18 ("Should workspace/scope.py
block or warn?") on three measurements: it has never denied (the deny line
was removed at ``bdf60cb``, and before that its guard read
``IVY_WORKSPACE_ROOT``, which no hook subprocess receives); the
``workspace_edit_blocked`` event the docs said it wrote has never been
written in any journal or archive; and the plugin's other advisory hooks
warn rather than deny. The ``Write|Edit`` matcher is the broadest in the
plugin, and a wrongly denied edit costs more than a wrongly allowed one that
a later gate catches. Rejected there: promoting this to a block, and
blocking only the cross-group case.

Registered on PreToolUse for ``Write`` and ``Edit`` only, the tools that
change a file whose scope this hook checks. NotebookEdit is left out because
it edits only a notebook's cells.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (
    emit_hook_output,
    emit_noop,
    launcher_workspace_root,
    read_stdin,
    run_hook_main,
    session_selection,
)
from lib.workspace_root import load_ivyworkspace


_IRON_LAW_CARD = """[ivy-laws] Iron laws bind on this .ivy edit:

- NO_FIX_WITHOUT_VERIFY (refine) -- no fix-resolution claim without a fresh ivy_verify /
  ivy_compile result from this turn. Hypothesis generation, root-cause analysis, reading code,
  and comment-only or RFC-tag edits are exempt.
- NO_LAYER_WITHOUT_SCAFFOLD (build) -- before writing a NET-NEW layer file,
  ivy_diagnostics(mode="structural") on the predecessor layer must return no ERROR-severity
  findings. Patches to existing layers, and files outside {prot}_stack/, are exempt.
- NO_QUALITY_WITHOUT_COVERAGE (review) -- cite ivy_coverage / ivy_quality output from this turn
  before asserting any coverage or quality verdict. Style and readability comments are exempt.
- STALENESS_RULE (all) -- a tool result for F is stale if F, or any file in its include closure
  (ivy_analysis(mode="includes")), changed after the result's timestamp. Stale results are not
  evidence: re-run before claiming PASS, transitioning phase, or proposing a patch.

Gate verdicts: SOUND = may proceed (necessary, not sufficient -- STALENESS_RULE and
NO_FIX_WITHOUT_VERIFY still bind). UNSOUND(#NN) = blocks the gate; fix each [GAP: #NN] finding,
or ask the user whether to defer it. Only the user defers: on the answer, the record action's
`defer` act, and the marker becomes one `# DEFERRED t-<ticket id>` line. ABSTAIN = insufficient evidence, NOT a soft pass -- diagnose using the
abstain_reason and do not treat the upstream tool result as authoritative.

Full text, branch conditions and worked examples: .claude/rules/iron-laws.md,
.claude/rules/gap-markers.md. This card is delivered by a hook because those rules' `paths:` globs
resolve plugin-root-relative and therefore never match protocol-testing/**/*.ivy."""


def _noop_with_laws(_event, reason):
    """Emit a status line that carries the iron-law card, scope check aside.

    Every exit path below the ``.ivy`` filter concerns a real model edit, so the
    laws ride along even when the workspace check itself has nothing to say.

    The marker is ``[ivy-laws]``, not ``[ivy-noop]``, precisely because this path
    is no longer a no-op: it delivers ~1.6 KB of ``additionalContext``.
    ``output-style.md`` documents ``[ivy-noop]`` as "hook ran but took no action"
    and offers it as a line users filter out, so emitting it here would hide the
    only delivery the iron laws have in a real Ivy workflow.

    The card's law list must stay in step with ``.claude/rules/iron-laws.md``;
    ``tests/test_iron_law_card_parity.py`` enforces that in both directions.
    """
    emit_hook_output(
        "PreToolUse",
        system_message=f"[ivy-laws] iron laws delivered; scope check: {reason}",
        additional_context=_IRON_LAW_CARD,
    )


def _out_with_laws(_event, system_message: str, additional_context: str | None = None):
    """Emit hook output with the iron-law card appended to any existing context.

    ``system_message`` is required because ``emit_hook_output`` declares it
    non-optional; all four call sites already pass one.
    """
    emit_hook_output(
        "PreToolUse",
        system_message=system_message,
        additional_context=(
            f"{additional_context}\n\n{_IRON_LAW_CARD}"
            if additional_context
            else _IRON_LAW_CARD
        ),
    )


def main():
    # Read hook input from stdin
    hook_input = read_stdin()
    if not hook_input:
        emit_noop("PreToolUse", "no hook input")
        return

    tool_input = hook_input.get("tool_input", {})
    file_path = tool_input.get("file_path", "")

    if not file_path:
        emit_noop("PreToolUse", "no file_path in tool input")
        return

    if not file_path.endswith(".ivy"):
        emit_noop("PreToolUse", "non-.ivy file")
        return

    if os.sep + os.path.join("ivy", "include") in file_path:
        emit_noop("PreToolUse", "ivy/include path (ignored)")
        return

    resolved_root = launcher_workspace_root()
    if resolved_root is None:
        _noop_with_laws("PreToolUse", "no workspace resolved")
        return
    workspace_root = str(resolved_root)

    # Parse .ivyworkspace once for all helpers
    ivyworkspace_config = load_ivyworkspace(workspace_root)

    # This session's own selection, else the starting workspace: never a
    # peer session's.
    selection = session_selection(hook_input)
    active_group = selection.group
    active_layers = selection.layers
    set_by = selection.set_by

    if not active_layers:
        _progressive_narrowing(file_path, workspace_root, ivyworkspace_config, hook_input)
        return

    file_layer = _get_file_layer(file_path, workspace_root, ivyworkspace_config)

    if file_layer is None:
        _out_with_laws(
            "PreToolUse",
            system_message=(
                f"[ivy-workspace-scope] {os.path.basename(file_path)} has no "
                "registered workspace layer"
            ),
            additional_context=(
                "This file has no registered workspace layer. If creating a new protocol:\n"
                " 1. Create protocol-testing/<name>/.ivyworkspace marker\n"
                " 2. Or run scripts/generate_protocol_markers.py after adding to root .ivyworkspace"
            ),
        )
        return

    if file_layer in active_layers:
        _noop_with_laws(
            "PreToolUse",
            f"layer '{file_layer}' is in active workspace",
        )
        return

    file_group = _find_group_for_layer(file_layer, ivyworkspace_config)
    basename = os.path.basename(file_path)

    _out_with_laws(
        "PreToolUse",
        system_message=(
            f"[ivy-workspace-scope] WARNING: {basename} is outside the "
            "active workspace"
        ),
        additional_context=(
            f"Outside the active workspace: '{basename}' is in layer '{file_layer}' "
            f"(workspace group: {file_group or 'unknown'}).\n"
            f"Active workspace: '{active_group}' (set by: {set_by}).\n"
            f"This warning does not block the edit. To end it, invoke the "
            f"ivy_workspace MCP tool: "
            f"ivy_workspace(action='set', group='{file_group or file_layer}') "
            f"or ivy_workspace(action='clear')."
        ),
    )


def _get_file_layer(file_path, workspace_root, config):
    """Determine which workspace layer a file belongs to."""
    if not config:
        return None

    abs_path = os.path.realpath(file_path)
    try:
        rel_path = os.path.relpath(abs_path, workspace_root)
    except ValueError:
        return None

    for layer in config.get("workspace_layers", []):
        for include_path in layer.get("include_paths", []):
            if rel_path.startswith(include_path):
                return layer["id"]

    return None


def _find_group_for_layer(layer_id, config):
    """Find which workspace_group contains a layer."""
    if not config:
        return None

    for group_name, group_layers in config.get("workspace_groups", {}).items():
        if layer_id in group_layers:
            return group_name
    return None


def _progressive_narrowing(file_path, workspace_root, ivyworkspace_config, hook_input):
    """Track the inferred protocol across edits; suggest /set-workspace on a cross-protocol edit.

    Args:
        hook_input: The PreToolUse payload, whose session keys the record.
    """
    from lib.side_state import INFERRED_PROTOCOL, side_state

    store = side_state(hook_input)

    current_layer = _get_file_layer(file_path, workspace_root, ivyworkspace_config)
    if not current_layer:
        _noop_with_laws("PreToolUse", "file has no resolvable workspace layer")
        return

    previous_layer = (store.read(INFERRED_PROTOCOL) or {}).get("inferred_layer")

    if previous_layer and previous_layer != current_layer:
        # Cross-protocol edit — warn
        _out_with_laws(
            "PreToolUse",
            system_message=(
                f"[ivy-workspace-scope] cross-protocol edit detected "
                f"({previous_layer} → {current_layer})"
            ),
            additional_context=(
                f"You are editing files across different protocol layers "
                f"('{previous_layer}' and '{current_layer}'). "
                f"Editing several protocols at once can cause include "
                f"collisions.\n"
                f"Suggestion: /set-workspace <protocol> to be warned of edits outside it."
            ),
        )
    elif not previous_layer:
        # First edit — suggest
        group = _find_group_for_layer(current_layer, ivyworkspace_config)
        if group:
            _out_with_laws(
                "PreToolUse",
                system_message=(
                    f"[ivy-workspace-scope] no active workspace; "
                    f"first edit in layer '{current_layer}' (group {group})"
                ),
                additional_context=(
                    f"No active workspace set. This file is in the '{current_layer}' layer.\n"
                    f"Consider /set-workspace {group} to be warned of edits outside it."
                ),
            )
        else:
            _noop_with_laws(
                "PreToolUse",
                f"first edit in layer '{current_layer}' has no group mapping",
            )
    else:
        _noop_with_laws(
            "PreToolUse",
            f"continuing edits in inferred layer '{current_layer}'",
        )

    # Update inferred state
    store.update(INFERRED_PROTOCOL, lambda d: {**(d or {}), "inferred_layer": current_layer})


if __name__ == "__main__":
    run_hook_main("PreToolUse", main)
