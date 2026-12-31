# Full Health-Check Runbook — 9-step Ivy LSP + MCP Diagnostic

Invoked by the `/nct-health` slash command. The triage-ops skill's Phase 1–3 quick
cycle is the preflight-grade counterpart; this runbook is the deep validation
pass. Runs 9 steps across 3 phases, each step paired with inline content
validation (not just liveness). A second, fresh triage agent then reviews the
whole run from its raw outputs, and its verdicts override the run's.

## Contents

- [Principles](#principles)
- [Raw outputs](#raw-outputs)
- [Preliminary — Workspace Status](#preliminary--workspace-status)
- [Phase 1 — Trigger (Steps 1-2)](#phase-1--trigger-forces-server-start)
- [Phase 2 — Infrastructure (Steps 3-5)](#phase-2--validate-infrastructure-now-fresh)
- [Phase 3 — Deep functional (Steps 6-9)](#phase-3--deep-functional-checks)
- [Independent review](#independent-review)
- [Result Presentation](#result-presentation)
- [What follows](#what-follows)
- [Suggested Actions on failure](#suggested-actions-on-failure)

## Principles

1. **Trigger-first**: MCP and LSP tools run before infrastructure checks (PIDs/logs are stale until triggered).
2. **Content validation**: Each step cross-validates tool output against ground truth using native tools (Read/Grep/Glob). A tool returning data without errors is necessary but NOT sufficient — the data must be semantically correct.
3. **One review of the whole run**: A fresh triage agent audits the raw outputs of all nine steps for consistency, false positives, and missed failures.

## Raw outputs

You dispatch no reviewer: the loop does, once your run is over, and the reviewer sees only what you
kept. Make the **evidence file** first, through Bash, with
`mktemp "${TMPDIR:-/tmp}/ivy-health-check.XXXXXX"`, and write its printed path out in every later call,
since shell state does not persist. After each step, append to it through Bash:

1. The step's number and what it ran on: the file, the line, the symbol, the path.
2. The step's raw output, whole: an ivy-tools reply with its reply header, an LSP result, a command's output.

Write no PASS, FAIL or WARN of yours in it, and no analysis: the reviewer must reach its own
conclusions. Put the file's path first in `evidence_paths`, show your own verdicts in the result table,
and end with the hint `triage: review the health check in <evidence file>`.

## Preliminary — Workspace Status

Before running checks, call `ivy_workspace(action="get")` to confirm the active workspace.

If no workspace is active, set none: that is the user's act or the loop's. Continue in
workspace-agnostic mode, and say in the reply which group the current directory points to, if any
(e.g., `quic` when it holds `protocol-testing/quic/`), so the user can set it.

Report the current workspace state as a preliminary line in the results table.

Run the 9 checks across 3 phases. For each check, record PASS, WARN, or FAIL with a short detail message. If a check fails, continue with the remaining checks (do not abort early) **unless Phase 1 fails entirely** — in that case skip Phases 2-3 and report "Server unreachable."

---

## Phase 1 — Trigger (forces server start)

In an interactive session Step 1 does not start an ended MCP server again; only the user's `/mcp` does.

### Step 1: MCP server alive

Call `mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_status` with `mode="capabilities"`.

- If the reply lists the capabilities (its `CLI Tools` and `MCP Tools (N)` sections): **provisional PASS** — report the number of capabilities. **Save the full reply for use in Step 5.**
- If the tool errors or times out: **FAIL** — report the error.

**Inline validation** (required before confirming PASS):
1. Verify the reply's `CLI Tools` section (the result's `cli_tools`, one `- [+]` or `- [-]` line per tool) lists at least `ivy_check` and `ivyc`.
2. Verify the `MCP Tools (N)` heading's N (the result's `mcp_tool_count`) is ≥ 10 (the expected minimum tool set).
3. Cross-check the `CLI Tools` section against the server's own install record. `cli_tools` reports whether the MCP server's **own interpreter** can import each Ivy entry module (`ivy_check` → `ivy.ivy_check`, `ivyc` → `ivy.ivy_to_cpp`, `ivy_show` → `ivy.ivy_show`). PATH is not consulted, and `which` or `python3` in this shell test a different interpreter, so they can neither confirm nor contradict the report. Call `ivy_status(mode="health")` and **save its install record for the review**: the reply's `### Ivy install` section (its `**origin**`, `**canonical_root**`, `**match**` and `**process**` lines), or its `**Ivy install**: unavailable (not recorded)` line. Then:
   - If the `CLI Tools` section marks `ivy_check` `[+]`, the install record's `origin` must be non-null. A null `origin`, or an install record that reads `unavailable (not recorded)`, downgrades to **WARN** — "cli_tools says ivy.ivy_check is importable, but the server recorded no Ivy install origin."
   - If the install record's `match` is `false`, downgrade to **WARN**, quoting the mismatch — "Ivy install mismatch in the <process> process: ivy.ivy_check loads from <origin>, which is not under the canonical root <canonical_root>." The fix is the launcher or venv the server runs in, not the model. (`match: null` means the origin or the root is unknown: report it, do not downgrade.)

- If validation passes: promote to **PASS**.
- If validation finds inconsistency: **WARN** with details.

### Step 2: LSP responding

Use `LSP(operation="documentSymbol", filePath="<path_to_ivy_file>", line=1, character=1)` to request a document symbol list from any `.ivy` file in the workspace. If no `.ivy` file is known, use `Glob` to find one first (e.g., `**/*.ivy` under the protocol-testing directory).

- If the LSP returns a symbol list (even empty): **provisional PASS** — report the number of symbols.
- If the LSP times out or returns an error: **FAIL** — report the error message.

**Inline validation** (required before confirming PASS):
1. Use `Read` to open the same `.ivy` file and count lines that look like declarations (`type `, `relation `, `function `, `action `, `object `, `module `, `instance `).
2. The LSP symbol count should be in the same ballpark as the declaration count (±50% is acceptable — LSP may report sub-symbols). If the LSP returns 0 symbols but the file clearly has declarations, downgrade to **WARN** — "LSP returned 0 symbols but file has N declarations. Index may be incomplete."
3. Verify at least one symbol has a valid line number > 0.

- If validation passes: promote to **PASS**.
- If discrepancy found: **WARN** with details.

**Early exit**: If BOTH Step 1 AND Step 2 fail, skip Phases 2-3 entirely. Report: "Server unreachable — run `/mcp` and reconnect `ivy-tools`; if that fails, check installation and PATH. Run `ivy_lsp --help` to verify the binary is available." There is nothing to review then: the hint is `null`, and the line is `[ivy-triage] Phase 0 INCOMPLETE (server unreachable).` No phase can be recorded and no flag cleared without the server: say so.

---

## Phase 2 — Validate infrastructure (now fresh)

### Step 3: LSP process alive

**Primary: PID tracking files.** Run via Bash:
```
sessions="${IVY_OBSERVABILITY_DIR:-${IVY_WORKSPACE_ROOT:-<workspace root>}/.observability}/sessions"
if ps -p $$ > /dev/null 2>&1; then can_see=1; else can_see=0; fi
for f in "$sessions"/*/*.pid; do
  [ -f "$f" ] || continue
  pid=$(cat "$f")
  if [ "$can_see" = 0 ]; then
    echo "UNKNOWN $(basename "$f") pid=$pid"
  elif ps -p "$pid" > /dev/null 2>&1; then
    echo "ALIVE $(basename "$f") pid=$pid"
  else
    echo "DEAD $(basename "$f") pid=$pid"
  fi
done
```

The listing covers this workspace root's Session folders only. A server another root's session
launched is not on it; run the check from that root to list those.

A link that the repository holds, or of which git gave no answer, is not followed when it leads out of the
workspace. So when the listing is empty and `.observability` or `.observability/sessions` is a link, set
`sessions` to `${TMPDIR:-/tmp}/ivy-observability-$(id -u)/sessions`. Do that outside the Bash sandbox: inside it
`TMPDIR` is not the one of the servers and hooks. If another user holds that name, the folders are in
`${CLAUDE_CONFIG_DIR:-$HOME/.claude}/panther-ivy-plugin/observability/sessions`. A server's log there names the
folder it is in.

Names are `<mode>-<wshash>-<session id>-<pid>.pid`, each in its own session's folder.
`UNKNOWN` means `ps` cannot see processes here (the Bash sandbox): it is not death.

- **provisional PASS**: At least one tracked PID file reports ALIVE.
- **WARN**: Dead PID files exist alongside live ones (the next SessionStart's `cleanup/stale-pids.py` sweep collects them), OR only untracked processes found (no PID files), OR every file reads UNKNOWN (liveness undetermined; re-run outside the sandbox).
- **FAIL**: No live processes found. (Unlikely since Phase 1 succeeded.)

**Inline validation**:
1. For each ALIVE PID, use Bash to verify the process is actually an `ivy_lsp` process:
   ```
   ps -p <pid> -o command= 2>/dev/null | head -1
   ```
   The command should contain `ivy_lsp` or `ivy-lsp`. If the PID is alive but running something else, downgrade to **WARN** — "PID <pid> is alive but not an ivy_lsp process."
2. Count total ALIVE vs DEAD. If dead > alive, say the next SessionStart's sweep collects them; recommend a fresh session, never an `rm` of these files.

### Step 4: LSP log health

The log is this session's newest `ivy-lsp-<timestamp>-<pid>.log` in its log directory, the one
Check 3 of the skill body resolved and printed as `log directory: <path>`. Use that path as it was
printed: nothing here resolves a session id again. When Check 3 could not name the directory, run
nothing below and classify the step by the first bullet. Shell state does not persist between Bash
calls, so one call takes every measure. Run via Bash, with the printed path in place of
`<log directory>`:
```
lsp_log=$(ls -t "<log directory>"/ivy-lsp-*.log 2>/dev/null | head -1)
echo "log=${lsp_log:-none}"
if [ -n "$lsp_log" ]; then
  echo "age_seconds=$(( $(date +%s) - $(stat -c %Y "$lsp_log" 2>/dev/null || stat -f %m "$lsp_log") ))"
  echo "critical=$(tail -50 "$lsp_log" | grep -v -E '\[SIGTERM\]|shutdown|write to closed|BrokenPipeError|ConnectionResetError|interpreter shutdown' | grep -c -E '^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}[.,][0-9]+ [^ ]+ CRITICAL: ')"
  echo "resolver_errors=$(tail -200 "$lsp_log" | grep -c "include_resolver ERROR")"
fi
```

The critical count reads recent lines only (`tail -50`, not the entire file), and the resolver count
`tail -200`. The critical count counts log records, not words: a record is a timestamped header
line, `<date> <time>,<ms> <logger> <LEVEL>: <message>` in the engine's format, and the
untimestamped lines under it, such as a traceback, and the count matches a header whose level field
is `CRITICAL`. A traceback line, and a DEBUG, INFO or WARNING record that quotes `CRITICAL` or
`Traceback`, count nothing.

**Shutdown noise filter**: Lines matching any of the following patterns are benign session teardown artifacts and MUST NOT cause a FAIL: `[SIGTERM]`, `shutdown`, `write to closed`, `BrokenPipeError`, `ConnectionResetError`, `interpreter shutdown`.

Classification:
- If Check 3 could not name this session's log directory: **WARN** — "LSP log not read: this session's log directory could not be named." Read no other session's log.
- If the directory holds no LSP log (`log=none`): **WARN** — "No Language Server log in <log directory>. This does not show that none is running: a server started before a `/clear` keeps logging under the earlier session's folder." Steps 2 and 3 say whether the server is alive.
- If the non-shutdown CRITICAL record count (from `tail -50`) > 0: **FAIL** — quote each such record: its header line and the untimestamped lines under it.
- If include_resolver ERROR count (from `tail -200`) > 10: **WARN** — "Include resolver has N errors in recent entries."
- If log age > 300 seconds but Phase 1 shows LSP is alive: **WARN** — "Log is stale (Ns old) but LSP responded. The newest log in this session's directory may be a previous server's, or carry a borrowed id (`(source: session file)` in its head)."
- Otherwise: **provisional PASS** — "No critical errors in recent log entries."

**Inline validation**:
1. Use `Grep` to search the log for the session's indexing milestone:
   ```
   Grep(pattern="Indexed.*files.*symbols", path="<the log= path above>", output_mode="content", head_limit=3)
   ```
   Verify the log contains a recent "Indexed N files, M symbols" line. If absent, downgrade to **WARN** — "No indexing milestone found in log. Server may not have completed initialization."
2. Verify the log's PID matches one of the ALIVE PIDs from Step 3 (use `Grep` for the PID in the log filename or content). If mismatch: **WARN** — "Log belongs to a different process than the live PID."

### Step 5: Layer staging active

**Primary: Use MCP capabilities data from Step 1.** Read the `Staging Health` section of the `ivy_status(mode="capabilities")` reply already obtained in Step 1: one `**<field>**: <value>` line per field of the result's `staging_health`, which the checks below name. If Step 1 failed, skip to the fallback.

Report: `layers_active`, `layer_count`, `total_staged`, `files_mapped_to_layers`.

Classification:
- If `staging_health.layers_active` is `true`: **provisional PASS** — report layer_count and total_staged.
- If `staging_health.layers_active` is `false` but `total_staged > 0`: **WARN** — "Flat staging (no layers) with N staged files."
- If `staging_health.source` is `"workspace_config_fallback"`: **WARN** — "Staging not built yet. Layer config found in .ivyworkspace (N layers defined). Staging builds after first file analysis."
- If `staging_health.symlink_failures > 0`: **WARN** — "N symlink failures detected in staging."
- If Step 1 failed (no capabilities data): **WARN** — "Layer staging status unknown."

**Inline validation** (required for PASS):
1. Use `Read` to open the active protocol's `.ivyworkspace` file (e.g., `protocol-testing/quic/.ivyworkspace`).
2. Parse the `workspace_layers` array and count layers.
3. Compare the layer count from `.ivyworkspace` against `staging_health.layer_count`. They should match. If mismatch: **WARN** — "staging_health reports N layers but .ivyworkspace defines M."
4. Verify layer IDs in staging_health match the `id` fields in `.ivyworkspace`.

---

## Phase 3 — Deep functional checks

### Step 6: Workspace access

Use `Glob` to find any `.ivy` file in the workspace. Then call `mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_diagnostics` with:
- `relative_path`: the path to the found `.ivy` file
- `mode`: `"structural"`

- If the tool returns a result (even with diagnostics): **provisional PASS** — report the file and diagnostic count. A FAIL outcome that carries diagnostics (reason `diagnostic_error`) means the tool works: it found an error in the file, which is a finding about the spec, not a tool failure.
- If no `.ivy` files exist in the workspace: **FAIL** — "No .ivy files found in workspace."
- If the tool errors, which is an ERROR or INCOMPLETE outcome: **FAIL** — report the error. Only those two outcomes are a tool failure.

**Inline validation**:
1. Use `Read` to open the same `.ivy` file. Verify it starts with `#lang ivy1.7` (or another valid `#lang` header).
2. If diagnostics reported 0 issues, do a quick sanity check: use `Grep` to search for `include ` lines in the file. If the file has includes, verify the diagnostic result didn't silently skip include resolution (which would hide errors). A file with 5+ includes and 0 diagnostics is likely correct; note it as validated.
3. If diagnostics reported issues, verify at least one reported diagnostic references a real line in the file (use `Read` to check the line number exists).

### Step 7: Coverage pipeline

Call `mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_coverage` with `mode=stats` to test that the model analysis pipeline works.

- If the tool returns stats or coverage data: **provisional PASS** — report a summary (e.g., number of requirements, coverage percentage).
- If the tool errors: **FAIL** — report the error.

**Inline validation**:
1. Use `Glob` to find the requirements manifest file (e.g., `protocol-testing/quic/rfc9000_requirements.yaml`).
2. Use `Read` to open the manifest and count the total requirements listed.
3. Compare the manifest requirement count against the `ivy_coverage` total. They should match (or be very close). If mismatch > 10%: **WARN** — "Coverage reports N requirements but manifest has M."
4. Verify the coverage breakdown by level (MUST/SHOULD/MAY) sums to the total.

### Step 8: Cross-file resolution

Use the IDE LSP `goToDefinition` on a known symbol in an `.ivy` file. If no symbol is known, pick one from the symbol list obtained in Step 2.

- If the LSP returns a definition location (file + line): **provisional PASS** — report the target location.
- If the LSP returns no results or errors: **FAIL** — report the issue.

**Inline validation**:
1. Use `Read` to open the target file at the reported line number.
2. Verify the line actually contains a declaration of the symbol (e.g., if goToDefinition resolved `pkt_num` to `quic_types.ivy:57`, read line 57 and confirm it contains `pkt_num`).
3. If the line doesn't match the symbol: **FAIL** — "goToDefinition returned line N but the symbol is not there. LSP index may be stale."

### Step 9: Cross-layer include resolution

Use LSP `goToDefinition` on a symbol that requires cross-directory include resolution. Find a file in a subdirectory that includes a file from a different subdirectory (e.g., `quic_attacks_stack/*.ivy` including `quic_types` from `quic_stack/`).

- If the LSP returns a definition in a different directory: **provisional PASS**
- If the LSP returns no results: **FAIL** — "Cross-directory resolution is broken. Check layer staging."

**Inline validation**:
1. Confirm the source file and target file are in **different directories** (extract directory paths and compare).
2. Use `Read` to verify the source file has an `include` line that references the target module (e.g., `include quic_types`).
3. Use `Read` to verify the target file at the resolved line contains the expected symbol declaration.
4. If directories are the same: downgrade to **WARN** — "Resolution worked but source and target are in the same directory. This doesn't test cross-layer resolution. Try a different symbol."

---

## Independent review

Reached only by a dispatch that asks you to review the health check in an evidence file. After Step 0 of
`SKILL.md`, do this section instead of its phases and of the nine steps above. You have not seen the run, and the
file holds no verdict of its agent's. Use your own tools to verify the data independently; do not
trust it because it is there.

Verify, step by step:

- **Step 1:** Cross-check the `CLI Tools` section of the capabilities reply against the `### Ivy install` record. `cli_tools` reports what the MCP server's own interpreter can import, so do not test it with `which` or this shell's `python3` — that is a different interpreter. Instead: (a) if the `CLI Tools` section marks `ivy_check` `[+]`, confirm the install record's `origin` is non-null, and run via Bash `ls -l '<origin>'` to confirm that file exists; (b) recompute `match` from the two paths without importing anything — run via Bash `o=$(realpath '<origin>') && r=$(realpath '<canonical_root>') && case "$o" in "$r"/*) echo True ;; *) echo False ;; esac` — and compare it with the install record's `match`. If `realpath` reports a missing file, count that as a `match` of false. A `match` of false, reported or recomputed, caps Step 1 at WARN: quote `origin`, `canonical_root` and `process`. Verify the `MCP Tools (N)` heading has N >= 10.
- **Step 2:** Read the `.ivy` file. Count lines starting with `type `, `relation `, `function `, `action `, `object `, `module `, `instance `, `individual `. Compare your count against the LSP symbol count.
- **Step 3:** Run via Bash: `ps -p $$ > /dev/null 2>&1 || echo "ps cannot see processes here: every verdict below is UNKNOWN"; for f in "${IVY_OBSERVABILITY_DIR:-${IVY_WORKSPACE_ROOT:-<workspace root>}/.observability}/sessions"/*/*.pid; do [ -f "$f" ] || continue; pid=$(cat "$f"); ps -p "$pid" -o pid=,command= 2>/dev/null && echo "ALIVE $f" || echo "DEAD-OR-UNKNOWN $f"; done` — verify PID liveness yourself (this workspace root's Session folders only; when `.observability` or `.observability/sessions` is a link and nothing is listed, those that Step 3 above names).
- **Step 4:** Use Grep to search the log (the `log=` path in the step's output, the reviewed session's own) for `Indexed.*files.*symbols` — verify the indexing milestone exists.
- **Step 5:** Read the `.ivyworkspace` file. Count layers and compare against the reply's `Staging Health` section.
- **Step 6:** Read the `.ivy` file. Verify it starts with `#lang ivy1.7`. Count `include ` lines — if the file has 5+ includes and diagnostics reported 0 issues, note that as validated.
- **Step 7:** Read the requirements manifest. Count total requirement entries. Compare against the total on the reply's `<covered>/<total> requirements covered` line. Check that its per-level table (Level, Covered, Total, %) sums to that total.
- **Step 8:** Read the target file at the resolved line number. Verify the line contains the expected symbol declaration.
- **Step 9:** Extract the directory paths of both source and target files. Verify they are in different directories (cross-layer, not same-directory).

Then read the nine together:

1. **False positives**: Does any step's data look wrong despite appearing healthy (a tool count of 0, a symbol list suspiciously empty), or suggest a failure that would be easy to miss?
2. **Consistency**: Do the steps tell one story? (MCP alive but LSP dead = split-brain.)
3. **Staleness**: Are any results from a previous session? (Check timestamps, PIDs, log freshness.)
4. **Coverage completeness**: Does the coverage percentage make sense? (0% can be valid if no RFC-tag annotations exist yet.)
5. **Resolution quality**: Did Steps 8-9 genuinely demonstrate cross-file and cross-layer capability?

Give each step your own verdict (PASS/WARN/FAIL) with the evidence of your verification. **Your verdicts
replace the run's**: present them in the table below, and close the reply as § What follows says.

## Result Presentation

Present the final results in this format. Add a **Validated** column to show inline validation status:

```
## Ivy LSP + MCP Health Check

| # | Check                    | Status | Validated | Details                          |
|---|--------------------------|--------|-----------|----------------------------------|
| 1 | MCP server alive         | PASS   | Yes       | 19 tools, Ivy importable, match  |
| 2 | LSP responding           | PASS   | Yes       | 37 symbols (file has ~30 decls)  |
| 3 | LSP process alive        | PASS   | Yes       | PID 12345 (ivy_lsp confirmed)    |
| 4 | LSP log health           | PASS   | Yes       | No errors, indexing milestone OK  |
| 5 | Layer staging active     | PASS   | Yes       | 2 layers (matches .ivyworkspace) |
| 6 | Workspace access         | PASS   | Yes       | quic_types.ivy — 0 diagnostics   |
| 7 | Coverage pipeline        | PASS   | Yes       | 97 reqs (matches manifest)       |
| 8 | Cross-file resolution    | PASS   | Yes       | pkt_num → quic_types.ivy:57 ✓    |
| 9 | Cross-layer resolution   | PASS   | Yes       | cid → quic_stack/ from attacks/  |
|   | **Independent review**   | DONE   | —         | By a second ivy-triage-agent     |

**Overall: 9/9 PASS**
```

The run shows its table with the review row `PENDING`; the reviewer shows the final one.

## What follows

The run ends with its review hint (§ Raw outputs). The reviewer closes its reply with what the table
means, and puts the user's choice in `next_dispatch_hint` when there is one:

- **A check FAILed:** add the suggested action of each failed check, below, and set the hint to
  `ask the user: which failed check to look into first?`, with the failed checks in `claim`, the
  one that explains most of the others first.
- **Only WARNings:** name each and what it means. The hint is `null`.
- **All checks PASS:** say so. The hint is `null`.

**Both runs close alike.** Record that Phase 1 is finished,
`ivy_workflow_state(action="set", workflow="triage", phase="1", protocol="<protocol>")`, then clear the flag
as `SKILL.md` § On Completion says. When Step 0 found another workflow's flag, make neither call: that flag
is not yours. If a call fails, say which, and end on the line all the same. The phases above are this runbook's own, so record no `"2"` and no `"3"`: each makes a gate
owed. The run ends on `[ivy-triage] Phase 1 PASS (health check run, review pending).`, the reviewer on
`[ivy-triage] Phase 1 PASS (health check reviewed).` PASS says that the work finished; the table says what
it found.

## Suggested Actions on failure

If any checks fail, add a `### Suggested Actions` section at the end:

- If Step 1 fails: "The MCP server is not reachable. Run `/mcp` and reconnect `ivy-tools`. If that fails, check the plugin configuration and `ivy_lsp --help`."
- If Step 2 fails: "Claude Code starts a crashed LSP again at the next LSP request, up to three times. One that stays down comes back with `/reload-plugins` or a fresh session; one that runs and does not answer, with a fresh session. `/mcp` restarts MCP servers only."
- If Step 3 fails: "Dead PID files found. The next SessionStart's `cleanup/stale-pids.py` sweep removes them; `rm` no PID file by hand: other sessions' live servers have theirs too."
- If Step 4 fails: "Inspect this session's LSP log (the `log=` path from Step 4) for crash details. Claude Code starts a crashed LSP again at the next LSP request, up to three times. One that stays down comes back with `/reload-plugins` or a fresh session. `/mcp` restarts MCP servers only."
- If Step 5 warns: "Layer staging is not active. Ensure `.ivyworkspace` has `workspace_layers` defined."
- If Step 6 fails: "Ensure `.ivy` files exist in the workspace and the MCP server has read access."
- If Step 7 fails: "Model analysis failed. This may indicate a missing or corrupt protocol model."
- If Step 8 fails: "Cross-file resolution is not working. The LSP index may need rebuilding."
- If Step 9 fails: "Cross-directory resolution is broken. Check layer staging and `.ivyworkspace` configuration."

See `Skill(skill="panther-ivy-plugin:ivy-toolkit")` for MCP architecture and LSP invocation patterns.
