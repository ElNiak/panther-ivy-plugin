# Timing and Concurrency Reference

Source of truth: `_TOOL_METADATA` in `ivy_lsp/mcp/tools/__init__.py` and
`TOOL_TIMEOUTS` in `ivy_lsp/mcp/tool_budgets.py`. Concurrency defaults in
`ivy_lsp/infra/config.py`.

---

## Section 1: Performance Tiers

Tier is the `tier` field in `_TOOL_METADATA`. Use it to decide whether a tool
is safe to call inline or should be deferred to a background/end-of-iteration
step.

| Tier | Typical Range | Tools |
|------|--------------|-------|
| **instant** | < 1 s | `ivy_status` (modes: capabilities/health/progress; `mode="progress"` with a held host may spend up to its 10 s budget, less a 1 s reserve, on the host fetch), `ivy_workspace`, `ivy_workflow_state` |
| **fast** | 1 – 30 s | `ivy_model_info`, `ivy_diagnostics`, `ivy_extract_requirements`, `ivy_manifest`, `ivy_visualize` (views: dependencies/state_machine/layers/requirements), `ivy_patterns` (modes: analyze/validate/compare/check/scaffold), `ivy_analysis(mode="scope")`, `ivy_propagation(mode="variants")`, `ivy_propagation(mode="serdes")`, `ivy_rfc`, `ivy_search`, `ivy_readback` |
| **slow** | 30 s – 2 min | `ivy_analysis(mode="includes")`, `ivy_coverage`, `ivy_assumptions`, `ivy_quality`, `ivy_diagnostics(mode="full")`, `ivy_diagnostics(mode="dashboard")`, `ivy_visualize(mode="summary")`, `ivy_propagation(mode="impact")` |
| **blocking** | 2 – 15 min | `ivy_verify`, `ivy_compile`, `ivy_index`, `ivy_iut_test` |

**Notes**

- For a fast, slow or blocking tool the range is that of its long waits, and one
  mode can have a tier of its own. Most calls are quicker, so a slow tier is no
  reason to leave out a call you need.
- An instant tool answers within a second in about 19 of 20 calls. Single calls
  have taken several seconds, the longest 17 s.
- Two modes are slow for a few long calls, read from the engine's own records of
  5 to 27 October 2026. `ivy_diagnostics(mode="full")`: 10 calls, half of them
  within 0.04 s, the longest 39 s. `ivy_visualize(mode="summary")`: 12 calls, half
  of them within 0.09 s, the longest three 17 s, 46 s and one that its 60 s budget
  ended.
- `ivy_diagnostics` answers sooner when the semantic model is warm; it falls
  back to structural analysis immediately without the model.
- `ivy_coverage` is slow on first call, fast on subsequent calls once
  `ivy_verify` has warmed the model. On a Language Server a fast coverage
  reply can still be INCOMPLETE while its scope's files are being analysed:
  read its `analysed`.
- `ivy_assumptions` compiles the file, so on a large model it can take as long as
  `ivy_compile`.
- `ivy_index(action="status")` reads the stored index and builds nothing, so it is
  fast; `ivy_index(action="stop")` waits at most about 10 s for the files that
  were begun.
- `ivy_extract_requirements` reads a text in under a second; given an
  `rfc_source`, the fetch adds its own time.
- `ivy_rfc` is fast when the RFC is cached locally; a cold fetch may add a few seconds.

---

## Section 2: Timeout Table

All timeouts are in seconds. The `safe_tool` decorator enforces them via
`asyncio.wait_for`.

**Override resolution order:**
1. Per-tool env var `IVY_LSP_TOOL_TIMEOUT_<TOOL_NAME_UPPER>` (unscaled, explicit value wins).
2. Base timeout (a `tool_timeouts` row in `.ivy-lsp.yaml`, else `TOOL_TIMEOUTS` in the
   engine's `mcp/tool_budgets.py`) × the tool budget scale (default 1.0).

**Global scale:** one number multiplies the base timeout of every tool that does
not have a per-tool env var override. A user sets it with the plugin option
`tool_timeout_scale` (from 1 to 10), or with the `tool_timeout_scale` key in
`.ivy-lsp.yaml`, which decides only while the option is at its default, 1. The
engine reads it as `IVY_LSP_TOOL_TIMEOUT_SCALE`, which, when set in Claude Code's
own environment, decides before both. A change applies at each server's next
start: a variable set in a Bash command never reaches a running server. Minimum
effective timeout is always 1 s.

**Semaphore wait:** the `safe_tool` decorator times out waiting for the
concurrency slot at `timeout × 0.5`. If all slots are busy longer than that,
the call returns immediately with a queue-timeout error rather than waiting
forever.

| Tool | Base Timeout (s) | Per-Tool Override Env Var |
|------|-----------------|--------------------------|
| `ivy_verify` | 900 | `IVY_LSP_TOOL_TIMEOUT_IVY_VERIFY` |
| `ivy_compile` | `compile_timeout` + 60 (360 at the default 300) | `IVY_LSP_TOOL_TIMEOUT_IVY_COMPILE` |
| `ivy_assumptions` | `compile_timeout` + 60 (360 at the default 300) | `IVY_LSP_TOOL_TIMEOUT_IVY_ASSUMPTIONS` |
| `ivy_index` | 300 | `IVY_LSP_TOOL_TIMEOUT_IVY_INDEX` |
| `ivy_iut_test` | 360 | `IVY_LSP_TOOL_TIMEOUT_IVY_IUT_TEST` |
| `ivy_diagnostics` | 120 | `IVY_LSP_TOOL_TIMEOUT_IVY_DIAGNOSTICS` |
| `ivy_coverage` | 120 | `IVY_LSP_TOOL_TIMEOUT_IVY_COVERAGE` |
| `ivy_search` | 120 | `IVY_LSP_TOOL_TIMEOUT_IVY_SEARCH` |
| `ivy_propagation` | 60 | `IVY_LSP_TOOL_TIMEOUT_IVY_PROPAGATION` |
| `ivy_model_info` | 60 | `IVY_LSP_TOOL_TIMEOUT_IVY_MODEL_INFO` |
| `ivy_analysis` | 60 | `IVY_LSP_TOOL_TIMEOUT_IVY_ANALYSIS` |
| `ivy_manifest` | 60 | `IVY_LSP_TOOL_TIMEOUT_IVY_MANIFEST` |
| `ivy_visualize` | 60 | `IVY_LSP_TOOL_TIMEOUT_IVY_VISUALIZE` |
| `ivy_patterns` | 60 | `IVY_LSP_TOOL_TIMEOUT_IVY_PATTERNS` |
| `ivy_quality` | 60 | `IVY_LSP_TOOL_TIMEOUT_IVY_QUALITY` |
| `ivy_extract_requirements` | 30 | `IVY_LSP_TOOL_TIMEOUT_IVY_EXTRACT_REQUIREMENTS` |
| `ivy_rfc` | 30 | `IVY_LSP_TOOL_TIMEOUT_IVY_RFC` |
| `ivy_readback` | 30 | `IVY_LSP_TOOL_TIMEOUT_IVY_READBACK` |
| `ivy_status` | 10 | `IVY_LSP_TOOL_TIMEOUT_IVY_STATUS` |
| `ivy_workspace` | 10 | `IVY_LSP_TOOL_TIMEOUT_IVY_WORKSPACE` |
| `ivy_workflow_state` | 10 | `IVY_LSP_TOOL_TIMEOUT_IVY_WORKFLOW_STATE` |

Tools not listed in `TOOL_TIMEOUTS` fall back to the module default of 60 s.

---

## Section 3: Concurrency Model

### Tool-call semaphore

Each event loop of a server process has one `asyncio.Semaphore` for its tool
calls, made on the first call. Its limit is `max_concurrent_tools` (default
**4**, env var `IVY_LSP_MAX_CONCURRENT_TOOLS`, minimum 1); after a change of the
limit the next call makes a new one. All tool handlers that run in that loop
share it, except `ivy_status` and `ivy_index(action="stop")`, which take no slot:
a stop answers while every slot is busy. Ivy's command-line runs have a second
semaphore with the same limit, so a call that holds a slot can always start its
run once a run's slot is free.

Every other tool call wrapped by `@safe_tool` must acquire this semaphore before
executing. If the semaphore is not available within `timeout × 0.5` seconds,
the call returns a queue-timeout error immediately.

### Compilation semaphore

Compilation workers are separate from the tool semaphore. The number of
concurrent compile jobs is `compile_workers` (default **2**, env var
`IVY_LSP_COMPILE_WORKERS`, minimum 1). This controls how many `ivyc`
processes can run in parallel during bulk analysis and `ivy_compile` calls.

The tool semaphore and compilation semaphore are independent. A single
`ivy_compile` call holds one tool-semaphore slot while also consuming one
compile-worker slot internally.

### Model-dependency wait behavior

No tool is checked for model readiness before it acquires the semaphore. A tool
that reads the semantic model or the requirement graph asks for it in its own
handler and answers there:

- A tool that needs the semantic model and finds it not built, or its build
  queued behind the stored-index load, requests the build and waits for it at
  most 5 s (`STORED_INDEX_LOAD_WAIT_SECONDS`), during the stored-index load and
  after it. A build that lands inside the 5 s is answered in that same call;
  otherwise the call answers not ready while the build runs on. For
  `ivy_coverage` the not-ready answer is INCOMPLETE `still_computing`. A model
  whose build failed transiently and whose cooldown has passed is requested and
  waited for in the same way, by the next call that reads it.
- `ivy_coverage` that finds the model build already running, or queued behind
  another build, answers INCOMPLETE `still_computing` at once, without waiting.
  A failed build inside its cooldown, or a permanent failure, is answered at
  once as well.
- On a Language Server, a model that is built is still filling: it starts
  empty and adds one analysed file at a time (an open, a change, a save, the
  background bulk pass, the deep index on a test entry point, or a stored
  index that vouches for the file). Until every workspace file of its scope is
  analysed, typically until the bulk pass ends, `ivy_coverage` answers
  INCOMPLETE `still_computing` with its counts kept and `analysed.files <
  analysed.of`, `diff` compares nothing, and `stats` stores no baseline. A
  file still unanalysed once no pass is running is analysed when it is
  opened, or at the server's next start if a pass there reaches it. No pass
  reaches it while the server's analysis pass is turned off
  (`IVY_LSP_BULK_ANALYSIS=0`), when it lies outside the active workspace and
  the files its tests include, or, until it changes, when it failed its
  analysis; the reply's warning says which case applies. The stdio MCP
  process builds its model whole and has no such window.
- `ivy_diagnostics`'s semantic layer waits up to 5 s for the model, then reports
  a `layer_errors` entry and returns the other layers' diagnostics. On a
  Language Server it also reports a `layer_errors` entry, and skips the
  orphaned-tag check, for a workspace file the server has not analysed yet.
- Every tool that reads the requirement graph (`ivy_search`, `ivy_analysis`,
  `ivy_model_info` without an isolate, `ivy_diagnostics`' coverage layer,
  `ivy_coverage`'s extraction tiers and scope reading, `ivy_visualize`,
  `ivy_quality` and `ivy_coverage`'s gaps) reads the graph's build status
  first, as the model's readers do. A graph that is not built, whose build is
  queued behind the stored-index load, or whose transient failure is past its
  cooldown is requested, and the call waits at most 5 s for the build it
  starts. A graph build already running, or queued behind another build, is
  answered at once, without waiting, as the model's readers answer it; so is a
  failure inside its cooldown or a permanent one. The not-ready answer has the
  model path's two reasons: INCOMPLETE `still_computing` while the graph is not
  built, queued or building, ERROR `model_not_ready` when its build failed or
  no graph is held. `ivy_visualize` answers so in every mode, over its empty
  lists. `ivy_quality`'s suggestions and `ivy_coverage`'s gaps read the graph
  this way too, and keep their own not-ready shapes. An `ivy_visualize` call that
  names a file also answers INCOMPLETE `still_computing` while a Language
  Server's deep index runs, because the test scopes are built when it ends.
- No build is cancelled: it runs on past the answer. The MCP server's start-up
  pre-warm is not bounded and still waits for its builds. On a Language
  Server's sidecar route the model and the graph are the Language Server's own,
  so those calls answer at once. The graph's status there reads `building`
  while the server initialises, so a graph reader answers INCOMPLETE
  `still_computing` at once rather than read the empty or partial graph; once
  initialisation has ended it reads `ready`, and the readers answer at once
  with the server's graph, or a permanent failure (`the Language Server has no
  workspace indexer`) when it ended with no indexer.

See each tool's entry in tool-catalog.md and error-reference.md §1.

### Local-only tools

Tools with `local_only: True` skip sidecar delegation and execute in the MCP
server process directly: `ivy_status` (modes: capabilities/health/progress),
`ivy_workspace`, `ivy_workflow_state`, `ivy_rfc`, `ivy_readback` and
`ivy_assumptions`. The first five are instant or fast; `ivy_assumptions` compiles the file in a
subprocess, so it takes as long as a compile, unless the compile cache
answers it (the file and everything it includes unchanged since an earlier
compile, within `compile_cache_ttl`), in which case it returns at once.

### User-supplied timeout extension

If a caller passes an explicit `timeout` parameter, `safe_tool` uses
`max(base_timeout, user_timeout + 30)` as the effective deadline. A `timeout`
above the tool's budget, or one of 0 or less, is refused before the call runs
(ERROR `invalid_argument`), so the deadline is at most 30 s past the budget. To
go higher, raise the budget (Override resolution order, above).

---

## Section 4: Sequencing Rules

1. **Prefer structural diagnostics during iteration.** `ivy_diagnostics` with
   `mode='structural'` returns immediately without the semantic model. Reserve
   `ivy_verify` for end-of-iteration or when a full counterexample is needed.

2. **Never put blocking tools in retry loops.** `ivy_verify`, `ivy_compile`,
   `ivy_index`, and `ivy_iut_test` each hold a concurrency slot for 2–15
   minutes. Retrying them in a tight loop starves all other tools and triggers
   queue-timeout errors on subsequent calls.

   An `ivy_index` build outlives its call. When the budget is nearly used up, the
   call answers INCOMPLETE `still_computing` and the build goes on without a
   slot, as the job `index:<protocol>` or `index:all`. Do not build again: look at
   `ivy_status(mode="progress")`, and end the build with
   `ivy_index(protocol="<protocol>", action="stop")` when it is not wanted. A
   second call for a protocol that is being built joins that build. Only a stop,
   the cancel of the call that started the build, or the end of its server ends
   it; a finished protocol then keeps its new index, and any other the index it had.
   At its end the MCP process first finishes an index it is writing. A Language Server
   does not, and a signal ends either at once: a write that is cut keeps the index
   from before, or leaves none, and the next build makes it again. A Language Server
   can be shared: a stop without a protocol can end a build that another session
   started there.

3. **Model is warm after `ivy_verify`.** Once `ivy_verify` completes
   successfully, `ivy_coverage`, `ivy_visualize` (including mode="summary"),
   and `ivy_analysis` will complete in their fast range (seconds) rather than
   their slow range (30+ s) because the semantic model is already loaded.
   `ivy_verify` does not build that model for its own isolate detection,
   which reads it only once it is built; and on a Language Server a fast
   coverage reply can still be INCOMPLETE while its scope's files are being
   analysed (read `analysed`).

4. **Do not dispatch 4 blocking tools in parallel.** The semaphore's limit
   is 4. Dispatching 4 blocking tools simultaneously occupies every slot for
   minutes, making all instant and fast tools queue-timeout for the duration.
   Keep at most 1–2 blocking tools in flight at a time to leave capacity for
   diagnostic and workspace tools.

5. **RFC tools are instant when cached.** `ivy_rfc` is `local_only`: the call itself runs in the MCP process; with
   `analyze` and an active workspace its model half is one sub-call to the server a delegated
   `ivy_coverage` call reaches. When the RFC is
   cached (TTL 3600 s, env `IVY_LSP_RFC_CACHE_TTL`), they return in under 1 s.
   A cold fetch adds a network round-trip. RFC offline mode (the plugin option
   `enable_rfc_offline`, or `IVY_LSP_RFC_OFFLINE=1`) fetches nothing: a cached RFC
   is served at any age, and an uncached one, or a search, is refused.
