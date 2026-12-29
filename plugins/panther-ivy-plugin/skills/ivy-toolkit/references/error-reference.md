# Cross-Cutting Error Reference

Errors that span multiple tools or need non-obvious recovery strategies.
Tool-specific errors are in tool-catalog.md per-tool entries.

Each **Pattern** below shows the result dict a tool returns. The reply you read is that dict rendered as
markdown (tool-catalog.md, "The reply header"): the outcome's status, reason and detail are the header's
`**Outcome**`, `**Reason**` and `**Detail**` lines, a `message` is its `**Message**` line, and the
diagnostics and any counterexample are the body's `### Diagnostics (N)` table and `### Counterexample`
section. A reply states each fact once: the error summary is the body's `### Error Summary` only when no
other field states it, so on a typical FAIL it is the header's `**Detail**`, and a Pattern's
`error_summary` may be absent from the reply you read.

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
- `ivy_visualize` (every mode): with no requirement graph, the same answers as `ivy_analysis(mode="scope")`, typed and worded the same way, with its own sentence `"No view was made -- this is not an empty model."`; the mode's own lists are there and empty. A view that names a file also answers INCOMPLETE `still_computing` while a Language Server's deep index runs.
- `ivy_quality(mode="suggestions")`: an empty `suggestions` list with `context: null` and no marker at all.

**Cause:** The semantic model is built in the background after server startup, or when a tool that reads it asks for it; nothing is built after `ivy_index` runs. The requirement graph is built from the indexed files. Until each is ready, the tools that read it answer from their own handler rather than block.

**Recovery:**
1. An INCOMPLETE `still_computing` answer means wait and retry: the model builds in the background, and its build has no fixed duration. A protocol without a usable stored index is rebuilt from its source files, which takes seconds for a small protocol and can take more than ten minutes for the largest. For `ivy_coverage`'s analysis window, follow its `warnings` entry: while the server is indexing or analysing, retry once the analysis ends; when its entry says the server analyses a file when it is opened, or at its next start, no pass is running and a retry alone changes nothing, so open the files or start a fresh session. When the server's analysis pass is turned off (`IVY_LSP_BULK_ANALYSIS=0`), the entry says so alone, whatever the server is doing: open the files. Otherwise the entry also names the files no analysis pass will reach, and why: for files outside the active workspace, which no analysis pass covers, open them, or start a session whose active workspace covers them; for files that failed their analysis, the next start fails the same way unless the file changes, so fix them, then open them. A fresh session with the same active workspace reaches neither the outside files nor, unless they change, the failed ones. The exact texts are in `ivy_coverage`'s entry in tool-catalog.md. `ivy_index` does not help there: on a Language Server's route it rebuilds the stored index and reloads none of the server's model.
2. Use `ivy_diagnostics(mode="structural")` for immediate syntax and include diagnostics; it does not need the semantic model.
3. An empty answer with no marker (`ivy_quality`'s suggestions) does not prove that there is nothing to suggest; retry once the requirement graph is built.
4. A failed build's `note` says when the build is retried.
5. If the model never becomes ready, call `ivy_status(mode="health")` to read the indexer and build state, and check for errors.
6. If `ivy_status(mode="health")` shows a stuck indexer, restart the MCP server.

---

## 2. Workspace Not Set

**Pattern:**
```json
{ "success": false, "message": "Unknown workspace group '<target>'. Available groups: <list>." }
```
or (when both are omitted for action='set'):
```json
{ "success": false, "message": "action='set' requires either a 'group' or a 'relative_path' parameter." }
```

**Tools:** ivy_workspace (action='set')

**Cause:** The requested workspace group name does not exist in the loaded workspace configuration, or neither `group` nor `relative_path` was given for `action='set'`. Both read ERROR `invalid_argument`. In a workspace that has no groups, any group name reads ERROR `environment_missing`, and the message says where groups come from. On a Language Server's own MCP port `set` and `clear` are refused with ERROR `invalid_argument`, because every client of that port shares the one workspace the server started with.

**Recovery:**
1. Call `ivy_workspace(action="list")` to see available groups (e.g. `"quic"`, `"bgp"`).
2. Use the exact group name from that list in a subsequent `ivy_workspace(action="set", group="<group>")` call.
3. To set the scope to the group that holds a test, pass the test's `.ivy` path as `relative_path` instead of a `group`.
4. If no groups are listed at all, declare them under `workspace_groups` in `.ivyworkspace` and restart the MCP server, which reads them when it starts. Without `workspace_groups`, each protocol's folder under `protocol-testing/` is the group of the layers that lie in it, so declaring a protocol's layers gives it a group too.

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

**Cause:** The HTTP request to `datatracker.ietf.org` (or the IETF RFC index) failed. Common causes: network unavailable, DNS failure, IETF service temporarily down, or firewall blocking outbound HTTP. A fetch or a search that fails for one of these causes reads ERROR `environment_missing`, and a failed search is never told as one that found nothing. When the host answers that it holds no such document (HTTP 404), the document is over the size limit, or the host sends the request on to an address that cannot be asked, the reply reads ERROR `invalid_argument`: correct the number, a retry changes nothing.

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
{ "success": false, "message": "Ivy cannot run here: ivy.ivy_check, ivy.ivy_to_cpp, ivy.ivy_show are not importable by this server's interpreter ({sys.executable}), and every Ivy run starts in that interpreter, so Ivy must be installed into it.", "outcome": { "status": "ERROR", "reason": "environment_missing", ... } }
```

**Tools:** ivy_compile

**Cause:** The Ivy source file contains syntax or semantic errors that prevent compilation (FAIL `diagnostic_error`); the host's C++ build cannot find a header the generated code includes (ERROR `environment_missing`, with diagnostics); the compile ran out of time (INCOMPLETE `timeout`), or died without an error or with the Ivy engine that ran it (INCOMPLETE `aborted`); Ivy itself died on a Python exception and said nothing of the model (ERROR `ivy_crashed`); the call names a missing file (ERROR `file_not_found`), or a file that is no `.ivy` file, or an isolate, a target or a protocol that does not exist (ERROR `invalid_argument`); the compile folder, a fresh folder of links mirroring the folder the file is opened through, could not be prepared (the server has no layer folder linking the test yet, or linking failed), so the compiler never ran (ERROR `staging_failed`, with no diagnostics); or `ivy.ivy_to_cpp` (the module behind `ivyc`) is not importable by the MCP server's own interpreter (ERROR `environment_missing`, with no diagnostics). `ivy_compile` always compiles in that interpreter.

**Recovery:**
1. If `ivy.ivy_to_cpp` is not importable (ERROR `environment_missing`, a `message` and no `diagnostics`): Ivy is not installed into the interpreter the MCP server runs in. PATH is not consulted, so an `ivyc` that works in your shell proves nothing about the server. Install Ivy into that interpreter, or start the server from the venv that has it. `ivy_verify` and `ivy_model_info` make the same check for `ivy.ivy_check` and `ivy.ivy_show`, and the `cli_tools` booleans of `ivy_status(mode="capabilities")` report all three.
2. If compilation failed with diagnostics (FAIL `diagnostic_error`): read the reply's `### Diagnostics (N)` table. Each row names its severity, its location (`file:line`) and its message; identical diagnostics share one row with a Count and a Seen in column. Fix errors starting from the first (errors cascade). Use `ivy_diagnostics(mode="structural")` for a faster structural pre-check before recompiling.
3. If every error diagnostic is a `cpp_compiler` error saying an included file was not found (ERROR `environment_missing`, with diagnostics): Ivy's front-end check and C++ generation passed, and this host cannot build the test binary, for example a test on the standard library's `udp_impl` on a host without `linux/if_packet.h`. Nothing in the model is wrong.
4. If the compile did not finish (INCOMPLETE): nothing was decided about the model. On `aborted` (it died with no error diagnostic, the detail quoting its exit message, or the Ivy engine ended while it ran, as the message then says) or `queue_timeout`, re-run once: a crash or a full queue can pass on a busy machine. On `timeout` (`timed_out: true`), do not re-run, since the same budget repeats it: raise `compile_timeout` in the workspace's `.ivy-lsp.yaml` (300 s by default); it applies at each server's next start, `/mcp` for a compile the MCP process runs and a fresh session for one the session's Language Server runs, the usual route. On `cancelled`, stop.
5. If the compile folder could not be prepared (ERROR `staging_failed`: the header's `**Detail**` reads `the compile folder could not be prepared, so nothing was compiled: <cause>`, and the body's `### Error Summary` reads `staging failed: <cause>`): nothing was compiled and nothing in the model is wrong. The cause is that the server's layer folders are not built yet, that its layer folder does not link the file, or that linking failed. Recompile once the server has finished starting; if the same cause repeats, rebuild the index.
6. If the call was refused (ERROR `invalid_argument` or `file_not_found`): correct the argument the detail names. The same call is refused again.
7. If Ivy crashed (ERROR `ivy_crashed`): the detail is the exception. Nothing was decided about the model, and the fault is Ivy's.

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

**Cause:** The tool exceeded its budget (`TOOL_TIMEOUTS` in the engine's `mcp/tool_budgets.py`, stretched by the tool budget scale) or waited too long for a concurrency semaphore slot. Blocking tools (ivy_verify: 900s, ivy_compile: `compile_timeout` + 60, 360s at the default, ivy_iut_test: 360s) are most common. `ivy_index` (300s) is no such case: when its build needs longer, the call answers INCOMPLETE `still_computing` shortly before its budget ends, and the build goes on as the job `index:<protocol>` or `index:all`. The concurrency slot timeout is 50% of the tool's full timeout.

**Recovery:**
1. For ivy_verify: pass a higher `timeout` parameter (e.g. `timeout=300.0`), up to the tool's budget. A `timeout` above the budget, or of 0 or less, is refused before the call runs (ERROR `invalid_argument`), and a retry of it is refused again: to go higher, raise the budget (steps 3 and 4).
2. For concurrency slot timeouts ("queued too long"): other tools may be blocking slots. Check `ivy_status(mode="health")` for in-flight tool counts. Avoid dispatching 4+ blocking tools in parallel.
3. Override timeouts via environment variables: `IVY_LSP_TOOL_TIMEOUT_<TOOL_NAME_UPPER>=<seconds>` (e.g. `IVY_LSP_TOOL_TIMEOUT_IVY_VERIFY=900`).
4. To stretch every tool's budget together, the user sets the plugin option `tool_timeout_scale` (`/plugin`; from 1 to 10, e.g. 2 doubles them), or the `tool_timeout_scale` key in the workspace's `.ivy-lsp.yaml`, which decides only while the option is at its default, 1. Either applies at each server's next start. `IVY_LSP_TOOL_TIMEOUT_SCALE` set in a Bash command never reaches a running server.
5. For ivy_verify on complex models: use `isolate=<name>` to verify one isolate at a time rather than the whole model.
6. For ivy_index: do not build again. `ivy_status(mode="progress")` shows how far the build is, and `ivy_index(protocol="<protocol>", action="stop")` ends it. A build call for the same protocol joins the running build and waits for it.

---

## 8. MCP Server Unreachable

**Pattern:** No reply at all, so no reply header — Claude Code reports a tool call error or connection failure at the MCP transport layer, not inside tool output. In an interactive session whose server has ended, the call answers `No such tool available` and that the MCP server has disconnected.

When the unreachable server is a sidecar a call was delegated to, the delegating server logs the WARNING `[SIDECAR-ERROR] <tool>: the call was not sent (<cause>); running it locally` and runs the call itself, or, when the call was already sent, a `[SIDECAR-TIMEOUT]` or `[SIDECAR-LOST]` WARNING and no re-run (§ 9).

**Tools:** Any tool (transport-level, not inside tool result)

**Cause:** The MCP server process crashed or was never started. Common causes: an error while the server starts, OOM kill, or the server exiting during a long compilation.

**Recovery:**
1. Run `ivy_status(mode="health")`: if it fails too, the server is down. After `No such tool available … has disconnected` skip this step.
2. Read this session's PID file, `mcp-<wshash>-<session id>-<pid>.pid`, in its Session folder: `$IVY_OBSERVABILITY_DIR/sessions/<session id>/`, else `<workspace root>/.observability/sessions/<session id>/`. `ps -p` on the number inside it, not in its name, says whether the server still runs; the Bash sandbox hides it, so a miss there proves nothing. The port file, `${IVY_LSP_RUNTIME_DIR:-/tmp}/ivy-mcp-<wshash>.port`, is a Language Server's sidecar's (§ 9), not this server's. Delete none of them: other sessions use the port file, and the plugin's hooks and its launcher remove the stale ones.
3. In an interactive session Claude Code does not start an ended server again: its tools stay missing until the user reconnects it, so do not repeat the call or search for the tool. In a headless session (`claude -p`) step 1's call also makes Claude Code start a server that has exited again, once. When that start fails, Claude Code makes no further attempt. The user reconnects the server with `/mcp`.
4. Check the server's log, `ivy-mcp-<timestamp>-<pid>.log` in the same Session folder, for crash tracebacks. A server started with no session logs in `${IVY_LSP_LOG_DIR:-/tmp}` and writes no PID file. One whose log says `(source: session file)` logs in the folder of the last session to start in the workspace, and writes no PID file.
5. If the crash repeats on a specific tool call, the tool is triggering an unhandled exception that escapes `safe_tool`. File a bug with the tool name and input parameters.

---

## 9. Sidecar Delegation Failure

**Pattern:** Two cases, by whether the call was sent. A call that was not sent (the connection or its handshake failed before the send) falls through to a local run, with no user-visible error: a transparent fallback. A call that was sent and then lost (no reply within the delegation deadline, or the connection ended before the reply, as it does at once when the sidecar's process ends) is not re-run: the tool returns INCOMPLETE `still_computing`, carrying `recoverable` (`**Recoverable**`), because the sidecar may still be running it. When the connection ended and nothing serves the sidecar's port any more, the Ivy engine has ended and no run is left to come back to: the tool returns INCOMPLETE `aborted` without `recoverable`, its message saying that the engine ended and that the same call again runs from the start. `ivy_iut_test` keeps `still_computing` with `**Recoverable**: false` even then, its message saying that the experiment may still run or be stopping. An engine that ends in order (the end of its input, the client's `shutdown` or `exit`, SIGTERM, SIGINT, SIGHUP (the terminal was closed), the loss of its parent) asks the experiment to stop, and PANTHER then removes its containers and its network by itself (not on Windows, where that request ends it at once); after any other end, such as a crash or a `kill -9`, nothing asks the experiment to stop, and it goes on by itself. Every lost reply of `ivy_iut_test`, also one lost while the engine lives, names the experiment's folder, `outputs/ivy-iut-<id>` below the PANTHER root; for a call with `config_path`, it says that the folder is a new one below that configuration's `paths.output_dir`. Whichever way the engine ended, `<cause>` below ends with `; nothing serves port <port> any more`.

Server logs show, for a call not sent (a WARNING, then a DEBUG line):
```
[SIDECAR-ERROR] <tool>: the call was not sent (<cause>); running it locally
[TOOL-ROUTE] <tool> -> local (sidecar fallback)
```
where `<cause>` is `no handshake within the <g> s sidecar_handshake_timeout` or the failure the connection raised. For a call sent and then lost (a WARNING, one of the two, then a DEBUG line):
```
[SIDECAR-TIMEOUT] <tool> timed out after <N>s, the <g> s delegation deadline; the reply is lost and the call is not re-run locally
[SIDECAR-LOST] <tool>: the reply was lost <N> s after the send (<cause>); the call is not re-run locally
[TOOL-ROUTE] <tool> -> lost in flight, not re-run
```
`<N>` has one decimal. A reply that arrived whole is returned even when the transport fails afterwards; that is no delegation failure, and is logged as the WARNING `[SIDECAR-ERROR] <tool>: the transport failed after the reply arrived (<cause>); returning the reply`. The `[TOOL-ROUTE]` lines are written at DEBUG, so a log shows them only when its level admits DEBUG (`IVY_LSP_LOG_LEVEL=DEBUG`).

**Tools:** All non-`local_only` tools (ivy_verify, ivy_compile, ivy_diagnostics, ivy_coverage, ivy_analysis, ivy_index, ivy_model_info, ivy_quality, ivy_visualize, ivy_manifest, ivy_extract_requirements, ivy_patterns, ivy_propagation, ivy_search, ivy_iut_test)

**Cause:** The sidecar process is unreachable, or its reply was lost. A call that was not sent runs locally: when the connection or its handshake fails before the send, `call_sidecar_once` returns `None` and `_try_sidecar_delegation` falls through to local execution, which is the intended fallback. A call that was sent and then lost is never re-run, since the sidecar may still be running it: `call_sidecar_once` returns `LostInFlight` (the delegation deadline passed, or the connection ended before the reply, as it does at once when the sidecar's process ends), and the tool returns INCOMPLETE `still_computing`, whose `recoverable` says whether a retry of the same call may be answered from the sidecar's run (only while `progress_retention` is above 0), or, when the sidecar's process is known to have ended, INCOMPLETE `aborted` without `recoverable` (`ivy_iut_test` aside). `local_only` tools (ivy_status (modes: capabilities/health/progress), ivy_workspace, ivy_workflow_state, ivy_rfc, ivy_readback, ivy_assumptions) never attempt sidecar delegation.

**Recovery:**
1. A call that was not sent needs no action: it ran locally, and its reply is that run's.
2. A call that was sent and then lost: when its reply reads `**Recoverable**: true`, retry the same call unchanged, within the window when the reply names one; the retry is answered from the sidecar's run once that run finishes and keeps its result. When that reply is lost too, look at `ivy_status(mode="progress")` first, and call once more only when it shows the call still in flight or `done`. A `done` run may have kept no result: one is kept only for some outcomes, and for `progress_retention` seconds after the run finishes (900 by default). That last call can then start a second run and take as long as the first. When the reply reads `**Recoverable**: false` (a tool that does not recover, or a `progress_retention` of 0), re-run the call only when the user wants a second run, since the first may still be running: on the sidecar, or, for `ivy_iut_test`, as an experiment that goes on without it. For `ivy_iut_test`, look first in the folder that the message names: PANTHER makes one folder in it for the run, whose `experiment_summary.json` says how the tests ended, once the run is over; a run cut short before its tests may write none. When the reply reads `aborted` and no `**Recoverable**` line, the Ivy engine ended and left no run: make the same call once more, which runs from the start, and stop when that one ends without a result too. When that second reply is lost with `**Recoverable**: true`, look it up first in the same way, since the new run may still finish.
3. If local execution is significantly slower than expected (e.g. ivy_verify taking much longer than on the sidecar), check whether the sidecar is running: read its port and verify it is alive with `curl http://127.0.0.1:<port>/health`. The port file is `${IVY_LSP_RUNTIME_DIR:-/tmp}/ivy-sidecar-<wshash>-<Claude Code pid>.port` for this session's own Language Server, which calls go to first, and `${IVY_LSP_RUNTIME_DIR:-/tmp}/ivy-mcp-<wshash>.port` for the last one to start in the workspace.
4. To diagnose: the WARNING lines above name the cause. For its traceback, set `IVY_LSP_LOG_LEVEL=DEBUG` and look for the DEBUG line `[SIDECAR-CLIENT] <tool>: the delegation raised before the send` (or `after the send`), which carries it.
5. A sidecar of another workspace root is not used: calls run locally. It is a thread of the Language Server that Claude Code starts: the user starts a fresh session in the right folder (a set `IVY_WORKSPACE_ROOT` decides first).
6. A call that outlasts its delegation deadline is lost, not re-run. So is a call whose sidecar process ends, and that one is answered at once. It reads INCOMPLETE `aborted`, `ivy_iut_test` aside, and no Ivy run is left on the sidecar. The deadline is the tool's runner deadline (`IVY_LSP_TOOL_TIMEOUT_<TOOL>`) plus `IVY_LSP_DELEGATION_MARGIN` (30 s by default); the pre-send handshake is bounded by `IVY_LSP_SIDECAR_HANDSHAKE_TIMEOUT` (8 s by default).
