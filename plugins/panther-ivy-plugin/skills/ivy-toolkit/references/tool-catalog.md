# Ivy-Tools MCP Tool Catalog

Standardized per-tool reference. Timeout, Tier, and Rendering values come from
`_TOOL_TIMEOUTS` and `_TOOL_METADATA` in `ivy_lsp/mcp/tools/__init__.py`.

**Rendering note:** Tools marked `hook` are post-processed by `render/tool-result.py`.
Do not reformat their output. Tools marked `raw` return JSON — format per the Ivy Guided style's "Citation and formatting" section.

**Workspace context (`_context`).** A dict result from a call made while a workspace is active carries `_context`: `workspace`, `layers`, `set_by`, `files_in_scope`, `files_total`, and `collisions_in_scope`/`collisions_total` when there are collisions; a result naming a test scope adds `ivy_role`, `tests_role`, `mirror`, and `closure_size` when it reports `include_closure_size`. With neither an active workspace nor a scope, no `_context` is written. The rendered text opens with a one-line `>` banner built from it (Workspace, Files, Collisions, Mirror) unless `no_context_banner` (`IVY_LSP_NO_CONTEXT_BANNER`) is on. Most calls are delegated to a sidecar host, a Language Server serving the tools. A delegated result carries the calling session's `_context`, computed as for a local run and replacing any the host sent, plus `route` (`"own"`: the session's own Language Server; `"slot"`: the host holding the workspace slot; `null`: not recorded) and `host_session_id` (the id the host logs under, or `null`); with no active workspace, these two fields stand alone. A result run in the MCP process has no `route`. The caller renders a delegated result again, its banner ending `**Sidecar host**: own, session <id>` or `**Sidecar host**: workspace slot, session <id>` (`rule not recorded` / `session not named` for a `null`). An `isError` result is stamped too but keeps its error message as its text, with no banner; a result with no structured dict keeps its `structuredContent`, with the `Sidecar host` line before its text. A reply lost in flight (INCOMPLETE `still_computing`) carries the same `_context`, with the route of the host that went silent.

---

## 1. Verification and Compilation

### ivy_verify
Run `ivy_check` on an Ivy file to verify formal properties.

| Field | Value |
|-------|-------|
| Parameters | relative_path (str), isolate (str, None), use_cache (bool, False), compact (bool, True), scope (str, ""), timeout (float, 120.0), fan_out (bool, False), protocol (str, None), action (str, None), seed (int, None) |
| Returns | { success, diagnostics: [{ file, line, severity, message }], diagnostic_count, error_summary, check_results: { total, passed, failed, isolate_summary, failed_checks }, duration_seconds, cached, outcome, timed_out?, counterexample?, counterexample_trace?, raw_output?, include_closure_complete?, unresolved_includes?, fan_out?, fan_out_skipped_reason?, warnings?, journal_event_ids?, journal_protocol_dir?, full_output?, preserved_output? } |
| Returns (isolate fan-out ran) | the same keys, merged over every isolate's run, plus { fan_out: true, isolates, isolates_skipped, isolate_budgets }; `outcome.mode` is `fan_out` |
| Returns (per-action fan-out ran) | the same keys, merged over every public action's run, plus { fan_out: true, actions, actions_skipped, action_budgets, probe_seconds }; `outcome.mode` is `action_fan_out` and `outcome.subject` the isolate |
| Returns (argument error) | { success: false, message } plus the ERROR `internal_error` outcome every argument error carries; nothing ran, so nothing is cached or journalled |
| Timeout | 900s |
| Tier | blocking |
| Rendering | hook |
| Concurrency | shares compilation semaphore; in-flight dedup prevents parallel runs for the same (file, isolate, action, seed) |

`raw_output` is present only with `compact=False`, cut at the configured `max_raw_output_length`. Whenever it is left out or cut, `full_output` is the absolute path of a file in the session's Session folder that holds the checker's whole output (its list of checks, not a counterexample trace), or a sentence starting `not kept:` that says why no file was kept; a result that carries the whole output has no `full_output`. `compact` keeps the structured `counterexample` and its formatted `counterexample_trace`, which are present only on a failing run whose output carries a counterexample. `timed_out: true` marks a run the timeout ended; its `error_summary` keeps whatever the partial output revealed. `include_closure_complete: false`, with `unresolved_includes` when they are known, says why this file will never report `cached: true`. When `scope` names a test scope the workspace context has, the result names that scope.

`preserved_output` is on every run of the four evidence tools, `ivy_verify`, `ivy_compile`, `ivy_iut_test` and `ivy_coverage`, and is what a determination cites as the run's output. It is `{digest, size, sub_kind, protocol}`, naming the run's whole output, kept never rotated at `.panther-ivy/preserved/tool_output/<digest>` in the home the call's `protocol` names; or it is a sentence starting `not preserved:` that says why nothing was kept: no protocol named, the protocol names no home, the write failed, or, on a delegated call, the server that ran it returned no such field. Only a `protocol` the call names gives a home, never one derived from `relative_path`. A refusal before any run carries no field. Unlike `full_output`, it is kept whatever `compact` and the cut leave out, and a cache hit names the same digest as the run it repeats. `ivy_verify` keeps `raw_output` whole; `ivy_compile` its `raw_output`; `ivy_coverage` its result before `max_items` and `compact` cut it, as sorted-key JSON; `ivy_iut_test` one document of three sections, `stdout`, `stderr` and `iut_logs`, each opened by a line naming it and its byte length.

**Journalling (`protocol`).** `protocol` names the home this run's `verify_result` rows are filed in: the protocol of the workflow the run belongs to, or `plugin`. It is never derived from `relative_path`: a run that names no protocol is not journalled, and its `warnings` say so (journal map ticket 16). `warnings` is present when the run could not be journalled. `journal_event_ids` and `journal_protocol_dir` are present when `verify_result` rows were journalled and absent otherwise; the plugin's PostToolUse hook `record/journal-stamp.py` stamps those rows with the calling session's id. Under a fan-out each isolate's (or each action's) run is journalled on its own and the merged result lists every row's id; the merged fold itself is never journalled. A warning with one cause, such as no active workflow, is listed once rather than once per run. An action-scoped run's rows carry `action`, and `seed` when it is not 0, beside `isolate`. A verdict reached with no `ivy_check` run writes no row, and its `warnings` say `verify_result not journalled: no check ran: …`. That covers the per-action fan-out's probe outcomes below, and a single per-action check whose isolate a fresh cached probe recorded as failing `create_isolate` (FAIL `diagnostic_error`, below). An argument error writes no row either and carries no such warning: it is a refused call, not a verdict.

**Fan-out (`fan_out`).** With `fan_out=True` and no `isolate` named, each declared isolate is verified in its own `ivy_check` run instead of the whole file in one. Each isolate gets a fair share of `timeout`, which is then the budget for the whole fan-out rather than a per-isolate figure, so one stalled isolate no longer costs the others their verdicts, and the result names every isolate that reached none. It is off by default: a whole-file run is one solver invocation and stays cheaper whenever it completes. It falls back to the whole-file run when no isolate is declared (or the semantic model is not built, so the file's isolates cannot be read); in both cases the result carries `fan_out: false` and a `fan_out_skipped_reason` naming which.

**Per-action fan-out (`fan_out=True` with `isolate`).** Naming an isolate no longer switches the fan-out off: every public action of that isolate runs in its own per-action check (below). The action list comes from the public-action probe, which loads the file once and runs `ivy_check`'s own per-isolate loop without the solver; a fresh cached probe costs nothing, and otherwise its time comes out of `timeout` before the rest is shared between the actions. The merged outcome carries `mode: "action_fan_out"` and `subject: <isolate>`; its `evidence.subjects` are the actions evaluated and `evidence.unevaluated` the ones the budget never reached. **Even an all-PASS fold keeps the caveat**: its detail is `the public actions of isolate I preserve the invariants; initialization and properties were not checked.` — it is not a verdict on the isolate. The probe's own outcomes, reached with no check run: a probe timeout, or an `ok` probe that left no budget, is INCOMPLETE `timeout`; a probe that could not load the file, or could not create the isolate, is FAIL `diagnostic_error`; a probe result that cannot be read (a probe crash, or a revision skew between the probe and the server) is ERROR `internal_error`, carrying the probe's message; an isolate with no public action is ERROR `model_unavailable`. An isolate the probe does not list, or one `ivy_check` would skip (an `extract`, a trusted isolate, an isolate proof, a non-`ic` method), is an argument error naming `isolate`.

**Per-action checks (`action`, `seed`).** `action` names one exported action of `isolate` to check alone; `ext:X` and `X` are the same action (the prefix is stripped, and the bare name is what is keyed, journalled and reported). A per-action check runs only "external actions must preserve the invariant" for that action: **initialization and properties are not checked, so a per-action result is never an isolate verdict.** Its outcome carries `mode: "action"` and `subject: <action>`, and the isolate survives only in the detail's prefix, `action X of isolate I: …`; a PASS's detail is exactly `action X of isolate I preserves the invariants; initialization and properties were not checked.` `action` needs `isolate` (an argument error naming `isolate` otherwise) and is refused together with `fan_out=True` (an argument error naming both). When the file has a fresh cached public-action probe, an isolate it does not list, an isolate `ivy_check` would skip, and an action the isolate does not export are refused at validation, naming the argument and listing what the probe knows. An isolate whose `create_isolate` that probe recorded as failing gives FAIL `diagnostic_error`, the word `ivy_verify` gives a model that fails to load, with the detail `action X of isolate I: the public-action probe could not create the isolate: <Ivy's message>` and Ivy's error as the diagnostic. No check runs, so nothing is cached or journalled, and the `warnings` say `no check ran`. With no fresh probe the action passes through, and the checker's end-of-run refusal becomes ERROR `unknown_action`. `seed` is the solver's random seed (Ivy's `seed=`, Z3's `smt.random_seed`), a non-negative integer — a bool or a string is refused on the wire. `seed=0` is Ivy's default, the same run as none; any other seed is its own run, cached and dated apart. Every run of the call, a fan-out's sub-runs included, gets the seed. For example, `ivy_verify(relative_path="<file>", isolate="this", action="<action>", seed=3, protocol="<protocol>")` checks one action of `this` under seed 3.

**Errors:**
- ERROR `environment_missing`: `"ivy.ivy_check is not importable by this server's interpreter ({sys.executable}). ivy_verify runs Ivy in that interpreter, so Ivy must be installed into it."` → Ivy is not installed into the interpreter the MCP server runs in. PATH is not consulted: `ivy_verify` launches `ivy.ivy_check` through that interpreter, so install Ivy into it (or start the server from the venv that has Ivy).
- ERROR `ivy_install_mismatch` (`isError: true`), only when `ivy_install.refuse_on_mismatch` is on (env `IVY_LSP_REFUSE_ON_MISMATCH`, or the `ivy_install:` map in `.ivy-lsp.yaml`; default off): `message` is `"Ivy install mismatch in the {process} process: ivy.ivy_check loads from {origin}, which is not under the canonical root {canonical_root}"` and the result carries an `ivy_install` payload → the process answering the call imports Ivy from outside the canonical root. Fix the launcher or venv, not the model.
- With `refuse_on_mismatch` off, the same mismatch does not stop the run: the result's `warnings` carries `"ivy_install_mismatch: Ivy install mismatch in the {process} process: ivy.ivy_check loads from {origin}, which is not under the canonical root {canonical_root}"`.
- ERROR `unknown_action`: detail `action X of isolate I: X is not an exported action of any isolate`, ending `; known public actions: a, b` when a stale cached probe knew the isolate's actions → the checker refused the name. Correct it, or run every public action of the isolate with `ivy_verify(relative_path="<file>", isolate="<isolate>", fan_out=True, protocol="<protocol>")`.
- ERROR `model_unavailable` (per-action fan-out only): `the public actions of isolate I: the public-action probe lists none, so there is nothing to check` → the isolate exports no action, so there is nothing to fan out; verify the isolate whole instead.
- Argument errors, each naming the argument (nothing runs): `"action= needs isolate=: …"`; `"action= and fan_out=True cannot be combined: …"`; `"action='…' is not an action name: …"`; `"seed= must be a non-negative integer, got …"`; `"isolate='d' is not an isolate of this file, …; its isolates are: …"` and `"isolate='c' has no action ivy_check would check, …"` (from a fresh probe); an `action` the isolate does not export, listing its public actions.
- `"File not found: <path>"` → relative_path doesn't exist; check workspace root
- `"Model timed out after <N>s"` → model too complex; increase timeout param or use isolate= to narrow scope
- `"Tool queued too long (>Ns)"` → concurrency slot unavailable; other blocking tools running; wait and retry

**When to use:** Final formal property verification; use `ivy_diagnostics(mode="structural")` first during edit loops. When a whole isolate walls at the budget, `action` (one action) or `fan_out=True` with `isolate` (every public action) still reaches verdicts — per-action ones, which say what was checked and never stand for the isolate.

---

### ivy_compile
Compile an Ivy file to a test executable using `ivyc`.

| Field | Value |
|-------|-------|
| Parameters | relative_path (str), target (str, "test"), isolate (str, None), scope (str, ""), protocol (str, None) |
| Returns | { success, diagnostics, diagnostic_count, error_summary, raw_output, duration_seconds, preserved_output } |
| Timeout | 360s |
| Tier | blocking |
| Rendering | hook |
| Concurrency | shares compilation semaphore with ivy_verify |

**Errors:**
- ERROR `environment_missing`: `"ivy.ivy_to_cpp is not importable by this server's interpreter ({sys.executable}), and no Docker image is configured. Without Docker, ivy_compile runs Ivy in that interpreter, so Ivy must be installed into it."` → no Docker executor is configured and Ivy is not installed into the interpreter the MCP server runs in (`ivyc` is `ivy.ivy_to_cpp`'s entry; PATH is not consulted). Configure the Docker executor, or install Ivy into that interpreter. With an executor configured, this check is skipped.
- ERROR `ivy_install_mismatch` (`isError: true`), only when `ivy_install.refuse_on_mismatch` is on (env `IVY_LSP_REFUSE_ON_MISMATCH`, or the `ivy_install:` map in `.ivy-lsp.yaml`; default off): `message` is `"Ivy install mismatch in the {process} process: ivy.ivy_check loads from {origin}, which is not under the canonical root {canonical_root}"` and the result carries an `ivy_install` payload → the process answering the call imports Ivy from outside the canonical root. Fix the launcher or venv, not the model.
- With `refuse_on_mismatch` off, the compile runs and the result's `warnings` carries `"ivy_install_mismatch: Ivy install mismatch in the {process} process: ivy.ivy_check loads from {origin}, which is not under the canonical root {canonical_root}"`.
- `"Docker setup failed (exit N)"` → container setup error; check Docker daemon and image availability
- `"File not found: <path>"` → relative_path doesn't exist; verify path relative to workspace root
- `"Invalid parameter"` → isolate or target contains shell-unsafe characters

**When to use:** Generate the test binary for IUT testing; required before `ivy_iut_test`.

---

### ivy_model_info
Display the structure of an Ivy model using `ivy_show`.

| Field | Value |
|-------|-------|
| Parameters | relative_path (str), isolate (str, None) |
| Returns | { success, output, duration_seconds, redirected_from?, redirected_to? } |
| Timeout | 60s |
| Tier | fast |
| Rendering | raw |
| Concurrency | standard |

**Errors:**
- ERROR `environment_missing`: `"ivy.ivy_show is not importable by this server's interpreter ({sys.executable}). ivy_model_info runs Ivy in that interpreter, so Ivy must be installed into it."` → Ivy is not installed into the interpreter the MCP server runs in (PATH is not consulted); install Ivy into it.
- An Ivy install mismatch never refuses this tool, whatever `ivy_install.refuse_on_mismatch` says. In both flag states the result's `warnings` carries `"ivy_install_mismatch: Ivy install mismatch in the {process} process: ivy.ivy_check loads from {origin}, which is not under the canonical root {canonical_root}"` → the answering process imports Ivy from outside the canonical root; fix the launcher or venv.
- `"File not found: <path>"` → path doesn't exist
- Auto-redirects to test entry point when no isolate is specified; `redirected_to` shows effective path

**When to use:** Inspect types, relations, and actions in a model without full verification.

---

### ivy_assumptions
Report what a spec's axioms assume, and whether a `ivy_verify` PASS can be trusted.

| Field | Value |
|-------|-------|
| Parameters | relative_path (str), mode (str: "list"/"audit", default "audit") |
| Returns (list) | { axioms: [{formula, shape, severity, relations, sorts, uninterpreted_sorts, reason}], axiom_count, uninterpreted_sorts, isolates, file, mode } |
| Returns (audit) | the above plus { trusted (bool), errors, summary } |
| Timeout | 120s |
| Tier | slow |
| Rendering | raw |
| Concurrency | standard; compiles the file itself (needs_model=False) |

**Errors:**
- `"Unknown mode '<m>'"` → valid: list, audit
- `"File not found: <path>"` → path doesn't exist
- `"Could not build a module snapshot"` → the file must compile first; run `ivy_compile`
- ERROR `ivy_install_mismatch` (`isError: true`), only when `ivy_install.refuse_on_mismatch` is on (env `IVY_LSP_REFUSE_ON_MISMATCH`, or the `ivy_install:` map in `.ivy-lsp.yaml`; default off): `message` is `"Ivy install mismatch in the {process} process: ivy.ivy_check loads from {origin}, which is not under the canonical root {canonical_root}"` and the result carries an `ivy_install` payload → the process answering the call imports Ivy from outside the canonical root. Fix the launcher or venv, not the model.
- With `refuse_on_mismatch` off, the tool runs (either mode) and the result's `warnings` carries `"ivy_install_mismatch: Ivy install mismatch in the {process} process: ivy.ivy_check loads from {origin}, which is not under the canonical root {canonical_root}"`.

**When to use:** After any PASS you intend to act on, and before an IUT run.
`ivy_verify` reasons over a finite abstraction, but the generated tester registers
an uninterpreted Ivy sort with `mk_int`, making it an infinite Z3 `Int`. A totality
axiom over such a sort forces the solver to decide a relation over infinitely many
pairs and never converges — while `ivy_compile`, `ivy_check` and the manifest all
report healthy. This is the check none of those perform; its absence cost BGP four
months of dead wire runs (`bgp_type.ivy:19-22`). Irreflexivity and transitivity over
the same sort are harmless and are reported at INFO, not ERROR.

`mode="list"` is pure introspection with no verdict; `mode="audit"` adds the
`trusted` decision. The split mirrors `rocq_assumptions` / `rocq_verify` so that
exploration does not have to inherit a gate's policy.

---

## 2. Analysis and Diagnostics

### ivy_diagnostics
Multi-layer diagnostic analysis of an Ivy file, plus workspace-level verification dashboard.

| Field | Value |
|-------|-------|
| Parameters (structural/full/collisions) | relative_path (str), mode (str, "full"), layers (list[str], None), min_severity (str, None), scope (str, "") |
| Parameters (dashboard) | mode="dashboard" |
| Returns (structural/full/collisions) | { diagnostics, diagnostic_count, by_source, error_count, warning_count } |
| Returns (structural/full, no include resolver) | structural: { success: false, file, mode, diagnostics, diagnostic_count, error_count, warning_count, includes_unchecked, note, outcome: { status: "INCOMPLETE", reason: "resolver_unavailable", … } }; full also carries by_source, hint_count, info_count, layer_errors, partial |
| Returns (dashboard) | { success, total_files, verified, failed, pending, cache_size, cache_max, verified_files, failed_files } |
| Timeout | 120s |
| Tier | fast (structural mode), slow (full/dashboard modes) |
| Rendering | hook |
| Concurrency | needs_model=True; waits for model build before full/semantic layers |

**Include resolution.** An `include` is resolved by the include resolver the parser uses (`IncludeResolver.resolve`): one include, one answer. The basename cache never decides which file an include names; it only suggests a near miss (`ivy.include.nearMiss`) for an include the resolver could not resolve.

**Errors:**
- INCOMPLETE `resolver_unavailable` (`mode="structural"`, and `mode="full"` when its `structural` layer runs): `success` is `false` and `note` is `"no include resolver in this process; N includes unchecked"` → the process answering the call has no include resolver (its startup init failed or, for a call the LSP sidecar serves, the LSP indexer is not ready yet), so the include check was skipped, not passed. No unresolved-include diagnostic is guessed; the other diagnostics stay. `includes_unchecked` is the number of `include` lines `INCLUDE_RE` (`^\s*include\s+(\w+)`) matches on the raw, unmasked source — exactly the set `check_unresolved_includes_raw` would have checked — so an `include` line inside a `<<< >>>` native block counts, while a `#`-commented one never matches and is not counted. Retry once the LSP is ready; if it persists, read `ivy_status(mode="health")`'s `server.include_resolver` and look in the MCP log for `IncludeResolver init failed; tier-1 parsing will be limited`.
- `"Unknown mode '<m>'"` → valid modes: structural, full, collisions, dashboard
- `"Model is still building"` → model not ready; use mode="structural" or retry in 30s
- `"File not found: <path>"` → path doesn't exist
- Empty `verified_files` and `failed_files` (dashboard) → cache is cold; no verifications have been run yet
- `cache_size == 0` (dashboard) after running `ivy_verify` → verify that `use_cache=True` was set on the call

**When to use:** `mode="structural"` after every file edit (instant); `mode="full"` before committing changes; `mode="collisions"` to debug include resolution conflicts; `mode="dashboard"` for workspace-level verification overview before a review session.

---

### ivy_analysis
Consolidated analysis tool: include dependency graph (mode="includes") or endpoint mirror scope (mode="scope").

| Field | Value |
|-------|-------|
| Parameters (mode="includes") | relative_path (str, None), detail (str, "summary"), limit (int, 30), scope (str, "") |
| Parameters (mode="scope") | relative_path (str) |
| Returns (includes, focused) | { file, includes: [{ module, resolved_path, candidates? }], included_by, transitive_includes } |
| Returns (includes, focused, no include resolver) | { success: false, file, includes: [{ module }], included_by, includes_unchecked, note, outcome: { status: "INCOMPLETE", reason: "resolver_unavailable", … } } |
| Returns (includes, summary) | { total_files, entry_points, entry_point_count, most_included } |
| Returns (scope) | { file, endpoint_mirrors, endpoint_mirror_count, tester_role?, include_closure?, include_closure_size?, exported_actions?, imported_actions?, partition?, collision_report? } |
| Timeout | 60s |
| Tier | slow (includes) / fast (scope) once the requirement graph is built; on a cold graph a scope call can time out while the graph builds — retry |
| Rendering | raw |
| Concurrency | standard (includes) / needs_model=True (scope) |

**Includes for one file (`relative_path` given).** `includes[].resolved_path` is the include resolver's answer (`IncludeResolver.resolve`, the parser's own), root-relative, or `null` when the include does not resolve: one include, one answer. `includes[].candidates` is present only when more than one file has that basename, and is the shadowing set (every same-basename file), not a list of possible answers. `transitive_includes` is walked through the same resolver, each module resolved from the file that includes it. The workspace-wide forms (no `relative_path`) need no resolver.

**Scope keys.** `partition` is present whenever the answering process has an include resolver (its value may be `null`); `collision_report` (`{ basename, variants }`, the basename with its `.ivy` extension) only when the file's basename is shared by more than one file. With no resolver both are absent. `endpoint_mirrors` lists the tests that include the file.

**Errors:**
- `"Skipping unreadable file"` (warning, includes mode) → OSError reading a file; graph is partial
- Shadowed basename (includes mode): `includes[].candidates` lists the shadowing set, every file with that basename, when there is more than one; `resolved_path` is still the resolver's one answer, the file the parser includes
- INCOMPLETE `resolver_unavailable` (includes mode with `relative_path`): `success` is `false` and `note` is `"no include resolver in this process; N includes unchecked"` → the process answering the call has no include resolver (its startup init failed or, for a call the LSP sidecar serves, the LSP indexer is not ready yet). `includes` lists module names only, with no `resolved_path` and no `candidates`; `transitive_includes` is absent; `includes_unchecked` counts the file's `include` lines. Nothing is guessed. Retry once the LSP is ready; if it persists, check `ivy_status(mode="health")`'s `server.include_resolver` and the MCP log, as for `ivy_diagnostics`
- `"File not found: <path>"` (scope mode) → path doesn't exist
- `"Model is still building"` (scope mode) → retry in 30s
- Empty `endpoint_mirrors` (scope mode) → file is not a test entry point; check include graph

**When to use:** `mode="includes"` to understand include chains, find entry points, or diagnose unresolved includes. `mode="scope"` to determine the tester role and include closure for a test file before running coverage or verification.

---

### ivy_status
Consolidated status tool: Ivy entry-module importability (mode="capabilities") or server health (mode="health"). The `cli_tools` booleans (capabilities) and the `capabilities` booleans (health) keep the keys `ivy_check`, `ivyc` and `ivy_show`, but each now reports whether this server's interpreter can import `ivy.ivy_check`, `ivy.ivy_to_cpp` or `ivy.ivy_show`; PATH is not consulted.

| Field | Value |
|-------|-------|
| Parameters | mode (str: capabilities/health) |
| Returns (capabilities) | { success, cli_tools, mcp_tools, mcp_tool_count, workspace_index_loaded, parsing_tiers, staging_health } |
| Returns (health) | { success, server: { workspace, staging_dir, workspace_index_loaded, include_resolver }, model_status, verification_cache, tool_metrics, capabilities, workspace_files, workspace_files_basis, ivy_install } |
| Timeout | 10s |
| Tier | instant |
| Rendering | raw |
| Concurrency | local_only; never delegated to sidecar |

**Errors:**
- `"parsing_tiers": {"error": "probe timed out"}` (capabilities) → parser tier detection exceeded 3s; non-fatal
- `"workspace_index_loaded": false` (capabilities) → index not yet built; call `ivy_index` to build
- `"verification_cache": {"error": "<exc>"}` (health) → cache summary failed; non-fatal, server still running
- `server.include_resolver` (health) → this MCP process's include resolver: `{available: true, layer_count, files_mapped_to_layers, symlink_failures}`; `{available: false, reason: "resolver_unavailable"}` when this process has no include resolver; or `{available: true, error: "<ExcType>: <msg>"}` when reading the resolver's staging health raised. `available: true` does not prove startup init succeeded: a staging failure after the resolver was constructed leaves it in place, so health reads `available: true` while the MCP log says `IncludeResolver init failed; tier-1 parsing will be limited`. Check the log for that line; a non-zero `symlink_failures` is a further sign, but zero does not rule the failure out. The full staging dict stays in `mode="capabilities"`'s `staging_health`. This tool is `local_only`, so the value never describes the LSP sidecar's resolver: **a sidecar-served `ivy_diagnostics` or `ivy_analysis` can still answer INCOMPLETE `resolver_unavailable` until the LSP is ready, even while this reads `available: true`.**
- `"workspace_files": -1` (health) → the count threw, in discovery (`find_ivy_files`) or in the `exclude_paths` filter; `workspace_files_basis` is still present; check workspace root path
- `"workspace_files_basis": "discovered, exclude_paths honoured"` (health) → always this string, beside the int `workspace_files`: the count is the discovered `.ivy` files minus every file at or under an `exclude_paths` entry, path-shaped entries (`protocol-testing/apt/x`) included, which standalone discovery, excluding by directory basename only, never applies
- `"ivy_install"` (health) → which Ivy the answering process imported: `{origin, stdlib, canonical_root, match, process, on_mismatch}`. `origin` is where `ivy.ivy_check` loads from and `stdlib` is Ivy's standard-library directory. `match` is `true` when `origin` lies under `canonical_root` (both resolved through symlinks), `false` when it does not, and `null` when either is unknown. `canonical_root` is an `ivy/` package directory: inside a PANTHER checkout `<panther_ivy>/ivy`, so a copy of Ivy installed elsewhere in the checkout (a submodule's own virtual environment) reads `false`; a configured `ivy_install.canonical_root` (`IVY_CANONICAL_ROOT`) names one directly. **`match: false` means the answering process imports Ivy from outside the canonical root**; fix the launcher or venv, not the model. `process` is `"mcp"` or `"lsp"` and names the answering process only; this tool is always answered by the MCP process, so a call delegated to the LSP sidecar is gated by that process's own record, which this does not show. `on_mismatch` is `"warn"` or `"refuse"`, the effect of `ivy_install.refuse_on_mismatch`. The whole value is the string `"unavailable (not recorded)"` when the process recorded no install.

**When to use:** First step in any triage sequence; `mode="capabilities"` to confirm MCP connectivity and whether this server's interpreter can import Ivy's entry modules; `mode="health"` to inspect uptime, cache status, tool metrics, model status, and which Ivy install the server imported.

---

## 3. Coverage and Traceability

### ivy_coverage
Unified RFC requirement coverage analysis.

| Field | Value |
|-------|-------|
| Parameters | mode (str, "stats"), relative_path (str, None), protocol (str, None), compact (bool, True), max_items (int, 50), scope (str, "") |
| Returns (stats) | { total, covered, uncovered, coverage_percent, by_level, by_layer, uncovered_ids } |
| Returns (matrix) | { total_requirements, covered, uncovered, matrix } |
| Returns (gaps) | { unguardedStateVars, uncoveredRfcRequirements, orphanRequirements, summary } |
| Returns (diff) | { baseline_coverage_percent, current_coverage_percent, delta_percent, new_gaps, recovered } |
| Returns (every mode) | the mode's keys plus `preserved_output`: the uncut result, before `max_items` and `compact`, in the home only an explicit `protocol` names (see `ivy_verify`) |
| Timeout | 120s |
| Tier | slow |
| Rendering | hook |
| Concurrency | needs_model=True |

**Errors:**
- `"Unknown mode '<m>'"` → valid: matrix, stats, gaps, diff
- `"Model is still building"` → retry in 30s
- `"No coverage baseline cached"` (diff mode) → run `mode="stats"` first to create baseline
- `"No requirements found"` → no manifest loaded; run `ivy_manifest(mode="info")` to check

**When to use:** `mode="stats"` for overall coverage; `mode="gaps"` to find unguarded state; `mode="matrix"` for full requirement-to-assertion mapping; `mode="diff"` after edits to see regression.

**Scoping (`relative_path`).** The one path parameter is resolved three ways by what the path turns out to be: a directory covers everything beneath it, a test entry point the requirement graph knows covers its transitive include closure, and any other file covers that one file (table under **Coverage Tool Scoping** at the end of this file). The test-entry-point case is endpoint-mirror scoping: the test resolves to its transitive include closure, which is the scope the NCT methodology is defined over, so pointing `relative_path` at a test entry point is what makes a result NCT-aligned. Every mode uses it, but `mode="gaps"` does not narrow all of its outputs the same way. `unguardedStateVars` and `orphanRequirements` come from the visualization layer, which narrows **only for an exact test entry point**; a directory or an ordinary stack file leaves them on whatever scope is already active. `uncoveredRfcRequirements` is recomputed the way `mode="stats"` computes it, so it honours all three. `scope` is used only when `relative_path` is omitted, and an unknown scope name proceeds unscoped.

**Other parameters.** `protocol` is used by `gaps`, `stats` and `diff`; for `diff` it must match the protocol passed to the `stats` call that set the baseline it compares against. `compact` (default on) strips the internal `_uncovered_ids_full` and `_covered_ids` fields from `stats` results. `max_items` (default 50; 0 turns it off) cuts `matrix` rows (`matrix_truncated`, `matrix_total`), `gaps`' three lists (with `*_truncated` / `*_total` keys) and its `patternCoverage` sub-lists, and `diff`'s `new_gaps` / `recovered` (`<key>_truncated`, `<key>_total`). In `stats`, `uncovered_ids` is always capped at 50, whatever `max_items` says, and `max_items` trims it further (`uncovered_ids_truncated`) only when `compact` is on.

---

### ivy_extract_requirements
Parse RFC text to extract MUST/SHOULD/MAY normative requirements.

| Field | Value |
|-------|-------|
| Parameters | rfc_text (str, ""), mode (str, "structured"), rfc_name (str, ""), protocol (str, ""), base_section (str, ""), rfc_source (str, ""), sections (str, "") |
| Returns (structured) | { requirements, total, by_level } |
| Returns (manifest) | { yaml, total_requirements, suggested_path, by_level } |
| Timeout | 30s |
| Tier | slow |
| Rendering | raw |
| Concurrency | standard |

**Errors:**
- `"Either rfc_text or rfc_source must be provided"` → pass at least one text source
- `"rfc_name is required for output='manifest'"` → add rfc_name parameter
- `"Failed to fetch RFC: <exc>"` → network error fetching rfc_source; check connectivity or use rfc_text

**When to use:** Generate a requirements manifest from raw RFC text as the first step in traceability setup.

---

### ivy_manifest
Discover, validate, and manage requirement manifest files.

| Field | Value |
|-------|-------|
| Parameters | mode (str, "info"), protocol (str, ""), rfc_source (str, ""), check_online (bool, False) |
| Returns (info) | { manifests, total_manifests, protocols_without_manifests } |
| Returns (validate) | { results, total_manifests, all_valid } |
| Returns (staleness) | { reports } |
| Returns (refresh) | { rfc_source, new_requirements_found, current_manifest_ids, by_level } |
| Timeout | 60s |
| Tier | fast |
| Rendering | raw |
| Concurrency | standard |

**Errors:**
- `"Unknown mode '<m>'"` → valid: info, validate, staleness, refresh
- `"rfc_source is required for mode='refresh'"` → provide an RFC number or URL
- `"Failed to fetch/parse: <exc>"` → network or parse error in refresh mode

**When to use:** Audit manifest completeness before running coverage; `mode="validate"` to catch malformed manifests.

---

### ivy_search
Find modelled predicates by substring, over RFC text and formulas.

| Field | Value |
|-------|-------|
| Parameters | q (str, "" — required; a blank query is refused), protocol (str, None), limit (int, 25) |
| Returns | { query, protocol, corpus_size, described_records, total_matches, count, truncated, results: [{ id, kind, formula_text, description, req_ids, file, line, protocol }], outcome, note? } |
| Timeout | 120s |
| Tier | fast |
| Rendering | raw |
| Concurrency | standard; needs_model=False, because the requirement graph it reads is readable before the semantic model is |

Searches this workspace's Ivy model corpus: every require/ensure/assume/assert the requirement graph holds, matched against the RFC sentence it is tagged with, its formula, and its file:line id. The match is a case-insensitive **substring** match, in corpus order. It does not rank, stem, tokenise or correct spelling, so "holdtimer" will not find "hold timer"; search for a phrase that would literally appear. `protocol` restricts the corpus to one protocol, matched case-insensitively; omit it to search every protocol the graph covers. This is not `ivy_rfc(mode="search")`, which searches published RFC documents on the IETF Datatracker; `ivy_search` never leaves the workspace.

**Reading a zero.** Read `count` against BOTH counters before concluding anything from a zero. `corpus_size` 0 means the scope matched no predicates. Otherwise `described_records` 0 means nothing in scope carries an RFC description, so the description half of the search matched empty strings and a miss on RFC wording proves nothing. Only when both counters are non-zero is zero hits a real miss.

A `note` is present whenever either counter is 0. With `corpus_size` 0 it says the corpus for the scope is empty, so nothing was searched and zero results mean the scope matched no requirement constructs, not that the query missed. With `described_records` 0 it distinguishes an untagged scope from a workspace whose manifests never loaded. Do NOT read `described_records` 0 as a broken server on its own: the note says which of the two it is.

**Truncation and `req_ids`.** At most `limit` records come back (default 25; it must be at least 1), and `count` is the number returned. When more matched, `truncated` is true and `total_matches` gives the full count. Each result's `req_ids` come from navigational COVERS edges, which expand coarse tags by prefix: they locate related RFC entries and are NOT a coverage claim. Use `ivy_coverage` for crediting.

**Errors:**
- `"ivy_search requires a non-blank q. …"` → pass a non-blank `q`. A blank query searched nothing, and zero results would imply it did; `q` defaults to `""` only so that omitting it reaches this guard rather than a raw schema-validation error.
- `"limit must be at least 1 (got <n>); …"` → pass a positive `limit`
- `"The model corpus could not be read: the requirement graph is unavailable (still building, on retry cooldown, or failed). No search was performed -- this is not an empty result. …"` (outcome ERROR, reason `model_not_ready`) → retry shortly, or run `ivy_index` if the workspace is unindexed

**When to use:** Before writing a predicate, to find whether and where the model already states a requirement, by RFC wording, formula text or file:line.

---

## 4. RFC Lookup

### ivy_rfc
Retrieve, search, and analyze RFC documents.

| Field | Value |
|-------|-------|
| Parameters | mode ("get"\|"search"\|"section"), number (str, None), query (str, None), format (str, "full"), section (str, None), analyze (bool, True), limit (int, 10) |
| Returns (get) | { status, number, title, format, sections? }; with format="metadata": { status, number, title, format, record_fetched_at, metadata: { authors, date, status, obsoletes, updates } }, where record_fetched_at says when the record was fetched (ISO 8601, UTC) |
| Returns (search) | { status, query, count, results: [{ number, title, date, status, abstract }] } |
| Returns (section) | { status, rfc, section, title, text, normative_statements?, cross_references? } |
| Timeout | 30s |
| Tier | fast |
| Rendering | raw |
| Concurrency | local_only; no sidecar delegation |

**Errors:**
- `"RFC service not initialized."` → server startup failed; check `ivy_status(mode="health")`
- `"'number' is required for mode='get'."` → missing required parameter
- `"Failed to fetch RFC <N>"` → network error or invalid RFC number
- `ERROR environment_missing`, "RFC offline mode is on, so nothing is fetched from the network; …" → RFC offline mode is on (the plugin option `enable_rfc_offline` or `IVY_LSP_RFC_OFFLINE`) and the RFC is in neither the cache nor a local file, or the call was a search
- `"Section <s> not found in RFC <N>."` → section doesn't exist; use mode="get" with format="sections" to list

**When to use:** `mode="search"` to find RFCs, `mode="get"` for TOC/full text, `mode="section"` with `analyze=True` for normative MUST/SHOULD/MAY extraction with bracket-tag-compatible IDs.

---

## 5. Visualization

### ivy_visualize
Visualize Ivy model structure: dependency graphs, state machines, layers, and per-action summaries.

| Field | Value |
|-------|-------|
| Parameters | mode (Literal["dependencies", "state_machine", "layers", "summary", "requirements"], "dependencies"), relative_path (str, None), protocol (str, None), include_state_vars (bool, False), state_var_filter (str, None), group_by (Literal["file", "module"], "file"), max_items (int, 50), sort_by (Literal["name", "requirement_count"], None), limit (int, None), action_name (str, None), action_file (str, None), offset (int, 0) |
| Returns (dependencies) | { nodes: [{ id, label, type, file, line, requirementCount? }], edges: [{ source, target, type, label? }], truncated, total_nodes?, total_edges? } |
| Returns (state_machine) | { nodes: [{ id, label, type, file, line }], transitions: [{ source, target, action, guards }], truncated, total_nodes?, total_transitions? } |
| Returns (layers) | { layers: [{ file, module, actions, stateVars, requirements }], truncated?, total_layers? } |
| Returns (summary) | { rows: [{ actionName, qualifiedName, file, line, direction, beforeRequireCount, beforeEnsureCount, afterRequireCount, afterEnsureCount, assumeCount, assertCount, totalRequirements, stateVarsRead, stateVarsWritten, rfcTagsCovered, rfcCoverageCount }], totals: { actions, requirements, stateVars, rfcTagsCovered, rfcTagsTotal }, hasMore?, truncated?, total? } |
| Returns (requirements) | { actions: [{ actionName, qualifiedName, file, line, direction, monitors: { before, after, around, implement, direct }, stateVarsRead, stateVarsWritten, rfcTags, counts: { require, ensure, assume, assert, total } }], pagination: { total, offset, limit, hasMore }, modelReady } |
| Timeout | 60s |
| Tier | fast |
| Rendering | raw |
| Concurrency | needs_model=True |

Every mode's result also carries `mode`, `scopeInfo` { testFile, scoped } and the `outcome` envelope. `layers`, `summary` and `requirements` can also carry `truncated` and `totalCount` from the response-size cap described under **Caps and counters**.

**Entries.** In `dependencies`, a node's `type` is `"action"`, which carries `requirementCount`, or `"stateVar"`, added by `include_state_vars`. An edge's `type` is `"shared_state"` (action to action: the source writes a state variable the target reads, and `label` names it) or, with `include_state_vars`, `"writes"` (action to state variable) and `"reads"` (state variable to action). In `state_machine`, a node's `type` is `"state"` (a state variable some scoped action reads or writes) or `"invariant"` (a property that reads one). A transition runs from a variable the action reads to one it writes, and `guards` lists the formula text of the action's `require` and `assume` clauses. `state_var_filter` keeps only the state node whose name is exactly the filter, and the transitions on it; invariant nodes are not filtered. In `layers`, each entry is one group: grouping by file sets `file` and leaves `module` null, grouping by module does the reverse, `actions` and `stateVars` are names, and `requirements` is a count. In `summary`, `stateVarsRead` and `stateVarsWritten` are counts, and `rfcTagsCovered` lists the manifest ids the row's own action credits, by the rule under **Totals**, with `rfcCoverageCount` its length. In `requirements`, each monitor list holds entries `{ id, kind, mixin_kind, formulaText, line, file, bracketTags, stateVarsRead, nctClassification }`, where `formulaText` is cut at 200 characters and `stateVarsRead` is a list of names; the action's own `stateVarsRead` and `stateVarsWritten` hold `{ name, qualifiedName, file, line, isRelation }`. `direction` (`summary` and `requirements`) is `GENERATED`, `RECEIVED` or `INTERNAL` within the resolved test scope, and null when the view is unscoped.

**Scope.** `scopeInfo.scoped` is true only when a test scope resolved: from `relative_path` when it names a test entry point the requirement graph knows (its transitive include closure scopes the view), or, when `relative_path` is omitted, from the workspace's active scope. A `relative_path` that is not such a test entry point scopes nothing, and the view covers the whole model, narrowed only by `protocol`; read `scoped` before trusting a narrow-looking result. `protocol` keeps the actions whose file lies under `protocol-testing/<protocol>/`. In `layers`, scope and `protocol` narrow only the actions: every state variable in the model is still listed, so a scoped or protocol-filtered result also holds groups of state variables from files outside the scope, including other protocols' files. In `requirements`, `action_name` matches an action's name, qualified name or id, and `action_file` keeps the actions declared in that file, matched exactly, else by basename or path suffix. `action_file` filters by declaration site, whereas `relative_path` scopes by include closure. With `action_file` and no `relative_path`, the scope is derived from a test entry point that includes the file (an arbitrary one when several do), and `scopeInfo.testFile` names it.

**Caps and counters.** In `dependencies`, `state_machine` and `layers`, `max_items` defaults to 50, and 0 or less means unlimited. In `dependencies` and `state_machine`, `max_items` = N returns a ranked view: the N most-connected nodes, and only the pairs (`edges` or `transitions`) whose source and target are both kept, capped at N, so every returned edge or transition names returned nodes. So `mode="dependencies"` returns at most 50 edges by default, where it returned up to 500 before. A node's degree is the number of pairs in the full, uncapped list that touch it (a self-loop counts once; `writes` and `reads` edges count only with `include_state_vars`), ties break by id, and nodes that touch no pair, such as invariants or actions that share no state, come after every connected node, by type and then id. Every list has a fixed order that does not depend on the process or its hash seed: nodes in rank order, so a capped node list is a prefix of the uncapped one; pairs by source rank, then target rank, then an edge's `label` and `type` or a transition's `action`; and each transition's `guards` in source order (file, line, column). When several state variables link one writer–reader pair, the `shared_state` edge's `label` names the one with the lowest id. A list returned shorter than its full length, because the cap cut it or because pairs were dropped with a cut endpoint, reports that full length as `total_<list>` (`total_nodes`, `total_edges`, `total_transitions`), and `truncated` is true whenever any list is shorter; both modes always carry `truncated`. With no `maxItems` at all, the LSP request path an editor client such as vscode-ivy uses, every node is returned and pairs are cut at 500. In `layers`, layers are sorted by their file or module key and each layer's `actions` and `stateVars` by name; `max_items` caps the sorted layer list, and `truncated` and `total_layers` appear only when a layer was cut. `summary` and `requirements` take `limit`, or `max_items` when `limit` is unset and `max_items` is above 0. In `summary` the cap applies after `sort_by` (`name` sorts rows by `actionName`, `requirement_count` by `totalRequirements`, highest first): `hasMore` is present whenever a cap applied, and `truncated: true` with `total`, the full row count, only when rows were cut. In `requirements`, `offset` and `limit` page the actions, and `pagination` reports { total, offset, limit, hasMore }; with no cap at all, `limit` equals `total`. Separately, a result whose serialized size exceeds 2 MB is cut to fit. `dependencies` and `state_machine` return the largest ranked view that fits, lowering N from `max_items`, from the node count when there is no `maxItems`, or from the full view when unlimited; the result reports `total_<list>` and `truncated: true`, and no `totalCount`, and on the no-`maxItems` path it can hold more than 500 pairs. `layers`, `summary` and `requirements` have their main list (`layers`, `rows` or `actions`) cut to fit, with `truncated: true` and `totalCount`, that list's full length.

**Totals.** Every field of `summary`'s `totals` counts the scoped actions only, before `limit` and the size cap: `rfcTagsCovered` credits only the scoped actions' requirements, by exact tag (a `require true` witness does not credit), restricted to the scoped protocol's manifest ids, and `rfcTagsTotal` is that protocol's manifest size, so `rfcTagsCovered` can read lower than `ivy_coverage(mode="stats")`, which credits every annotation in scope, including requirements attached to no action. Each row's own `rfcTagsCovered` credits by the same rule (exact tag, the scoped protocol's manifest ids, a `require true` witness does not credit), from that row's own action's requirements only: an id the action witnesses only with `require true` is not on its row, even when another action checks it. Over the scoped set, before `limit` and the size cap, the union of the rows' `rfcTagsCovered` is exactly the set `totals.rfcTagsCovered` counts; the rows still do not sum to it, because an id two actions check counts once. Raw bracket tags, coarse or unresolved ones included, are read from `mode="requirements"`: each action's `rfcTags` and each monitor entry's `bracketTags`.

**Not-ready and failure shapes.** When the requirement graph is unavailable, `dependencies`, `state_machine` and `layers` return empty lists with `reason: "requirement_graph_not_available"` and a `hint`; `requirements` returns an empty `actions` list with `modelReady: false`; and `summary` returns empty `rows` and all-zero `totals` with **no marker at all**, so an all-zero summary does not prove an empty model. A handler that raises returns the same empty shape plus `error: "<Type>: <message>"`.

**Errors:**
- `"Unknown mode '<m>'. Valid modes: [...]"` → valid: dependencies, state_machine, layers, summary, requirements
- An unknown `sort_by` or `group_by` value is refused before the view runs, and the error names the argument → pass one of its valid values (`sort_by`: name, requirement_count; `group_by`: file, module)
- `"Model is still building"` → retry in 30s
- Empty nodes/rows/actions → the model has no actions in scope, or the index is not built; check that `relative_path` or `protocol` resolves correctly (read `scopeInfo`), and run `ivy_index` first if empty

**When to use:** `mode="dependencies"`/`"state_machine"`/`"layers"` to understand action chains, state relationships, and architecture before modifying behavior layers. `mode="summary"` to list per-action statistics. `mode="requirements"` to inspect before/after monitors for a specific action.

---

## 6. Quality and Patterns

### ivy_quality
Context-aware suggestions and quality gate validation.

| Field | Value |
|-------|-------|
| Parameters | mode (str, "suggestions"), relative_path (str, None), line (int, None), context (str, None), protocol (str, None), gate_level (str, "minimal"), max_items (int, 50) |
| Returns (suggestions) | { suggestions, total } |
| Returns (gate) | { protocol, gate_level, passed, checks_passed, checks_total, checks } |
| Timeout | 60s |
| Tier | slow |
| Rendering | hook |
| Concurrency | needs_model=True |

**Errors:**
- `"Unknown mode '<m>'"` → valid: suggestions, gate
- `"protocol is required for mode='gate'"` → pass protocol parameter
- `"Protocol directory not found: protocol-testing/<p>"` → protocol name doesn't match directory structure
- ERROR `no_files_matched` (`mode="gate"`): `message` and the outcome's `detail` are `"no .ivy file under root {root} matches protocol-testing/{protocol}/ (discovery returned {N} files)"`; when discovery was narrowed to the active workspace — the LSP sidecar route with an active workspace set and the resolver's layer map built; the standalone MCP route never applies that filter — the parentheses read `(discovery returned {N} files, filtered to the active workspace)` → the protocol directory exists (that check runs first), but no discovered `.ivy` file lies under the prefix `protocol-testing/<protocol>/`. It is never a computed result: a gate over zero files would pass every check vacuously, so no `checks` are returned. The message names the workspace root, the prefix and how many files discovery returned in all, but not the workspace's configured `include_paths`: when those are set, discovery walks only those paths under the root (on the standalone route always, on the sidecar route once its resolver exists), so without the suffix `{N}` counts only the `.ivy` files under those paths, `0` means none of them holds one, and a protocol directory outside them is refused here even though its files exist (with `{N}` possibly above `0`); with no `include_paths` set, `0` means discovery found no `.ivy` file under that root; with the suffix, `{N}` counts only the active workspace's files, so `0` means the active workspace holds none, and a protocol outside the active workspace is refused here even though its files exist.

**When to use:** `mode="gate"` as a pre-commit check; `mode="suggestions"` during spec authoring for improvement hints.

---

### ivy_patterns
Pattern detection, validation, comparison, scaffold completeness, and template scaffolding.

| Field | Value |
|-------|-------|
| Parameters (analyze/validate/compare/check) | protocol (str), mode (str, "analyze"), pattern (str, None), reference_protocol (str, None) |
| Parameters (scaffold) | protocol (str), mode="scaffold", pattern (str), wire_format (str, "binary"), role_type (str, "asymmetric"), variant_names (list[str], None), roles (list[str], None) |
| Returns (analyze) | { patterns, total_patterns, mode } |
| Returns (validate) | { patterns, issues, validation_summary } |
| Returns (compare) | { protocol_a, protocol_b, comparison } |
| Returns (check) | { completeness_score, layers_present, layers_missing, suggestions, has_manifest } |
| Returns (scaffold) | { source, pattern, file_suggestion } |
| Timeout | 60s |
| Tier | fast |
| Rendering | raw |
| Concurrency | standard |

**Errors:**
- `"Unknown mode '<m>'"` → valid: analyze, validate, compare, check, scaffold
- `"Protocol directory not found: protocol-testing/<p>"` → wrong protocol name
- ERROR `no_files_matched` (`mode="check"`): `message` and the outcome's `detail` are `"no .ivy file under root {root} matches protocol-testing/{protocol}/ (discovery returned {N} files)"`; when discovery was narrowed to the active workspace — the LSP sidecar route with an active workspace set and the resolver's layer map built; the standalone MCP route never applies that filter — the parentheses read `(discovery returned {N} files, filtered to the active workspace)` → the protocol directory exists (that check runs first), but no discovered `.ivy` file lies under the prefix `protocol-testing/<protocol>/`. It is never a computed result: no `completeness_score` is computed over zero files. The message names the workspace root, the prefix and how many files discovery returned in all, but not the workspace's configured `include_paths`: when those are set, discovery walks only those paths under the root (on the standalone route always, on the sidecar route once its resolver exists), so without the suffix `{N}` counts only the `.ivy` files under those paths, `0` means none of them holds one, and a protocol directory outside them is refused here even though its files exist (with `{N}` possibly above `0`); with no `include_paths` set, `0` means discovery found no `.ivy` file under that root; with the suffix, `{N}` counts only the active workspace's files, so `0` means the active workspace holds none, and a protocol outside the active workspace is refused here even though its files exist.
- `"reference_protocol required for compare mode"` → add reference_protocol parameter
- `"Unknown pattern"` (scaffold mode) → valid patterns: serdes, variants, monitors, shim, module, entity
- Template substitution failure (scaffold mode) → protocol name contains characters unsupported in Ivy identifiers

**When to use:**
- `mode="analyze"` — enumerate the patterns currently present in a protocol (variants, monitors, shims, modules, entities). Use during Phase 1 exploration to get a quick pattern inventory before deciding what to add or change.
- `mode="validate"` — check the patterns already present for structural issues (missing guards, incomplete variants, unpaired serdes). Complements `ivy_diagnostics(mode="structural")`: diagnostics sees syntax, validate sees pattern-level correctness.
- `mode="compare"` — port patterns from a reference protocol (set via `reference_protocol`) to the target.
- `mode="check"` — audit a new protocol scaffold against the pattern library for completeness.
- `mode="scaffold"` — bootstrap a new layer file with ready-to-edit Ivy source.

---

## 7. Propagation

### ivy_propagation
Consolidated type propagation analysis: variant/struct enumeration (mode="variants"), serializer/deserializer correlation (mode="serdes"), and change impact categorization (mode="impact").

| Field | Value |
|-------|-------|
| Parameters (variants) | mode="variants", type_name (str), protocol (str, None) |
| Parameters (serdes) | mode="serdes", type_name (str), protocol (str, None) |
| Parameters (impact) | mode="impact", type_name (str), change_type (str), protocol (str, None) |
| Returns (variants, struct) | { type_name, kind, file, line, fields: [{ name, type, is_array }] } |
| Returns (variants, variant) | { type_name, kind, file, line, members: [{ name, tag, wire_type, fields }] } |
| Returns (serdes) | { type_name, correlations: [{ serializer, deserializer, instance }] } |
| Returns (impact) | { type_name, change_type, auto_propagate, manual_review, unaffected } |
| Timeout | 60s |
| Tier | fast (variants/serdes) / slow (impact) |
| Rendering | raw |
| Concurrency | needs_model=True |

**Errors:**
- `"type '<n>' not found in <dir>"` (variants/impact) → wrong type name or protocol; check exact Ivy identifier; verify with `ivy_propagation(mode="variants")` first
- `"Model is still building"` → retry in 30s
- Empty `correlations` (serdes) → no SERDES instance found for type; may be a non-message type
- Empty `auto_propagate` (impact, except type_def) → SERDES instance not found; check pattern library

**When to use:** `mode="variants"` as the first step in change-impact analysis — inspect type structure before adding a field or variant. `mode="serdes"` to locate serializer/deserializer files to update after adding a variant or field. `mode="impact"` before any type modification — get the full propagation map so no files are missed.

---

## 8. Workspace and State

### ivy_workspace
Manage the active Ivy protocol workspace scope.

| Field | Value |
|-------|-------|
| Parameters | action (str: set/get/list/clear), group (str, None), relative_path (str, None), roles (str, None) |
| Returns (set) | { status, active_group, active_layers, granularity, files_in_scope } |
| Returns (get) | { status, active_group, active_layers, active_tests, granularity, set_by } |
| Returns (list) | { status, active_group, available_groups } |
| Returns (clear) | { status, active_group, active_layers } |
| Timeout | 10s |
| Tier | instant |
| Rendering | raw |
| Concurrency | local_only |

**Errors:**
- `"Unknown action '<a>'"` → valid: set, get, list, clear
- `"action='set' requires a 'target' parameter"` → add target
- `"Unknown workspace group '<g>'"` → use `action="list"` to see available groups

**When to use:** Scope verification and coverage tools to a specific protocol to prevent cross-protocol collisions.

---

### ivy_workflow_state
Manage workflow state files for multi-session tracking.

| Field | Value |
|-------|-------|
| Parameters | action (Literal: set/get/clear/get_build/set_build/append_journal/get_journal/record), act (Literal, None — `record` only: open_ticket/claim/release/close/note/amend_ticket/defer/open_effort/close_effort/set_goal/amend_effort), workflow (str, None), phase (str, None), protocol (str, None), state (str/dict, None), event_type (str, None), last_n (int, 20), outcome (str, None — `clear` only: `completed` or `abandoned` from a skill; `expired` / `superseded` are hook- and engine-computed; omitted → `unspecified` with a warning), detail (str, None — `clear` only: free text riding beside the outcome, truncated at 500) |
| Returns (set) | { success, protocol_dir, started, phase_transition, journal_event_ids, warnings? } |
| Returns (get) | { success, active, protocol_dir, workflow, phase, started?, last_activity? } |
| Returns (clear) | { success, protocol_dir, ended, journal_event_ids, warnings? } |
| Returns (get_build) | { success, has_build, state, protocol_dir } |
| Returns (set_build) | { success, protocol_dir } |
| Returns (append_journal) | { success, protocol_dir, ts, event_id, journal_event_ids, journal_size, rotated, warnings? } |
| Returns (get_journal) | { success, entries, count, total, protocol_dir } |
| Returns (record) | { success, protocol_dir, act, record_id, ticket_id?, at, journal_event_ids, warnings? } |
| Timeout | 10s |
| Tier | instant |
| Rendering | raw |
| Concurrency | local_only |

Responses carry only novel information: no action echoes its inputs back. Every failure is `{ success: false, message }`.

- **`set`** starts or updates the workflow in `protocol`'s home. `phase_transition` is `{ from, to }` when the phase changed and null otherwise, and `journal_event_ids` names the `phase_transition` row when one was written. It never names the `superseded` row: a `set` naming a different workflow over a live flag first ends the old one with a `workflow_ended` row of outcome `superseded`, and that row is left out because it ended a workflow that may be a peer's. `warnings` is present when the phase transition found the journal unreadable and quarantined it, or when `workflow` is not one of the six canonical names (`build`, `refine`, `experiment`, `review`, `triage`, `meta`). Such a name is written anyway, but PROJECT.md renders it as `mode: idle`, so warm-resume will not offer to resume it.
- **`get`** spreads the flag file's own keys (`workflow`, `phase`, `started`, `last_activity`) into the result; with no flag, `active` is false and `workflow` and `phase` are null.
- **`clear`**: `ended` is whether a `workflow_ended` event was written (false when no workflow was active), and `journal_event_ids` names that row when one was written, for the plugin's stamp hook. `warnings` is present when no `outcome` was given (the event is written with outcome `unspecified`) or the journal was quarantined.
- **`append_journal`**: `event_id` is the row just written, and `journal_event_ids` is the same id as a one-element list. Every journal row is written with `session_id` null, and the plugin's PostToolUse hook `record/journal-stamp.py` stamps the rows these ids name. `journal_size` is the row count after the write (after rotation, when it ran); `rotated` is true when the journal passed 200 rows and its oldest half was archived. `warnings` is present when the payload is missing a required field for a known `event_type`; when it carries a key outside that type's closed required/optional set, a check skipped for the four open-payload types in `_OPEN_PAYLOAD_TYPES` (`progress`, `gate_verdict`, `decision`, `error`); when a value is outside its closed vocabulary (`_EVENT_VALUE_ENUMS`; written as given); when a path-shaped field such as `gate_dispatched.artifact` holds a newline or more than its `_FIELD_SHAPES` cap (written as null); when an unreadable journal was quarantined; or when rotation was skipped because the archive is unreadable. The row is written in every one of those cases. A capped free-text field (`workflow_ended.detail`, `gate_dispatched.observed_action`, 500 characters each) is truncated with a visible marker, without a warning.
- **`get_journal`** returns the last `last_n` entries (`count` of them) out of `total`. When the journal exists but cannot be parsed, it returns `{ success: false, message }` and leaves the bytes in place for the next write to quarantine: a read never quarantines.
- **`record`** runs one `act` on the home's lifecycle record: its tickets (`<home>/.panther-ivy/tickets/t-<12 hex>.yaml`) and efforts (`efforts/e-<12 hex>.yaml`). The act's fields go in `state`: `ticket_id` or `effort_id` for an existing record, `by` (`session`, the default, or `user`), and for the user's act `record_id`, the question record holding the user's answer — a user's act without it is refused. `open_ticket` takes `kind` (`question`/`research`/`work`), `text`, optional `effort` and `blockers` (`[{home, id}]`), and `deferred` for the user only; `claim` is refused on a ticket already claimed, closed, or with a blocker not closed (a blocker in another home is read; one that cannot be read counts as open); `release` needs a `note`; `close` takes `word` (`done`/`out of scope`/`abandoned`), optional `detail` and `cites` (determination ids or findings paths), and a done close of a question or research ticket must cite; `note` takes `text`; `amend_ticket` takes `text` and/or `blockers`, keeping what it replaced in the ticket's history; `defer` is the user's, on a work ticket. `open_effort`, `close_effort` (refused while a ticket of the effort is open) and `set_goal` are the user's; `amend_effort` takes `fog` and/or `note`. Every write holds the home's record lock. A ticket's open, claim, release and close each append a `ticket_*` row inside that hold, named in `journal_event_ids`; an effort's acts and a ticket's notes, amendments and deferral write none. The claim's session and a session's note or history author are written null for the PostToolUse stamp to fill; `at` is the act's timestamp, which each of those fields carries, so the stamp fills only this act's. `ticket_id` is present on a ticket act. A row that fails to write is named in `warnings` and does not undo the act. The engine does not know its caller, so refusing an act on a ticket another session has claimed is the plugin's hook's job, not the engine's.
- **`get`, `get_build` and `get_journal`** return a smaller dict, with a `message` and no `protocol_dir`, when no protocol directory resolves (no `protocol` and no active workspace, or a `protocol` that names no directory, or no `protocol-testing/` at all: reads do not refuse a misspelled name, so this shape after a typo does not mean no workflow is active): `{ success, active: false, workflow: null, phase: null, message }`, `{ success, has_build: false, state: null, message }` and `{ success, entries: [], message }` respectively.

**Quarantine.** A write that finds the journal unreadable moves it to a sibling `.corrupt-<UTC stamp>` file, starts a fresh journal, and says so in `warnings`; recover the old one by hand.

**Homes (`protocol`).** A workflow's flag and journal live in its home: `protocol-testing/<protocol>/.panther-ivy/` for a protocol name (e.g. `bgp`), or `protocol-testing/.panther-ivy/` for the reserved name `plugin`, used for plugin-maintenance work. A journal row is filed in the home of the workflow it belongs to, never by the workspace setting, so every write names `protocol` and is refused without it, while the reads fall back to the active workspace as a scope.

**Errors:**
- `"Unknown action '<a>'"` → valid: set, get, clear, get_build, set_build, append_journal, get_journal, record
- `"action='set' requires 'workflow' parameter"` → add workflow
- `"<act> refused: <reason>"` → a `record` act the engine refused before writing anything; the reason names what to change
- `"This write requires 'protocol': …"` → every write (`set`, `clear`, `set_build`, `append_journal`, `record`) names the workflow's protocol, or `plugin` for the plugin home; the active workspace is a fallback for reads only (journal map ticket 16)
- `"protocol '<p>' names no directory under protocol-testing/ …"` → check the spelling; a name is never corrected or guessed at
- `"no protocol-testing/ directory under the workspace root (<root>) …"` → the server's workspace root has no `protocol-testing/` at all, so no name (the reserved `plugin` included) can resolve; check `IVY_WORKSPACE_ROOT` / the detected root before blaming the name
- `"Invalid event_type '<t>'"` → valid: the `_VALID_EVENT_TYPES` registry (table below); `context_switch` was retired on 2026-09-21

**When to use:** Read on every turn to know current workflow phase; write when transitioning phases in multi-session workflows.

**Journal event types (action="append_journal"):** validated against `_VALID_EVENT_TYPES` in both `hooks/scripts/lib/workflow_state/context.py` and `ivy_lsp/mcp/tools/workflow_state.py`. Unknown types are rejected; a closed-vocabulary field (`_EVENT_VALUE_ENUMS`) carrying an out-of-set value is warned and still written.

| Event type | Written by | Payload fields |
|------------|------------|----------------|
| `session_start` | workflow skills on entry | `resumed_from` |
| `turn_end` | `record/turn-end.py` (Stop) on every turn end while a workflow is active — named `session_end` until 2026-09-21; old rows are read back as `turn_end` by `action="get_journal"` | `reason` (closed: `clean_stop`/`stale_workflow`), `clean`, `phase_at_exit` |
| `decision` | workflow skills and user-confirmed choices | `summary`, arbitrary decision-specific keys |
| `phase_transition` | workflow skills at phase boundaries | `from`, `to` |
| `progress` | workflow skills during long-running steps | `detail` |
| `error` | `record/workflow-error.py` hook and workflow skills | `detail`, `implication`, `summary` |
| `workflow_ended` | **`action="clear"` itself**, never `append_journal` — the engine tool and the hook library's `clear_active_workflow` both write it before unlinking the flag | `outcome` (closed: `completed`/`abandoned`/`expired`/`superseded`/`unspecified`), `workflow`, `last_phase`, `idle_for_s`, `detail` |
| `gate_dispatched` | gate-trigger hooks (`posttooluse/gates/run-gate.py --id g2\|g3\|g5` via `posttooluse/gates/gate_handlers.py`, `record/workflow-error.py` for G4) | `gate`, `trigger`, `artifact`, `layer`, `methodology` |
| `gate_verdict` | orchestrator after critic fan-out | `gate` ("g0".."g5"), `verdict`, `vote`, `patterns`, `cycle`, `tier`, `duration_s` |
| `plan_approved` | the orchestrator's Plan-Author Branch on ExitPlanMode | `workflow` (caller), `phase_before_plan`, `plan_file`, `supersedes` |
| `ticket_opened` / `ticket_claimed` / `ticket_released` / `ticket_closed` | **`action="record"`**, inside the record lock, after the ticket file it records | `ticket_id`, `home`; opened: `kind`, `effort_id`, `by`; released: `by`, `holder_session_id`; closed: `word`, `by`, `cites`; `record_id` on a `by: user` row |
| `knowledge_captured` | knowledge-capture skill after a capture cycle | `source`, `status` (`approved`/`user_declined`/`deferred`), `references_plan_approved_ts` |

Detailed payload shapes for `gate_verdict` (calibrated `SOUND` / `UNSOUND` / `ABSTAIN` semantics, required and optional fields) live in `.claude/rules/gate-verdicts.md`, which is a **maintainer reference and does not auto-load** on skill activation — a `paths:` glob fires on a Read of a matching file, never on `Skill()`. Each gate's routing is inlined in the hook that dispatches it; that file's own `<purpose>` block lists which hook carries which gate. `plan_approved` is consumed by the orchestrator's Phase 1.5 in `skills/ivy/SKILL.md` (the orchestrator absorbed the navigate role; the legacy `workflow-navigate` skill no longer exists).

---

### ivy_index
Build or check the offline `.ivy-index/` for a protocol.

| Field | Value |
|-------|-------|
| Parameters | protocol (str, "all"), fast (bool, False), status (bool, False), force (bool, False) |
| Returns | { summaries } or { status_reports } |
| Timeout | 300s |
| Tier | blocking |
| Rendering | raw |
| Concurrency | standard; invalidates model caches and refreshes staging on completion |

**Errors:**
- `"Index builder not available: <exc>"` → import error; ivy-lsp install incomplete
- Protocol not found → check `protocol-testing/<protocol>/` directory exists
- Stale staging after build → automatic; if tools still see old files, restart the MCP server
- `status: "refused_tier_downgrade"` → `fast=True` would have replaced a full-parse (`ast`) index with a lexer one. **Nothing was written.** Re-run without `fast`; do not reach for the downgrade override to get past it.

**When to use:** After adding or renaming `.ivy` files; required before `ivy_coverage` and `ivy_visualize(mode="summary")` can see new content.

`force=True` re-extracts every file, ignoring the per-file cache. Use it to repair an index whose entries are *wrong* rather than *stale*: the cache is keyed on file content, so an entry that went wrong for any other reason — a parser fix, a tier change, a bug in extraction — is never invalidated by editing nothing. A plain re-run will report `skipped_fresh` and change nothing.

---

### ivy_iut_test
Run an Ivy test against a real IUT via PANTHER's experiment pipeline.

| Field | Value |
|-------|-------|
| Parameters | protocol (str), test_name (str), iut_name (str), version (str, ""), timeout (int, 120), extra_params (dict, None), config_path (str, None) |
| Returns | { verdict, test_name, iut_name, protocol, test_stdout, test_stderr, iut_logs, duration_seconds, output_dir, experiment_summary, preserved_output } — the three texts keep only their tails; `preserved_output` names the whole run (see `ivy_verify`) |
| Timeout | 360s |
| Tier | blocking |
| Rendering | raw |
| Concurrency | standard; requires Docker |

**Errors:**
- `"panther CLI not found"` → `.venv/bin/panther` not found in ancestor dirs; activate venv first
- `"Protocol '<p>' not found at <dir>"` → wrong protocol name or plugin not installed
- `"IUT plugin '<n>' not found at <dir>"` → wrong iut_name; check `panther plugins list`
- `"Config error: <exc>"` → config_path file is invalid YAML or missing tests section
- `verdict == "timeout"` → increase timeout param; IUT may be slow to start
- ERROR `ivy_install_mismatch` (`isError: true`), only when `ivy_install.refuse_on_mismatch` is on (env `IVY_LSP_REFUSE_ON_MISMATCH`, or the `ivy_install:` map in `.ivy-lsp.yaml`; default off): `message` is `"Ivy install mismatch in the {process} process: ivy.ivy_check loads from {origin}, which is not under the canonical root {canonical_root}"` and the result carries an `ivy_install` payload → the process answering the call imports Ivy from outside the canonical root. Fix the launcher or venv, not the model.
- With `refuse_on_mismatch` off, the run goes ahead and the result's `warnings` carries `"ivy_install_mismatch: Ivy install mismatch in the {process} process: ivy.ivy_check loads from {origin}, which is not under the canonical root {canonical_root}"`.

**When to use:** Final integration test after `ivy_compile` succeeds; requires a running Docker environment.

---

## Quick Tool Reference (summary)

| MCP Tool | Purpose | When to Use | Mode |
|----------|---------|-------------|------|
| `ivy_verify` | Formal verification | After writing / modifying specs | FAST + DEEP |
| `ivy_assumptions` | Axiom/trust audit — `mode="list"` introspects, `mode="audit"` renders a `trusted` verdict | After a PASS you intend to act on; before an IUT run | FAST + DEEP |
| `ivy_compile` | Compile to test binary | Before `ivy_verify` in a refine run, and before `ivy_iut_test` | FAST + DEEP |
| `ivy_model_info` | Show model structure | Understanding a spec file | FAST |
| `ivy_diagnostics` | Structural (`mode="structural"`), full 5-layer (`mode="full"`), dashboard (`mode="dashboard"`), or cross-workspace collisions (`mode="collisions"`) | Before full verification / deep analysis / Phase 4 reporting / include-graph triage | FAST + DEEP |
| `ivy_analysis` | Include dependencies (`mode="includes"`) or workspace scope (`mode="scope"`) | Phase 1 exploration / workspace management | FAST + DEEP |
| `ivy_status` | Capabilities (`mode="capabilities"`) or health (`mode="health"`) | Pre-flight check / diagnostics | FAST |
| `ivy_coverage` | Requirement coverage stats | Phase 1 + Phase 5 | DEEP |
| `ivy_search` | Substring search over the model's predicates (RFC text, formula, file:line) | Search before writing a predicate | FAST |
| `ivy_extract_requirements` | Extract RFC requirements | Phase 2 planning | DEEP |
| `ivy_visualize` | Dependencies / state machine / layers / summary / requirements | Understanding architecture, quick overview | FAST |
| `ivy_patterns` | Detect formal patterns; `mode="scaffold"` generates from template | Pattern analysis, scaffolding new specs | FAST |
| `ivy_quality` | Quality score | Phase 4 verification | DEEP |
| `ivy_index` | Index protocol files into workspace | Workspace initialization | FAST |
| `ivy_manifest` | Show / generate protocol manifest | Protocol inventory | FAST |
| `ivy_propagation` | Type propagation — variants, serdes correlation, change impact | Type analysis, ser/des analysis, change analysis | FAST + DEEP |
| `ivy_rfc` | RFC lookup, search, and normative analysis (`mode=get/search/section`) | RFC operations during spec authoring | FAST |
| `ivy_workspace` | Activate, inspect, clear protocol workspace scoping (`action=set/get/list/clear`) | Workspace management and cross-protocol isolation | FAST |
| `ivy_workflow_state` | Read / append the active-workflow flag and per-workflow journal | Workflow phase transitions, journal writes | FAST |
| `ivy_iut_test` | Execute a compiled test binary against a real IUT via PANTHER | End-to-end IUT runs during verify workflow | DEEP |

## Mode Mapping

**FAST mode tools** — safe for single-operation calls (`ivy_verify`, `ivy_model_info`):
`ivy_verify`, `ivy_compile`, `ivy_model_info`, `ivy_diagnostics(mode="structural")`, `ivy_status`, `ivy_visualize`, `ivy_patterns`, `ivy_rfc`.

**DEEP mode tools** — used during orchestrated workflows (build, verify, review):
`ivy_diagnostics` (full analysis), `ivy_analysis(mode="includes")` (Phase 1), `ivy_coverage` (Phase 1 + 5), `ivy_extract_requirements` (Phase 2), `ivy_quality` (Phase 4).

All FAST tools are also available in DEEP mode.

## Coverage Tool Scoping

> **Workspace**: For accurate scoping, first activate the workspace with `/set-workspace <protocol>`. All tool paths are workspace-relative.

`ivy_coverage` takes **one** path parameter, `relative_path`, and resolves it by
what the path turns out to be:

| What you pass as `relative_path` | Scoping Semantics | Use When |
|---|---|---|
| A directory | Directory-prefix filtering | Browsing a subdirectory |
| A test entry point the requirement graph knows | Endpoint-mirror scoping (transitive include closure) | NCT-aligned per-endpoint coverage |
| Any other file | That one file | Checking a single stack file |

`protocol` filters by `protocol-testing/{protocol}/` and composes with any of
the three; it is inferred from `relative_path` when you omit it. `scope` takes a
*named* test scope from the workspace context and resolves to that scope's test
file, so it is another way to reach the include-closure row.

**Recommendation**: point `relative_path` at a test entry point for accurate
NCT-aligned results.

> This used to be two parameters, `relative_path` and `test_file`, documented as
> `test_file` winning when both were set. That rule held for only two of the four
> modes — `gaps` dropped `relative_path` and `diff` dropped `test_file`, both
> without saying so. One parameter cannot have a precedence bug.
