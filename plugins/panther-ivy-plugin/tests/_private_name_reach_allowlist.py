"""The private harness names the plugin's tests reach, by the work that removes them.

Read by ``tests/test_private_name_reach.py``. Each key is the subject of an open
change that will take its tests through the public interface; each value is the
(file, private name) pairs those tests reach today, the file relative to the
plugin root. The list only shrinks: whoever removes a reach deletes its entry in
the same commit, and the check fails on an entry no test reaches any more, as it
does on a reach that no entry holds.
"""

from __future__ import annotations

HELD: dict[str, frozenset[tuple[str, str]]] = {
    "the hooks' journal-writer door is deepened": frozenset(
        {
            ("hooks/scripts/cleanup/stale-workflow.py", "_is_new_session"),
            ("hooks/scripts/cleanup/stale-workflow.py", "_regenerate_project_md"),
            ("hooks/scripts/lib/workflow_state/context.py", "_EVENT_PAYLOAD_SCHEMA"),
            ("hooks/scripts/lib/workflow_state/context.py", "_EVENT_VALUE_ENUMS"),
            ("hooks/scripts/lib/workflow_state/context.py", "_FIELD_SHAPES"),
            ("hooks/scripts/lib/workflow_state/context.py", "_FREE_TEXT_LIMITS"),
            ("hooks/scripts/lib/workflow_state/context.py", "_KNOWN_WORKFLOWS"),
            ("hooks/scripts/lib/workflow_state/context.py", "_OPEN_PAYLOAD_TYPES"),
            ("hooks/scripts/lib/workflow_state/context.py", "_TRUNCATION_MARKER"),
            ("hooks/scripts/lib/workflow_state/context.py", "_VALID_EVENT_TYPES"),
            ("hooks/scripts/lib/workflow_state/context.py", "_WARNED_UNKNOWN_FIELDS"),
            ("hooks/scripts/mcp/retry.py", "_ALLOWLIST"),
            ("hooks/scripts/mcp/retry.py", "_DEFAULT_RETRY_ADVICE"),
            ("hooks/scripts/mcp/retry.py", "_RETRY_ADVICE"),
            ("hooks/scripts/posttooluse/gates/gate_handlers.py", "_is_layer_file"),
            ("hooks/scripts/posttooluse/gates/gate_handlers.py", "_is_test_spec"),
            ("hooks/scripts/posttooluse/gates/gate_handlers.py", "_now_iso"),
            (
                "hooks/scripts/posttooluse/gates/gate_handlers.py",
                "_resolve_layer_from_scaffold_state",
            ),
            ("hooks/scripts/record/agent-dispatch.py", "_journal_gate_dispatched"),
            ("hooks/scripts/record/g1-blueprint-done.py", "_PHASE"),
            ("hooks/scripts/record/g1-blueprint-done.py", "_WORKFLOW"),
            ("hooks/scripts/record/workflow-error.py", "_GATED_OUTCOMES"),
            ("hooks/scripts/record/workflow-error.py", "_NO_VERDICT_GUIDANCE"),
            ("hooks/scripts/record/workflow-error.py", "_OUTCOME_HINTS"),
            ("hooks/scripts/record/workflow-error.py", "_WATCHED_TOOLS"),
            ("hooks/scripts/record/workflow-error.py", "_build_g4_directive"),
        }
    ),
    "a gate's life, from owed to verdict, is deepened": frozenset(
        {
            ("hooks/scripts/lib/gate_tally.py", "_GATE_RE"),
            ("hooks/scripts/lib/workflow_state/owed_gates.py", "_parse"),
        }
    ),
    "a hook's claim to its session is deepened at the side-state seam": frozenset(
        {
            ("hooks/scripts/lib/hook_utils/io.py", "_EVENTS_WITH_HOOK_SPECIFIC_OUTPUT"),
            ("hooks/scripts/lib/hook_utils/io.py", "_RUNTIME_DELIVERY"),
            ("hooks/scripts/lib/hook_utils/io.py", "_crash_notice"),
            ("hooks/scripts/lib/hook_utils/io.py", "_last_stdin"),
            ("hooks/scripts/lib/hook_utils/io.py", "_outcome_detail"),
            ("hooks/scripts/lib/hook_utils/io.py", "_reset_emit_state"),
            ("hooks/scripts/lib/hook_utils/io.py", "_utc_now"),
            ("hooks/scripts/lib/hook_utils/io.py", "_warnings_pushed"),
            ("hooks/scripts/lib/hook_utils/session.py", "_clock"),
            ("hooks/scripts/lib/hook_utils/session.py", "_ps_blind"),
            ("hooks/scripts/lib/hook_utils/unfinished.py", "_TAIL_BYTES"),
            ("hooks/scripts/lib/hook_utils/unfinished.py", "_tail"),
            ("hooks/scripts/lib/side_state/_store.py", "_store"),
            ("hooks/scripts/observability/observe.py", "_capture_contract_fields"),
            ("hooks/scripts/observability/observe.py", "_session_end_tool_summary"),
        }
    ),
    "the workspace root gets one owner": frozenset(
        {
            ("hooks/scripts/lib/hook_utils/workspace.py", "_declared_start"),
            ("hooks/scripts/workspace/detect.py", "_bare_session_id"),
            ("hooks/scripts/workspace/detect.py", "_cleanup_clause"),
            ("hooks/scripts/workspace/detect.py", "_decimal_size"),
            ("hooks/scripts/workspace/detect.py", "_detect_via_hook_utils"),
            ("hooks/scripts/workspace/detect.py", "_folder_cap"),
            ("hooks/scripts/workspace/detect.py", "_groups_clause"),
            ("hooks/scripts/workspace/detect.py", "_mcp_status"),
            ("hooks/scripts/workspace/detect.py", "_models_clause"),
            ("hooks/scripts/workspace/detect.py", "_output_style_line"),
            ("hooks/scripts/workspace/detect.py", "_plugin_line"),
            ("hooks/scripts/workspace/detect.py", "_seed_statusline"),
            ("hooks/scripts/workspace/detect.py", "_session_update"),
            ("hooks/scripts/workspace/detect.py", "_statusline_update_sections"),
            ("hooks/scripts/workspace/detect.py", "_sweep_session_folders"),
            ("hooks/scripts/workspace/detect.py", "_sweep_session_residue"),
            ("hooks/scripts/workspace/detect.py", "_write_session_id_file"),
        }
    ),
    "a statusline section's placement is deepened": frozenset(
        {
            ("hooks/scripts/lib/statusline_cache/__init__.py", "_cache_root"),
            (
                "hooks/scripts/lib/statusline_cache/__init__.py",
                "_normalize_active_group",
            ),
            ("hooks/scripts/lib/statusline_cache/__init__.py", "_workspace_digest"),
            ("hooks/scripts/lib/statusline_cache/session.py", "_atomic_write"),
            (
                "hooks/scripts/lib/statusline_cache/session.py",
                "_resolve_root_or_outcome",
            ),
            ("hooks/scripts/lib/statusline_cache/shared.py", "_atomic_write"),
            ("hooks/scripts/lib/statusline_cache/shared.py", "_tracks_write_outcome"),
        }
    ),
    "the mcp session section's rule is deepened": frozenset(
        {
            ("hooks/scripts/lib/server_evidence.py", "_BORROWED_ID_LINE"),
            ("hooks/scripts/lib/server_evidence.py", "_STARTING_LINE"),
            ("hooks/scripts/lib/server_evidence.py", "_session"),
            ("hooks/scripts/mcp/health.py", "_build_health_summary"),
            ("hooks/scripts/mcp/health.py", "_categorise_recent_errors"),
            ("hooks/scripts/mcp/health.py", "_check_pid_alive"),
            ("hooks/scripts/mcp/health.py", "_check_sidecar_alive"),
            ("hooks/scripts/mcp/health.py", "_filter_to_current_process"),
            ("hooks/scripts/mcp/indexing-wait.py", "_MAX_WAIT_S"),
            ("hooks/scripts/mcp/indexing-wait.py", "_SOURCES_WITHOUT_A_WAIT"),
            ("hooks/scripts/mcp/indexing-wait.py", "_START"),
            ("hooks/scripts/mcp/indexing-wait.py", "_await_this_sessions_server"),
            ("hooks/scripts/mcp/indexing-wait.py", "_indexed_line"),
            ("hooks/scripts/mcp/indexing-wait.py", "_model_warm"),
            ("hooks/scripts/mcp/indexing-wait.py", "_should_wait"),
            ("hooks/scripts/mcp/indexing-wait.py", "_statusline_update_sections"),
            ("hooks/scripts/mcp/indexing-wait.py", "_wait_budget"),
            ("hooks/scripts/mcp/indexing-wait.py", "_wait_for_lsp_indexed"),
            ("hooks/scripts/mcp/indexing-wait.py", "_wait_for_mcp_ready"),
            ("hooks/scripts/mcp/indexing-wait.py", "_workspace_info"),
        }
    ),
    "the session-start card is parted from the residue sweeps": frozenset(
        {
            ("hooks/scripts/cleanup/ivy-lsp.py", "_HEALTH_STATE_FILE"),
            ("hooks/scripts/cleanup/ivy-lsp.py", "_PORT_DIR"),
            ("hooks/scripts/cleanup/ivy-lsp.py", "_claude_code_owned"),
            ("hooks/scripts/cleanup/ivy-lsp.py", "_owned_by_session"),
            ("hooks/scripts/cleanup/ivy-lsp.py", "_pid_files_in_order"),
            ("hooks/scripts/cleanup/ivy-lsp.py", "_ps_can_see_processes"),
            ("hooks/scripts/cleanup/stale-pids.py", "_LIVENESS_BUDGET_S"),
            ("hooks/scripts/cleanup/stale-pids.py", "_PS_BUDGET_S"),
            ("hooks/scripts/cleanup/stale-pids.py", "_clear_dead_pidfiles"),
            ("hooks/scripts/cleanup/stale-pids.py", "_is_new_session"),
            ("hooks/scripts/cleanup/stale-pids.py", "_kill_orphans"),
            ("hooks/scripts/cleanup/stale-pids.py", "_names_workspace_root"),
            ("hooks/scripts/cleanup/stale-pids.py", "_other_root_pid_files"),
            ("hooks/scripts/cleanup/stale-pids.py", "_ps_snapshot"),
        }
    ),
    "the wire probe's three jobs are deepened": frozenset(
        {
            ("scripts/probe/wire-probe.py", "_apply_scratch"),
            ("scripts/probe/wire-probe.py", "_arm_scratch"),
            ("scripts/probe/wire-probe.py", "_build_command"),
            ("scripts/probe/wire-probe.py", "_copy_trees"),
            ("scripts/probe/wire-probe.py", "_fill_session"),
            ("scripts/probe/wire-probe.py", "_kill_server"),
            ("scripts/probe/wire-probe.py", "_reap_live_pid"),
            ("scripts/probe/wire-probe.py", "_repository_root"),
            ("scripts/probe/wire-probe.py", "_resolve_spec"),
            ("scripts/probe/wire-probe.py", "_session_env"),
            ("scripts/probe/wire-probe.py", "_spawn_live_pid"),
            ("scripts/probe/wire-probe.py", "_write_settings"),
        }
    ),
    "the hook scripts' tests cross only their public interface": frozenset(
        {
            ("hooks/scripts/lib/ticket_claim.py", "_now"),
            ("hooks/scripts/mcp/indexing-ready.py", "_DENY_THRESHOLD"),
            ("hooks/scripts/mcp/indexing-ready.py", "_USABLE_INDEX_VERDICTS"),
            ("hooks/scripts/mcp/indexing-ready.py", "_increment_deny"),
            ("hooks/scripts/mcp/indexing-ready.py", "_index_is_usable"),
            ("hooks/scripts/mcp/indexing-ready.py", "_signal_lsp_indexed"),
            ("hooks/scripts/mcp/indexing-ready.py", "_signal_mcp_ready"),
            ("hooks/scripts/mcp/indexing-ready.py", "_signal_model_warm"),
            ("hooks/scripts/mcp/indexing-ready.py", "_signal_offline_index"),
            ("hooks/scripts/mcp/unknown-params.py", "_card"),
            ("hooks/scripts/posttooluse/gates/run-gate.py", "_dispatch_one"),
            ("hooks/scripts/posttooluse/lint/python-format.py", "_REGISTRATION_S"),
            ("hooks/scripts/posttooluse/lint/python-format.py", "_RUFF_TIMEOUT_S"),
            ("hooks/scripts/posttooluse/lint/python-format.py", "_ruff_executable"),
            ("hooks/scripts/pretooluse/block-direct-ivy.py", "_IVY_CLI_TOOLS"),
            ("hooks/scripts/pretooluse/block-direct-ivy.py", "_NAMED_RE"),
            ("hooks/scripts/pretooluse/block-direct-ivy.py", "_SUGGESTION_TABLE"),
            ("hooks/scripts/pretooluse/block-direct-ivy.py", "_SUGGESTION_TEXT"),
            ("hooks/scripts/render/summary/helpers.py", "_find_protocol_testing_root"),
            ("hooks/scripts/render/summary/helpers.py", "_homes"),
            ("hooks/scripts/render/summary/helpers.py", "_resolve_session_start_mtime"),
        }
    ),
    "the evals' tests cross only their public interface": frozenset(
        {
            ("evals/gepa_routing/run_gepa.py", "_background"),
            ("evals/optimize/claude_cli.py", "_BACKOFF_SECONDS"),
            ("evals/optimize/claude_cli.py", "_check_quota"),
            ("evals/optimize/claude_cli.py", "_command"),
            ("evals/optimize/cli.py", "_audit_plugin_dir"),
            ("evals/optimize/cli.py", "_judge_spec"),
            ("evals/optimize/cli.py", "_load_seed_and_split"),
            ("evals/optimize/cli.py", "_score_seed"),
            ("evals/optimize/cli.py", "_suite_failures"),
            ("evals/optimize/extractors/frontmatter.py", "_quote"),
            ("evals/optimize/runner.py", "_candidate_guard"),
            ("evals/optimize/runner.py", "_proposals_attempted"),
        }
    ),
    "the remaining harness modules' tests cross only their public interface": frozenset(
        {
            ("evals/gepa_routing/claude_lm.py", "_check_quota"),
            ("evals/gepa_routing/claude_lm.py", "_command"),
            ("hooks/scripts/lib/hook_utils/rendered_result.py", "_STATUS_OUTCOMES"),
            ("hooks/scripts/lib/workflow_state/scaffold.py", "_SCAFFOLD_STATE_WARNED"),
            ("hooks/scripts/posttooluse/lint/ivy.py", "_check"),
            ("hooks/scripts/pretooluse/drift-advisory.py", "_SEVERITY"),
            ("hooks/scripts/render/tool-result.py", "_SUBJECTS"),
            ("scripts/render-hooks-index.py", "_load_hooks"),
        }
    ),
}
