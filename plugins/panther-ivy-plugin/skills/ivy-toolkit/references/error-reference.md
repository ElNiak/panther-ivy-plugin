# Cross-Cutting Error Reference

Errors that span multiple tools or need non-obvious recovery strategies.
Tool-specific errors are in tool-catalog.md per-tool entries.

Each **Pattern** below shows the result dict a tool returns. The reply you read is that dict rendered as
markdown (tool-catalog.md, "The reply header"): the outcome's status, reason and detail are the header's
`**Outcome**`, `**Reason**` and `**Detail**` lines, a `message` is its `**Message**` line, and the
diagnostics, the error summary and any counterexample are the body's `### Diagnostics (N)`,
`### Error Summary` and `### Counterexample` sections.

---

## 1. Model Not Ready

**Pattern:** there is no single shape. No shared readiness check runs before a tool. Each tool that reads the semantic model or the requirement graph asks for it in its own handler and answers in its own way while it is not ready. The exact text is in each tool's entry in tool-catalog.md.

**Tools:**
- `ivy_coverage` (every mode): INCOMPLETE `still_computing` with `message` `"Semantic model is currently building"`, `"Semantic model build is queued, waiting for <x>"` (`<x>` names the stored-index load, another build or the build lock) or `"Semantic model unavailable"` (not built yet); ERROR `model_not_ready` with `message` `"Semantic model unavailable"` when the build failed.
- `ivy_coverage` (every mode, a Language Server only): the analysis window, a second INCOMPLETE `still_computing` answer that is not a refusal. A Language Server's model fills one analysed file at a time, so while some of the scope's workspace files are not analysed the reply has no `success` key, keeps its counts (read over the analysed files only), carries `analysed: {files, of}` with `files < of`, and holds one advice entry in `warnings`. `diff` compares nothing then, and its reply's `summary` reads `"Coverage not compared: N of M files in this scope are analysed"`; `stats` stores no baseline. The refusal above has `success: false`, a `message` and no counts. The stdio MCP process builds its model whole and never answers this way.
- `ivy_diagnostics` (`mode="full"`, or `layers` including `"semantic"`; a Language Server only): a workspace file the server has not analysed yet adds a `layer_errors` entry `{ "layer": "semantic", "error": "<relative_path> is not analysed yet, so its RFC tags were not checked; retry once the server has analysed it (when the file is opened, in its background analysis, or at its next start)" }`, and the orphaned-tag check is not run for it. That text is for a file an analysis pass will still reach. For a file no pass will reach, the `error` names why instead, and its last clause is the advice: the server's analysis pass is turned off (`IVY_LSP_BULK_ANALYSIS=0`; open the file), the file lies outside the active workspace, which no analysis pass covers (open it, or start a session whose active workspace covers it), or the file failed its analysis (`parse_error` or `unreadable`; the next start fails the same way unless the file changes). The exact texts are in `ivy_diagnostics`' entry in tool-catalog.md.
- `ivy_diagnostics` (`mode="full"`, or `layers` including `"semantic"`): the semantic layer waits up to 5 s for the model, then adds a `layer_errors` entry `{ "layer": "semantic", "error": "Model <state> (building in background; retry in 30s for full results)" }`; the other layers' diagnostics are still returned. Structural mode never needs the model.
- `ivy_diagnostics` (`mode="full"`, or `layers` including `"coverage"`): with no requirement graph, the coverage layer adds a `layer_errors` entry `{ "layer": "coverage", "error": "Requirement graph <state>; coverage hints were not computed." }`, with `" Retry shortly."` appended while the graph is not built, queued or building, so `partial` reads true; the other layers' diagnostics are still returned.
- `ivy_analysis(mode="scope")`: with no requirement graph, INCOMPLETE `still_computing` while the graph builds, its build is queued or it is not built yet, its message beginning `"The requirement graph is still building."`, `"The requirement graph's build is queued, waiting for <x>."` or `"The requirement graph is not built yet; its build was requested."`; ERROR `model_not_ready` when its build failed or no graph is held, its message beginning `"The requirement graph's build failed: <error>."` or `"The requirement graph is unavailable."`. A graph held with no test-scope layer is ERROR `model_not_ready`, its message beginning `"The requirement graph is unavailable (still building"`.
- `ivy_search`: with no requirement graph, the same answers as `ivy_analysis(mode="scope")`, typed and worded the same way, with its own sentence `"No search was performed: the model corpus could not be read -- this is not an empty result."`.
- `ivy_visualize`: `dependencies`, `state_machine` and `layers` return empty lists with `reason: "requirement_graph_not_available"`; `requirements` returns an empty `actions` list with `modelReady: false`; `summary` returns empty rows and all-zero totals with no marker at all.
- `ivy_quality(mode="suggestions")`: an empty `suggestions` list with `context: null` and no marker at all.

**Cause:** The semantic model is built in the background after server startup, or when a tool that reads it asks for it; nothing is built after `ivy_index` runs. The requirement graph is built from the indexed files. Until each is ready, the tools that read it answer from their own handler rather than block.

**Recovery:**
1. An INCOMPLETE `still_computing` answer means wait and retry: the model builds in the background, and its build has no fixed duration. A protocol without a usable stored index is rebuilt from its source files, which takes seconds for a small protocol and can take more than ten minutes for the largest. For `ivy_coverage`'s analysis window, follow its `warnings` entry: while the server is indexing or analysing, retry once the analysis ends; when its entry says the server analyses a file when it is opened, or at its next start, no pass is running and a retry alone changes nothing, so open the files or start a fresh session. When the server's analysis pass is turned off (`IVY_LSP_BULK_ANALYSIS=0`), the entry says so alone, whatever the server is doing: open the files. Otherwise the entry also names the files no analysis pass will reach, and why: for files outside the active workspace, which no analysis pass covers, open them, or start a session whose active workspace covers them; for files that failed their analysis, the next start fails the same way unless the file changes, so fix them, then open them. A fresh session with the same active workspace reaches neither the outside files nor, unless they change, the failed ones. The exact texts are in `ivy_coverage`'s entry in tool-catalog.md. `ivy_index` does not help there: on a Language Server's route it rebuilds the stored index and reloads none of the server's model.
2. Use `ivy_diagnostics(mode="structural")` for immediate syntax and include diagnostics; it does not need the semantic model.
3. An empty answer with no marker (`ivy_visualize`'s summary, `ivy_quality`'s suggestions) does not prove an empty model; retry once the requirement graph is built.
4. A failed build's `note` says when the build is retried.
5. If the model never becomes ready, call `ivy_status(mode="health")` to read the indexer and build state, and check for errors.
6. If `ivy_status(mode="health")` shows a stuck indexer, restart the MCP server.

---

## 2. Workspace Not Set

**Pattern:**
```json
{ "success": false, "message": "Unknown workspace group '<target>'. Available groups: <list>." }
```
or (when target is omitted for action='set'):
```json
{ "success": false, "message": "action='set' requires a 'target' parameter." }
```

**Tools:** ivy_workspace (action='set'), and indirectly any tool that narrows scope using `ivy_workspace` state (ivy_coverage, ivy_diagnostics, ivy_analysis(mode="scope"))

**Cause:** The requested workspace group name does not exist in the loaded workspace configuration, or no target was provided for `action='set'`.

**Recovery:**
1. Call `ivy_workspace(action="list")` to see available groups (e.g. `"quic"`, `"bgp"`).
2. Use the exact group name from that list in a subsequent `ivy_workspace(action="set", group="<group>")` call.
3. To set scope to a specific test file, pass an `.ivy` file path as `target` instead of a group name.
4. If no groups are listed at all, the workspace configuration has not been loaded — restart the MCP server with a valid workspace config file.

---

## 3. RFC Service Not Initialized

**Pattern:**
```json
{ "success": false, "message": "RFC service not initialized." }
```

**Tools:** ivy_rfc

**Cause:** The RFC service (`ctx.rfc_service`) was not started, which happens when the MCP server is launched without the RFC service dependency or when its initialization failed at startup.

**Recovery:**
1. Restart the MCP server; the RFC service initializes automatically at startup.
2. Check MCP server logs for RFC service initialization errors (look for `RFCService` or `rfc_service` in startup output).
3. Verify network access to `datatracker.ietf.org` is not blocked if the service requires a connectivity check at startup.

---

## 4. Network Failure (RFC Fetch)

**Pattern:**
```json
{ "success": false, "message": "Failed to fetch RFC <number>: <exception detail>" }
```
or for search:
```json
{ "success": false, "message": "Search failed: <exception detail>" }
```

**Tools:** ivy_rfc

**Cause:** The HTTP request to `datatracker.ietf.org` (or the IETF RFC index) failed. Common causes: network unavailable, DNS failure, IETF service temporarily down, or firewall blocking outbound HTTP.

**Recovery:**
1. Check network connectivity: `curl -I https://datatracker.ietf.org` from the same host.
2. Retry after a short delay — IETF services occasionally have brief outages.
3. If the RFC was fetched previously, the local disk cache may still have it. The fetch order is: memory cache → disk cache → network. A network failure only affects documents not yet cached locally.
4. If the environment has no outbound internet access, pre-populate the disk cache by fetching the required RFC documents from a connected machine and copying the cache directory.

---

## 5. Compilation Failure

**Pattern:**
```json
{
  "success": false,
  "diagnostics": [{ "severity": "error", "file": "...", "line": N, "message": "..." }],
  "error_summary": "...",
  "raw_output": "..."
}
```
or (Ivy not importable by the server's interpreter):
```json
{ "success": false, "message": "ivy.ivy_to_cpp is not importable by this server's interpreter ({sys.executable}). ivy_compile runs Ivy in that interpreter, so Ivy must be installed into it.", "outcome": { "status": "ERROR", "reason": "environment_missing", ... } }
```

**Tools:** ivy_compile

**Cause:** The Ivy source file contains syntax or semantic errors that prevent compilation (FAIL `diagnostic_error`); the host's C++ build cannot find a header the generated code includes (ERROR `environment_missing`, with diagnostics); the compile ran out of time or died without an error (INCOMPLETE `timeout` or `aborted`); library staging, copying a test's workspace layer into Ivy's include folder for the run, refused a file of the same name with different bytes or failed copying, so the compiler never ran (ERROR `staging_failed`, with no diagnostics); or `ivy.ivy_to_cpp` (the module behind `ivyc`) is not importable by the MCP server's own interpreter (ERROR `environment_missing`, with no diagnostics). `ivy_compile` always compiles in that interpreter.

**Recovery:**
1. If `ivy.ivy_to_cpp` is not importable (ERROR `environment_missing`, a `message` and no `diagnostics`): Ivy is not installed into the interpreter the MCP server runs in. PATH is not consulted, so an `ivyc` that works in your shell proves nothing about the server. Install Ivy into that interpreter, or start the server from the venv that has it. `ivy_verify` and `ivy_model_info` make the same check for `ivy.ivy_check` and `ivy.ivy_show`, and the `cli_tools` booleans of `ivy_status(mode="capabilities")` report all three.
2. If compilation failed with diagnostics (FAIL `diagnostic_error`): read the reply's `### Diagnostics (N)` section. Each diagnostic names its `file`, `line`, `message` and `source`. Fix errors starting from the first (errors cascade). Use `ivy_diagnostics(mode="structural")` for a faster structural pre-check before recompiling.
3. If every error diagnostic is a `cpp_compiler` error saying an included file was not found (ERROR `environment_missing`, with diagnostics): Ivy's front-end check and C++ generation passed, and this host cannot build the test binary, for example a test on the standard library's `udp_impl` on a host without `linux/if_packet.h`. Nothing in the model is wrong.
4. If the compile timed out (INCOMPLETE `timeout`, `timed_out: true`) or died with no error diagnostic (INCOMPLETE `aborted`, the detail quoting its exit message): nothing was decided about the model. Re-run; a timeout repeats until the budget grows.
5. If the compile folder could not be prepared (ERROR `staging_failed`: the header's `**Detail**` reads `the compile folder could not be prepared, so nothing was compiled: <cause>`, and the body's `### Error Summary` reads `staging failed: <cause>`): nothing was compiled and nothing in the model is wrong. The cause is that the server's layer folders are not built yet, that its layer folder does not link the file, or that linking failed. Recompile once the server has finished starting; if the same cause repeats, rebuild the index.

---

## 6. Verification Failure / Counterexample

**Pattern:**
```json
{
  "success": false,
  "diagnostics": [...],
  "counterexample_trace": "...",
  "cached": false
}
```
The `counterexample_trace` field contains a formatted event trace when `ivy_check` found a property violation. In `compact=true` mode (default), the raw `counterexample` object and `raw_output` are stripped; only `counterexample_trace` is kept.

**Tools:** ivy_verify

**Cause:** `ivy_check` found a reachable counterexample — a sequence of events that violates a `require`, `ensure`, or `invariant` property in the Ivy model. This is a specification bug, not an infrastructure failure.

**Recovery:**
1. Read `counterexample_trace` for the event sequence leading to the violation.
2. Identify the failing assertion: the last event in the trace that triggers a `require`/`ensure`/`invariant` check.
3. Use `ivy_diagnostics` to cross-check the same file for structural issues that might indicate a mis-scoped assumption.
4. To see the full counterexample object, call `ivy_verify` again with `compact=false`.
5. To see the raw `ivy_check` output, read the file `full_output` names: it holds the whole output whenever the result leaves `raw_output` out or cuts it.
6. If the violation is in a `require` on an exported action, the requirement is treated as an assumption about the environment — check whether the environment can actually violate it (see ivy_test_compilation rules in project memory).

---

## 7. Tool Timeout

**Pattern:**
```json
{ "success": false, "message": "Tool timed out after <N>s", "timeout": true, "tool": "<tool_name>" }
```
or (concurrency slot timeout):
```json
{ "success": false, "message": "Tool queued too long (><N>s). Other tools may be stuck.", "timeout": true, "tool": "<tool_name>" }
```

**Tools:** Any tool (enforced by the `safe_tool` decorator)

**Cause:** The tool exceeded its budget (`TOOL_TIMEOUTS` in the engine's `mcp/tool_budgets.py`, stretched by the tool budget scale) or waited too long for a concurrency semaphore slot. Blocking tools (ivy_verify: 900s, ivy_compile: 360s, ivy_index: 300s, ivy_iut_test: 360s) are most common. The concurrency slot timeout is 50% of the tool's full timeout.

**Recovery:**
1. For ivy_verify: pass a higher `timeout` parameter (e.g. `timeout=300.0`). The safe_tool decorator uses `max(base_timeout, user_timeout + 30)` to extend the outer wrapper.
2. For concurrency slot timeouts ("queued too long"): other tools may be blocking slots. Check `ivy_status(mode="health")` for in-flight tool counts. Avoid dispatching 4+ blocking tools in parallel.
3. Override timeouts via environment variables: `IVY_LSP_TOOL_TIMEOUT_<TOOL_NAME_UPPER>=<seconds>` (e.g. `IVY_LSP_TOOL_TIMEOUT_IVY_VERIFY=900`).
4. To stretch every tool's budget together, the user sets the plugin option `tool_timeout_scale` (`/plugin`; from 1 to 10, e.g. 2 doubles them), or the `tool_timeout_scale` key in the workspace's `.ivy-lsp.yaml`, which decides only while the option is at its default, 1. Either applies at each server's next start. `IVY_LSP_TOOL_TIMEOUT_SCALE` set in a Bash command never reaches a running server.
5. For ivy_verify on complex models: use `isolate=<name>` to verify one isolate at a time rather than the whole model.

---

## 8. MCP Server Unreachable

**Pattern:** No reply at all, so no reply header — Claude Code reports a tool call error or connection failure at the MCP transport layer, not inside tool output.

Internally logged as: `[SIDECAR-ERROR] <tool_name> call failed` (warning level in server logs).

**Tools:** Any tool (transport-level, not inside tool result)

**Cause:** The MCP server process crashed, was never started, or the SSE/streamable-HTTP connection was dropped. Common causes: stale PID files, port conflicts, OOM kill, or the server exiting during a long compilation.

**Recovery:**
1. Run `ivy_status(mode="health")` if any tool responds — if this also fails, the server is down.
2. Check for stale PID/port files: `/tmp/ivy-mcp-<ws_hash>.pid` and `/tmp/ivy-mcp-<ws_hash>.port`. Delete stale files and restart.
3. Restart the MCP server. For panther-ivy-plugin: restart via `panther run` or the Claude Code MCP server configuration.
4. Check server logs (`~/.ivy-lsp/ivy-mcp-server.log` or the path configured in the server startup) for crash tracebacks.
5. If the crash repeats on a specific tool call, the tool is triggering an unhandled exception that escapes `safe_tool`. File a bug with the tool name and input parameters.

---

## 9. Sidecar Delegation Failure

**Pattern:** The sidecar call is silently skipped and the tool falls through to local execution. No user-visible error is produced — this is a transparent fallback. Server logs show:

```
[TOOL-ROUTE] <tool_name> -> local (sidecar fallback)
[SIDECAR-ERROR] <tool_name> call failed
```
or:
```
[SIDECAR-TIMEOUT] <tool_name> timed out after <N>s
```

**Tools:** All non-`local_only` tools (ivy_verify, ivy_compile, ivy_diagnostics, ivy_coverage, ivy_analysis, ivy_index, ivy_model_info, ivy_quality, ivy_visualize, ivy_manifest, ivy_extract_requirements, ivy_patterns, ivy_propagation, ivy_iut_test)

**Cause:** The sidecar process is unreachable or returned an error. `call_sidecar_once` returns `None` on any exception (including `TimeoutError`, connection refused, or HTTP error), causing `_try_sidecar_delegation` to fall through to local execution. The tool then runs locally, which is the intended fallback. `local_only` tools (ivy_status (modes: capabilities/health), ivy_workspace, ivy_workflow_state, ivy_rfc) never attempt sidecar delegation.

**Recovery:**
1. In most cases this requires no action — local fallback produces correct results.
2. If local execution is significantly slower than expected (e.g. ivy_verify taking much longer than on the sidecar), check whether the sidecar is running: look for `/tmp/ivy-mcp-<ws_hash>.port` and verify the port is alive with `curl http://127.0.0.1:<port>/health`.
3. To diagnose: enable debug logging (`IVY_LSP_DEBUG=1`) and look for `[SIDECAR-ERROR]` lines with full tracebacks.
4. If the sidecar workspace root does not match the current workspace root, the sidecar is rejected (workspace mismatch). Restart the sidecar from the correct working directory.
5. Adjust sidecar delegation timeout via `IVY_LSP_SIDECAR_DELEGATION_TIMEOUT=<seconds>` if the sidecar is slow to respond.
