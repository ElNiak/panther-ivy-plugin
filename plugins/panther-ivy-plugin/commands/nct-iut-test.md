---
description: Run an Ivy test against an IUT via PANTHER's experiment pipeline
argument-hint: "<protocol> <test_name> <iut_name> [version] [timeout]"
arguments:
  - name: protocol
    description: Protocol name (e.g., "bgp", "quic")
    required: true
  - name: test_name
    description: Ivy test file name without .ivy extension (e.g., "bgp_speaker_test_join")
    required: true
  - name: iut_name
    description: Registered IUT plugin name (e.g., "frr_bgp")
    required: true
  - name: version
    description: Protocol version (default uses protocol's default)
    required: false
  - name: timeout
    description: Total timeout in seconds (default 120)
    required: false
---
<purpose>
Shortcut command. Directly calls `ivy_iut_test` against a compiled Ivy
test binary and a real Implementation Under Test via PANTHER's experiment
pipeline. For guided testing with failure diagnosis, use the `refine`
workflow.
</purpose>

<journal-note>
Per `.claude/rules/journaling-contract.md` §1, this command writes the
journal via the underlying `experiment-ops` skill on the IUT execution path
(the `posttooluse/gates/run-gate.py --id g5` PostToolUse hook also appends
`gate_dispatched` for G5 trace analysis, per contract §3). The terminal-state HARD-GATE
in contract §5 binds the dispatched agent.
</journal-note>

<metadata mode="FAST"
          orchestrator="false"
          workspace-aware="true"/>

## Instructions

<instructions>
  <step n="1">Accept the arguments. If required arguments are missing, ask the user: protocol ("Which protocol? e.g., bgp, quic"), test_name ("Which test? e.g., bgp_speaker_test_join"), iut_name ("Which IUT implementation? e.g., frr_bgp").</step>
  <step n="2">Call `mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_iut_test` with `protocol`, `test_name`, `iut_name`; include `version` and `timeout` only if supplied.</step>
  <step n="3">Read the reply. Its header states `**Outcome**`, `**Verdict**`, `**Test**`, `**IUT**`, `**Protocol**`, `**Duration**`, `**Output dir**`, `**Experiment summary**` (the path of the run's `experiment_summary.json`) and `**Preserved**`; on an `incomplete` verdict the header's `**Detail**` is why the run did not test the implementation; on an `error` verdict it is the stderr's last non-empty line, or the folder where no grade and no tester output was found, with PANTHER's exit code; on a `timeout` verdict it is the stderr's last non-empty line. Its body holds the `Experiment summary`, `Test output`, `Test errors` and `IUT logs` sections, each of the last three a tail titled `(last N of M characters)` when the run's text was longer, and an `Error` section only when the error differs from the header's `**Detail**`.</step>
  <step n="4">Present results using the outcome templates below.</step>
</instructions>

<outcome verdict="PASS">
<severity class="tool-outcome" value="PASS"/>
```
## IUT Test Result: PASS

**Test:** {test_name}
**IUT:** {iut_name}
**Protocol:** {protocol}
**Duration:** {duration_seconds}s

Test executed successfully against the IUT.

**Output directory:** {output_dir}
```
</outcome>

<outcome verdict="FAIL">
<severity class="tool-outcome" value="FAIL"/>
```
## IUT Test Result: FAIL

**Test:** {test_name}
**IUT:** {iut_name}
**Protocol:** {protocol}
**Duration:** {duration_seconds}s

### Test Logs
{iut_logs}

### Experiment Summary
{The reply body's Experiment summary section: each test's status, error_message if any}

**Output directory:** {output_dir}

### Suggested Actions
- Inspect the full output: `Read {output_dir}/experiment_summary.json`
- Check IUT logs: `Read {output_dir}/{test_subdir}/test.log`
- Use the `refine` workflow for guided failure diagnosis
```
</outcome>

<outcome verdict="INCOMPLETE">
<severity class="tool-outcome" value="WARN"/>
```
## IUT Test Result: INCOMPLETE

**Test:** {test_name}
**IUT:** {iut_name}
**Protocol:** {protocol}
**Duration:** {duration_seconds}s

The run did not test the implementation, so it neither passed nor failed.

**Cause:** {the reply header's Detail}

**Output directory:** {output_dir}

### Suggested Actions
- Repair the cause first when it is the tester's: a failed compile, a crash, its own generator's limit
- Run again with a larger `timeout` only when the cause says the tester was still running
- Read the grade: `Read {output_dir}/{test_subdir}/analysis/analysis_results.json`; when the cause says PANTHER left no grade, read the tester's output instead: `Read {output_dir}/{test_subdir}/logs/{tester service}/stdout.log`
```
</outcome>

<outcome verdict="FAIL" subtype="error-or-timeout">
<severity class="tool-outcome" value="FAIL"/>
```
## IUT Test Result: {verdict upper}

**Test:** {test_name}
**IUT:** {iut_name}

### Error
{error}

### Suggested Actions
- Check Docker is running: `docker ps`
- Verify IUT plugin exists: check `panther/plugins/services/iut/{protocol}/{iut_name}/`
- Try compiling first: `ivy_compile` on `{test_file}` (there is no `nct-compile` command)
```
</outcome>

**IMPORTANT**: Do NOT run `panther run` directly via Bash. Always use `mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_iut_test`. The MCP tool wraps `panther run` with an outcome, error-coded failures and a reply whose header the PostToolUse hooks read (the render hook's verdict line, the G5 gate's artifacts); direct `panther run` returns raw stdout no hook can read.

On an `InputValidationError` from `ivy_iut_test` (deferred-tool schema not loaded), follow the canonical recovery pattern in `.claude/rules/mcp-tool-reliability.md`: one retry via `ToolSearch({query: "select:ivy_iut_test"})`, then AskUserQuestion with triage / skip / abandon options. On `No such tool available … has disconnected`, do not retry: ask the user to run `/mcp` and reconnect `ivy-tools`.
