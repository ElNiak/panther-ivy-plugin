#!/usr/bin/env bash
# Plain-bash test runner for the panther-ivy-plugin statusline.
#
# Each test sets up a fixture cache + fake global statusline, runs main.sh,
# and asserts on the output (ANSI-stripped). No external test framework.
#
# Exit code is the number of failed tests.

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MAIN="$PLUGIN_ROOT/scripts/statusline/main.sh"
STDIN_SAMPLE="$SCRIPT_DIR/fixtures/stdin-sample.json"

# Scratch directory inside the worktree (sandbox-friendly), one per run: a
# fixed `.scratch` was wiped by any concurrent run (a peer's pytest executes
# this suite through tests/test_statusline_renderer_suite.py), which failed
# unrelated cases mid-run (statusline-renderer map, ticket 13's landing).
SCRATCH="$(mktemp -d "$SCRIPT_DIR/.scratch.XXXXXX")"
trap 'rm -rf "$SCRATCH"' EXIT

# This session's MCP server, as the renderer finds it (statusline-renderer map,
# ticket 22, from ticket 05 Q1): a `mcp-<12 hex>-<sid>-<pid>.pid` file in the
# session's Session folder naming a process it tests with `kill -0`. The files
# are kept in PID_DIR and copied into every folder stage_session builds, other
# sessions' files included, so the renderer's own anchoring is what tells this
# session's file from a peer's. The cases render as
# sess-run-case (below), so that session's file names a live process -- a
# `sleep` this run owns, its stdio detached so it cannot hold a caller's pipe
# open -- and its `mcp:up 34ms` still comes from the cache. A dead PID is a
# reaped child's.
PID_DIR="$SCRATCH/pids"
mkdir -p "$PID_DIR"
sleep 600 </dev/null >/dev/null 2>&1 &
LIVE_PID=$!
disown "$LIVE_PID" 2>/dev/null || true  # no "Terminated" notice when the trap kills it
sleep 0 </dev/null >/dev/null 2>&1 &
DEAD_PID=$!
wait "$DEAD_PID" 2>/dev/null
trap 'kill "$LIVE_PID" 2>/dev/null; rm -rf "$SCRATCH"' EXIT
PID_HASH="0123456789ab"
# write_pid_file SESSION PID [CONTENT]: the file the launcher writes for
# SESSION's server; CONTENT (default PID) is what it holds.
write_pid_file() {
    printf '%s\n' "${3-$2}" > "$PID_DIR/mcp-$PID_HASH-$1-$2.pid"
}
write_pid_file sess-run-case "$LIVE_PID"

# Build a fake ivy workspace layout so detect_statusline_workspace() succeeds.
FAKE_IVY="$SCRATCH/fake-repo/panther/plugins/services/testers/panther_ivy"
mkdir -p "$FAKE_IVY/protocol-testing/bgp/.panther-ivy"
echo 'workflow: verify' > "$FAKE_IVY/protocol-testing/bgp/.panther-ivy/active-workflow"
CWD_IN_WS="$FAKE_IVY/protocol-testing/bgp"

# The fixture's selection is this session's own: the `selection` section of
# its statusline file. The protocol segment renders that group alone
# (statusline-renderer map, ticket 08 Q7, landed by 17), so each cache fixture
# below that stands for the session's own file carries `selection.group: bgp`,
# and a render with no session file has no protocol segment.
sed "s|/tmp/fake-panther/panther/plugins/services/testers/panther_ivy/protocol-testing/bgp|$CWD_IN_WS|" \
    "$STDIN_SAMPLE" > "$SCRATCH/stdin.json"
# The session the cases render as, unless one says otherwise. Since
# statusline-renderer map ticket 19 the `mcp` and `lsp` segments come from this
# session's own file, and a stdin naming no session renders both as `?`. Its
# badge is the id's last four characters, `S:case`.
sed 's|}$|,"session_id":"sess-run-case"}|' "$SCRATCH/stdin.json" > "$SCRATCH/stdin-run.json"

# Fake global statusline: prints a deterministic line for assertions.
FAKE_GLOBAL="$SCRATCH/fake-global.sh"
cat > "$FAKE_GLOBAL" <<'EOF'
#!/usr/bin/env bash
# Ignore stdin; emit a line that includes whichever CLAUDE_STATUSLINE_ELEMENTS
# we can see, so tests can assert the mode's filter reached us.
cat >/dev/null
echo "GLOBAL[${CLAUDE_STATUSLINE_ELEMENTS:-unset}]"
EOF
chmod +x "$FAKE_GLOBAL"

strip_ansi() {
    # Delete CSI escape sequences.
    sed -E $'s/\x1b\\[[0-9;]*[mKGAB]//g'
}

# iso_offset_now SECONDS → prints ISO8601 timestamp offset by SECONDS seconds.
iso_offset_now() {
    local offset="$1"
    "${TEST_PYTHON:-python3}" - "$offset" <<'PY'
import sys
from datetime import datetime, timezone, timedelta
ts = datetime.now(timezone.utc) + timedelta(seconds=int(sys.argv[1]))
print(ts.isoformat())
PY
}

write_cache() {
    local path="$1"
    local now_iso
    now_iso="$(iso_offset_now 0)"
    cat > "$path" <<EOF
{
  "version": 1,
  "workspace": {"root": "$FAKE_IVY", "detected_at": "$now_iso"},
  "selection": {"group": "bgp", "set_by": "explicit"},
  "workflow": {"name": "verify", "phase": "compile", "started": "2026-01-01T00:00:00+00:00"},
  "mcp": {"status": "up", "pid": 12345, "port": 58123, "last_error": null,
          "last_checked_at": "$now_iso", "latency_ms": 34},
  "lsp": {"status": "ready", "pid": 12346, "indexing": null,
          "last_checked_at": "$now_iso"},
  "model": {"status": "ready", "last_checked_at": "$now_iso"},
  "test_file": {"basename": "frr_open.ivy", "source": "workflow-focus"}
}
EOF
}

# Global test state.
PASS=0
FAIL=0

# stage_session OBS SESSION_ID [SESSION_FILE] [CURRENT_TEST_FILE]
#
# A session's statusline files are at the top level of its Session folder,
# <IVY_OBSERVABILITY_DIR>/sessions/<id>/: `statusline-session.json` and
# `statusline-current-test.json`. This makes OBS such a root for SESSION_ID,
# each file a link to the fixture given (none when it is empty), so a case
# hands the renderer IVY_OBSERVABILITY_DIR=OBS. A link to a fixture that does
# not exist reads as a missing file.
stage_session() {
    local obs="$1" sid="$2" session_file="${3:-}" current_test_file="${4:-}"
    rm -rf "$obs"
    mkdir -p "$obs/sessions/$sid"
    cp "$PID_DIR"/*.pid "$obs/sessions/$sid/" 2>/dev/null || true
    [ -n "$session_file" ] && ln -s "$session_file" "$obs/sessions/$sid/statusline-session.json"
    [ -n "$current_test_file" ] \
        && ln -s "$current_test_file" "$obs/sessions/$sid/statusline-current-test.json"
    return 0
}

# run_case NAME MODE CACHE_PATH EXPECTED_SUBSTRING [UNEXPECTED_SUBSTRING]
#
# One file plays every part: the CACHE_PATH override names it, and this
# session's file in the case's Session folder is a link to it, so it is the
# group file and this session's file at once. The stdin is $RUN_STDIN when
# set, else this suite's session, sess-run-case.
run_case() {
    local name="$1" mode="$2" cache="$3" expect="$4" not_expect="${5:-}"
    local stdin="${RUN_STDIN:-$SCRATCH/stdin-run.json}"
    local output sid
    sid="$(jq -r '.session_id // ""' "$stdin")"
    if [ -n "$sid" ]; then
        stage_session "$SCRATCH/obs-case" "$sid" "$cache"
    else
        rm -rf "$SCRATCH/obs-case"
    fi
    output="$(
        NO_COLOR=1 \
        PANTHER_IVY_STATUSLINE_CACHE_PATH="$cache" \
        IVY_OBSERVABILITY_DIR="$SCRATCH/obs-case" \
        PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL" \
        PANTHER_IVY_STATUSLINE_MODE="$mode" \
        bash "$MAIN" < "$stdin" 2>/dev/null | strip_ansi
    )" || output="[exit $?]"
    if [[ "$output" != *"$expect"* ]]; then
        FAIL=$((FAIL + 1))
        printf '  FAIL %s\n    expected substring: %s\n    got: %s\n' "$name" "$expect" "$output"
        return
    fi
    if [ -n "$not_expect" ] && [[ "$output" == *"$not_expect"* ]]; then
        FAIL=$((FAIL + 1))
        printf '  FAIL %s\n    should not contain: %s\n    got: %s\n' "$name" "$not_expect" "$output"
        return
    fi
    PASS=$((PASS + 1))
    printf '  ok   %s\n' "$name"
}

# --- Tests ---

echo "# healthy cache, each mode"
write_cache "$SCRATCH/cache-healthy.json"
run_case "suppress-overlaps renders base + ivy segments" \
    "suppress-overlaps" "$SCRATCH/cache-healthy.json" \
    "GLOBAL[git model context files tasks gitextra session diagnostics agents planmode permissions] │ 🐍 bgp · wf:verify:compile · S:case · lsp:ready · mcp:up 34ms · model:ready · test:frr_open.ivy"
run_case "ivy-only skips global script" \
    "ivy-only" "$SCRATCH/cache-healthy.json" \
    "🐍 bgp · wf:verify:compile · S:case · lsp:ready · mcp:up 34ms · model:ready · test:frr_open.ivy" \
    "GLOBAL["
run_case "minimal forwards git model context" \
    "minimal" "$SCRATCH/cache-healthy.json" \
    "GLOBAL[git model context] │ 🐍 bgp"
run_case "full-delegate forwards all" \
    "full-delegate" "$SCRATCH/cache-healthy.json" \
    "GLOBAL[all] │ 🐍 bgp"

echo "# down and indexing states"
# mcp down fixture
NOW_ISO="$(iso_offset_now 0)"
cat > "$SCRATCH/cache-mcp-down.json" <<EOF
{"version":1,
 "workspace":{"root":"$FAKE_IVY","detected_at":"$NOW_ISO"},
 "selection":{"group":"bgp","set_by":"explicit"},
 "workflow":{"name":"workflow-verify","phase":"compile","started":"2026-01-01T00:00:00+00:00"},
 "mcp":{"status":"down","last_error":"notification","last_checked_at":"$NOW_ISO"},
 "lsp":{"status":"ready","last_checked_at":"$NOW_ISO"},
 "test_file":{"basename":"frr_open.ivy"}}
EOF
# A cached `down` while this session's server is alive: the evidence disagrees,
# so `?` until a writer runs (ticket 05 Q5, landed by 22). `down ⚠` comes from a
# dead PID, or from a cached `down` with no PID file -- see "# this session's MCP
# process" below.
run_case "a cached down while this session's server lives renders ?" \
    "ivy-only" "$SCRATCH/cache-mcp-down.json" \
    "mcp:?" "mcp:down"
# `degraded` is seeded on purpose, to pin its deletion: no writer records it
# (`mcp/health.py` writes `up`, `down` or `unknown`), so it renders `?` like any
# other value the renderer does not name (statusline-renderer map, ticket 34).
sed 's/"status":"down","last_error":"notification"/"status":"degraded"/' \
    "$SCRATCH/cache-mcp-down.json" > "$SCRATCH/cache-mcp-degraded.json"
run_case "a cached degraded while this session's server lives renders ?" \
    "ivy-only" "$SCRATCH/cache-mcp-degraded.json" \
    "mcp:?" "degraded"

# lsp indexing fixture
cat > "$SCRATCH/cache-lsp-indexing.json" <<EOF
{"version":1,
 "workspace":{"root":"$FAKE_IVY","detected_at":"$NOW_ISO"},
 "selection":{"group":"bgp","set_by":"explicit"},
 "workflow":{"name":"workflow-build","phase":"propagate","started":"2026-01-01T00:00:00+00:00"},
 "mcp":{"status":"up","latency_ms":18,"last_checked_at":"$NOW_ISO"},
 "lsp":{"status":"indexing","indexing":{"done":12,"total":40},"last_checked_at":"$NOW_ISO"},
 "test_file":null}
EOF
run_case "lsp indexing shows progress counts" \
    "ivy-only" "$SCRATCH/cache-lsp-indexing.json" \
    "lsp:idx 12/40"

# The count names its stage, scan then merge (statusline-renderer map, ticket
# 21: the user ruled `lsp:idx scan 412/646`); a word that is neither is dropped.
cat > "$SCRATCH/cache-lsp-indexing-phase.json" <<EOF
{"version":1,
 "mcp":{"status":"up","latency_ms":18,"last_checked_at":"$NOW_ISO"},
 "lsp":{"status":"indexing","indexing":{"phase":"merge","done":412,"total":646},"last_checked_at":"$NOW_ISO"}}
EOF
run_case "lsp indexing names its phase" \
    "ivy-only" "$SCRATCH/cache-lsp-indexing-phase.json" \
    "lsp:idx merge 412/646"
sed 's/"phase":"merge"/"phase":"\\u001b[31mwire"/' "$SCRATCH/cache-lsp-indexing-phase.json" \
    > "$SCRATCH/cache-lsp-indexing-badphase.json"
run_case "an unknown phase word is not printed" \
    "ivy-only" "$SCRATCH/cache-lsp-indexing-badphase.json" \
    "lsp:idx 412/646" "wire"
run_case "null test_file hides testfile segment" \
    "ivy-only" "$SCRATCH/cache-lsp-indexing.json" \
    "build:propagate" "test:"

# A recorded `down` renders as written, however old: `lsp` is its last written
# state (ticket 22, from ticket 05 Q2).
cat > "$SCRATCH/cache-lsp-down.json" <<EOF
{"version":1,
 "workspace":{"root":"$FAKE_IVY","detected_at":"$NOW_ISO"},
 "selection":{"group":"bgp","set_by":"explicit"},
 "mcp":{"status":"up","latency_ms":18,"last_checked_at":"$NOW_ISO"},
 "lsp":{"status":"down","last_checked_at":"$NOW_ISO"}}
EOF
run_case "lsp down renders down" \
    "ivy-only" "$SCRATCH/cache-lsp-down.json" \
    "lsp:down · mcp:up 18ms"

# Claude Code launches its LSP at the first `.ivy` edit or LSP request, so a
# session that touched none has no LSP yet: `not started`, never `?`
# (Statusline Repair 61, the user's R8).
cat > "$SCRATCH/cache-lsp-not-started.json" <<EOF
{"version":1,
 "workspace":{"root":"$FAKE_IVY","detected_at":"$NOW_ISO"},
 "selection":{"group":"bgp","set_by":"explicit"},
 "mcp":{"status":"up","latency_ms":18,"last_checked_at":"$NOW_ISO"},
 "lsp":{"status":"not started","last_checked_at":"$NOW_ISO"}}
EOF
run_case "lsp not started renders not started" \
    "ivy-only" "$SCRATCH/cache-lsp-not-started.json" \
    "lsp:not started · mcp:up 18ms"

echo "# model segment"
# `model` is this session's MCP server's semantic model, the thing ivy-tools
# wait on (Statusline Repair 52, from 51's R1/R2), right after `mcp`. A build
# past its reporting deadline carries ` !` (52's plan-time ruling P3); `?` is a
# section never written, or a value the renderer does not name.
MODEL_CASES=0
model_case() {  # model_case NAME MODEL_JSON EXPECTED [UNEXPECTED]
    MODEL_CASES=$((MODEL_CASES + 1))
    local file="$SCRATCH/cache-model-$MODEL_CASES.json"
    cat > "$file" <<EOF
{"version":1,
 "mcp":{"status":"up","latency_ms":18,"last_checked_at":"$NOW_ISO"},
 "lsp":{"status":"ready","last_checked_at":"$NOW_ISO"},
 "model":$2}
EOF
    run_case "$1" "ivy-only" "$file" "$3" "${4:-}"
}
model_case "model ready" '{"status":"ready"}' "mcp:up 18ms · model:ready"
model_case "model building, inside its deadline" '{"status":"building"}' \
    "mcp:up 18ms · model:building" "model:building !"
model_case "model building past its deadline carries the mark" \
    '{"status":"building","late":true}' "mcp:up 18ms · model:building !"
model_case "model starting" '{"status":"starting"}' "mcp:up 18ms · model:starting"
model_case "model failed" '{"status":"failed"}' "mcp:up 18ms · model:failed"
model_case "model pre-warm off" '{"status":"off"}' "mcp:up 18ms · model:off"
model_case "an unknown model value renders ?" '{"status":"bogus"}' "mcp:up 18ms · model:?" "bogus"
model_case "a late mark on a ready model is not printed" '{"status":"ready","late":true}' \
    "model:ready" "!"
cat > "$SCRATCH/cache-model-never.json" <<EOF
{"version":1,
 "mcp":{"status":"up","latency_ms":18,"last_checked_at":"$NOW_ISO"},
 "lsp":{"status":"ready","last_checked_at":"$NOW_ISO"}}
EOF
run_case "a model never written renders ?" \
    "ivy-only" "$SCRATCH/cache-model-never.json" \
    "lsp:ready · mcp:up 18ms · model:?"

# Old evidence (checked 120 s ago) is not marked: `lsp` is its last written
# state and `mcp` rests on this session's live process, so nothing in the bar
# is "stale" (statusline-renderer map, ticket 22, from ticket 05 Q1 and Q2).
# Until 22 both segments dimmed with `?` past 60 s, which was the look more than
# 92 % of the time (ticket 03).
STALE_ISO="$(iso_offset_now -120)"
cat > "$SCRATCH/cache-stale.json" <<EOF
{"version":1,
 "workspace":{"root":"$FAKE_IVY","detected_at":"$NOW_ISO"},
 "selection":{"group":"bgp","set_by":"explicit"},
 "workflow":{"name":"workflow-verify","phase":"compile","started":"2026-01-01T00:00:00+00:00"},
 "mcp":{"status":"up","latency_ms":34,"last_checked_at":"$STALE_ISO"},
 "lsp":{"status":"ready","last_checked_at":"$STALE_ISO"},
 "model":{"status":"ready","last_checked_at":"$STALE_ISO"},
 "test_file":{"basename":"frr_open.ivy"}}
EOF
run_case "an old last_checked_at renders lsp, mcp and model unmarked" \
    "ivy-only" "$SCRATCH/cache-stale.json" \
    "lsp:ready · mcp:up 34ms · model:ready" "?"

# no-workflow fixture
cat > "$SCRATCH/cache-no-workflow.json" <<EOF
{"version":1,
 "workspace":{"root":"$FAKE_IVY","detected_at":"$NOW_ISO"},
 "selection":{"group":"bgp","set_by":"explicit"},
 "mcp":{"status":"up","latency_ms":34,"last_checked_at":"$NOW_ISO"},
 "lsp":{"status":"ready","last_checked_at":"$NOW_ISO"},
 "test_file":{"basename":"frr_open.ivy"}}
EOF
run_case "missing workflow renders wf:— dash" \
    "ivy-only" "$SCRATCH/cache-no-workflow.json" \
    "wf:—"

echo "# bootstrap and error paths"
run_case "missing cache shows initializing token" \
    "ivy-only" "$SCRATCH/nonexistent.json" \
    "[ivy: initializing]"

printf 'bad json' > "$SCRATCH/cache-corrupt.json"
run_case "corrupt cache shows cache-error token" \
    "ivy-only" "$SCRATCH/cache-corrupt.json" \
    "[ivy: cache error]"

# Long test filename → truncation
write_cache "$SCRATCH/cache-longfile.json"
"${TEST_PYTHON:-python3}" - "$SCRATCH/cache-longfile.json" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p))
d["test_file"]["basename"] = "this_is_a_very_long_ivy_filename.ivy"
json.dump(d, open(p, "w"))
PY
run_case "long test filenames are truncated with ellipsis" \
    "ivy-only" "$SCRATCH/cache-longfile.json" \
    "test:this_is_a_very_long…"

echo "# mcp:starting state renders"
cat > "$SCRATCH/cache-mcp-starting.json" <<EOF
{"version":1,
 "workspace":{"root":"$FAKE_IVY","detected_at":"$NOW_ISO"},
 "selection":{"group":"bgp","set_by":"explicit"},
 "workflow":{"name":"workflow-verify","phase":"compile","started":"2026-01-01T00:00:00+00:00"},
 "mcp":{"status":"starting","last_checked_at":"$NOW_ISO"},
 "lsp":{"status":"ready","last_checked_at":"$NOW_ISO"}}
EOF
run_case "mcp starting renders in yellow body text" \
    "ivy-only" "$SCRATCH/cache-mcp-starting.json" \
    "mcp:starting"

echo "# this session's MCP process"
# `mcp` rests on a live `kill -0` of this session's own MCP PID, then the cached
# readiness (statusline-renderer map, ticket 22, from ticket 05 Q1): dead ->
# `down ⚠` whatever the cache says; alive -> the cache; no file -> `down ⚠`
# over a cached `down`, else `?`. Only
# "No such process" is dead; a refused signal means the process exists (22's
# plan-time ruling P1); any other failure is `?`. The file name is anchored on
# the whole session id (P2). Every case here reads the healthy cache, whose
# `mcp` is `up` at 34 ms.
# stdin_for SID: a stdin naming session SID, at $SCRATCH/stdin-SID.json.
stdin_for() {
    sed "s|}\$|,\"session_id\":\"$1\"}|" "$SCRATCH/stdin.json" > "$SCRATCH/stdin-$1.json"
    echo "$SCRATCH/stdin-$1.json"
}
write_pid_file sess-run-dead "$DEAD_PID"
RUN_STDIN="$(stdin_for sess-run-dead)" run_case \
    "a dead PID renders down ⚠ whatever the cache says" \
    "ivy-only" "$SCRATCH/cache-healthy.json" \
    "mcp:down ⚠" "mcp:up"
RUN_STDIN="$(stdin_for sess-run-dead)" run_case \
    "a dead PID with a cached down renders down ⚠" \
    "ivy-only" "$SCRATCH/cache-mcp-down.json" \
    "mcp:down ⚠"
RUN_STDIN="$(stdin_for sess-run-none)" run_case \
    "no PID file renders ? whatever the cache says" \
    "ivy-only" "$SCRATCH/cache-healthy.json" \
    "mcp:?" "mcp:up"
# A recorded `down` stays until there is evidence of life: with no PID file of
# this session's, a cached `down` renders `down ⚠`, and any other cached value
# still renders `?`.
RUN_STDIN="$(stdin_for sess-run-none)" run_case \
    "a cached down with no PID file renders down ⚠" \
    "ivy-only" "$SCRATCH/cache-mcp-down.json" \
    "mcp:down ⚠"
sed 's/"status":"down","last_error":"notification"/"status":"unknown"/' \
    "$SCRATCH/cache-mcp-down.json" > "$SCRATCH/cache-mcp-unknown.json"
RUN_STDIN="$(stdin_for sess-run-none)" run_case \
    "a cached unknown with no PID file renders ?" \
    "ivy-only" "$SCRATCH/cache-mcp-unknown.json" \
    "mcp:?" "mcp:down"
# Another session's file whose id extends this one's, at either end, is not
# this session's: the loose glob `mcp-*-<sid>-*.pid` takes both.
write_pid_file x-sess-run-ext "$LIVE_PID"
write_pid_file sess-run-ext-x "$LIVE_PID"
RUN_STDIN="$(stdin_for sess-run-ext)" run_case \
    "a PID file of a session whose id extends this one's is not read" \
    "ivy-only" "$SCRATCH/cache-healthy.json" \
    "mcp:?" "mcp:up"
# `kill -0 0` signals the caller's process group and always succeeds.
write_pid_file sess-run-zero 4242 0
RUN_STDIN="$(stdin_for sess-run-zero)" run_case \
    "a PID file holding 0 renders ?" \
    "ivy-only" "$SCRATCH/cache-healthy.json" \
    "mcp:?" "mcp:up"
write_pid_file sess-run-junk 4243 "not-a-pid"
RUN_STDIN="$(stdin_for sess-run-junk)" run_case \
    "a PID file holding no number renders ?" \
    "ivy-only" "$SCRATCH/cache-healthy.json" \
    "mcp:?" "mcp:up"
# A server restarted by `/mcp` leaves its predecessor's file beside its own:
# one live file is enough. The dead file's name sorts first (`-1.pid` before any
# `-<digits>.pid`), so the scan meets it before the live one and a dead file
# cannot decide the verdict on its own.
write_pid_file sess-run-two 1 "$DEAD_PID"
write_pid_file sess-run-two "$LIVE_PID"
RUN_STDIN="$(stdin_for sess-run-two)" run_case \
    "a dead PID file beside a live one renders the cache" \
    "ivy-only" "$SCRATCH/cache-healthy.json" \
    "mcp:up 34ms" "mcp:down"
# PID 1 refuses an unprivileged signal ("Operation not permitted"); that proves
# the process exists (P1). As root the signal is allowed, with the same verdict.
write_pid_file sess-run-init 4244 1
RUN_STDIN="$(stdin_for sess-run-init)" run_case \
    "a refused signal means the process exists" \
    "ivy-only" "$SCRATCH/cache-healthy.json" \
    "mcp:up 34ms" "mcp:?"
# Any other failure is undetermined, never dead. An exported function stands
# in for the builtin, which a function of the same name overrides.
write_pid_file sess-run-odd "$LIVE_PID"
kill() { echo "kill: ($2) - Resource temporarily unavailable" >&2; return 1; }
export -f kill
RUN_STDIN="$(stdin_for sess-run-odd)" run_case \
    "a kill failing for another reason renders ?" \
    "ivy-only" "$SCRATCH/cache-healthy.json" \
    "mcp:?" "mcp:down"
# An undetermined verdict is not the absence of a PID file: a cached `down`
# still renders `?` there.
RUN_STDIN="$(stdin_for sess-run-odd)" run_case \
    "a kill failing for another reason renders ? over a cached down" \
    "ivy-only" "$SCRATCH/cache-mcp-down.json" \
    "mcp:?" "mcp:down"
export -fn kill
unset -f kill

echo "# concurrent writers race"
# Regression test: 9 writers across 3 sections must all survive. Since
# statusline-renderer map ticket 19 `mcp` and `lsp` are Session sections, which
# the shared cache refuses, so the race runs over the three it still holds.
#
# Two things made this case vacuous until statusline-renderer map ticket 04
# (site 7): STATUSLINE_HOOK_DIR was assigned on the line after the heredoc,
# so python never saw it and imported from a cwd-relative path (the case only
# ran from the plugin root); and the slow read was patched onto the package,
# while the writers in `shared.py` call their own module-global
# `_read_cache`, so the race window was never widened. With the lock bypassed
# this case must go red — that was checked by hand when it was fixed.
#
# The writers are handed the fake workspace, not a made-up path: since
# statusline-renderer map ticket 18 a root with no `protocol-testing/` at or
# above it has no Workspace root, and nothing is written for it.
concurrency_cache="$SCRATCH/concurrency.json"
rm -f "$concurrency_cache" "${concurrency_cache}.lock"
concurrency_result="$(
    PANTHER_IVY_STATUSLINE_CACHE_PATH="$concurrency_cache" \
    STATUSLINE_HOOK_DIR="$PLUGIN_ROOT/hooks/scripts" \
    CONCURRENCY_WS="$FAKE_IVY" \
    "${TEST_PYTHON:-python3}" - <<'PY'
import json, os, sys, threading, time, pathlib
sys.path.insert(0, os.environ["STATUSLINE_HOOK_DIR"])
from lib.statusline_cache import update_section
import lib.statusline_cache.shared as shared
_orig = shared._read_cache
def _slow(p):
    d = _orig(p); time.sleep(0.02); return d
shared._read_cache = _slow

threads = [
    threading.Thread(target=update_section,
                     args=(os.environ["CONCURRENCY_WS"],
                           ["workflow","workspace","test_file"][i % 3],
                           {"status": f"v{i}"}))
    for i in range(9)
]
for t in threads: t.start()
for t in threads: t.join()

cache = json.loads(pathlib.Path(os.environ["PANTHER_IVY_STATUSLINE_CACHE_PATH"]).read_text())
# version and the root stamp (ticket 18) are keys of the file itself, not sections.
sections = sorted(k for k in cache if k not in ("version", "root"))
print(",".join(sections))
PY
)" || concurrency_result=""
rm -f "$concurrency_cache" "${concurrency_cache}.lock"
if [ "$concurrency_result" = "test_file,workflow,workspace" ]; then
    PASS=$((PASS + 1))
    echo "  ok   concurrent writers do not drop sections"
else
    FAIL=$((FAIL + 1))
    echo "  FAIL concurrent writers do not drop sections"
    echo "    got: $concurrency_result"
fi

echo "# this session's current test file"
# The session's entry for its group, in its current-test file, beats the
# shared cache's test_file; no entry for the group falls through to the shared
# value. The file keeps one entry per group under `groups`, so after a switch
# the bar shows the new group's test, not the previous one's.
sed 's|}$|,"session_id":"sess_overlay"}|' "$SCRATCH/stdin.json" > "$SCRATCH/stdin-sid.json"
printf '{"version":1,"groups":{"bgp":{"test_file":{"basename":"mine.ivy","source":"workflow-focus"}}}}' \
    > "$SCRATCH/current-test-mine.json"
printf '{"version":1,"groups":{}}' > "$SCRATCH/current-test-empty.json"
printf '{"version":1,"groups":{"quic":{"test_file":{"basename":"mine.ivy"}}}}' \
    > "$SCRATCH/current-test-other-group.json"
# A file whose `version` is not 1, absent included, is dropped like a missing
# one: silently, the group file's value in its place, no token (06 Q6;
# `read_current_test` drops it the same way).
printf '{"version":2,"groups":{"bgp":{"test_file":{"basename":"mine.ivy"}}}}' \
    > "$SCRATCH/current-test-v2.json"
printf '{"groups":{"bgp":{"test_file":{"basename":"mine.ivy"}}}}' \
    > "$SCRATCH/current-test-noversion.json"
# render_current_test CACHE_FILE CURRENT_TEST_FILE: an ivy-only render as
# sess_overlay, whose Session folder holds CURRENT_TEST_FILE alone.
render_current_test() {
    stage_session "$SCRATCH/obs-current-test" sess_overlay "$1" "$2"
    NO_COLOR=1 \
    PANTHER_IVY_STATUSLINE_CACHE_PATH="$1" \
    IVY_OBSERVABILITY_DIR="$SCRATCH/obs-current-test" \
    PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL" \
    PANTHER_IVY_STATUSLINE_MODE="ivy-only" \
    bash "$MAIN" < "$SCRATCH/stdin-sid.json" 2>/dev/null | strip_ansi
}
for ct_case in "current-test-mine.json|test:mine.ivy|frr_open" \
               "current-test-empty.json|test:frr_open.ivy|mine.ivy" \
               "current-test-other-group.json|test:frr_open.ivy|mine.ivy" \
               "current-test-v2.json|test:frr_open.ivy|mine.ivy" \
               "current-test-noversion.json|test:frr_open.ivy|mine.ivy"; do
    IFS='|' read -r ct_file ct_expect ct_not <<< "$ct_case"
    output_ct="$(render_current_test "$SCRATCH/cache-healthy.json" "$SCRATCH/$ct_file")"
    if [[ "$output_ct" == *"$ct_expect"* ]] && [[ "$output_ct" != *"$ct_not"* ]]; then
        PASS=$((PASS + 1))
        echo "  ok   $ct_file renders $ct_expect"
    else
        FAIL=$((FAIL + 1))
        echo "  FAIL $ct_file renders $ct_expect"
        echo "    got: $output_ct"
    fi
done

echo "# the current test file"
# 08 Q4/Q5 (landed by 17): the writer stores the file's path beside its
# basename, and the segment marks a file that no longer exists with a dim `✗`
# after the name -- one `[ -f ]`, no spawn. A section with no `path` (written
# before 17) renders as it did, unmarked. The path goes with the basename it
# was written with: a per-session basename is never marked by the shared path.
mkdir -p "$SCRATCH/tf"
: > "$SCRATCH/tf/frr_open.ivy"
write_testfile_cache() {  # write_testfile_cache PATH BASENAME TESTFILE_PATH
    "${TEST_PYTHON:-python3}" - "$SCRATCH/cache-healthy.json" "$1" "$2" "$3" <<'PY'
import json, sys
src, dst, name, path = sys.argv[1:5]
d = json.load(open(src))
d["test_file"] = {"basename": name, "path": path, "source": "last-edited"}
json.dump(d, open(dst, "w"))
PY
}
write_testfile_cache "$SCRATCH/cache-tf-present.json" frr_open.ivy "$SCRATCH/tf/frr_open.ivy"
write_testfile_cache "$SCRATCH/cache-tf-gone.json" frr_open.ivy "$SCRATCH/tf/gone.ivy"
write_testfile_cache "$SCRATCH/cache-tf-long-gone.json" \
    this_is_a_very_long_ivy_filename.ivy "$SCRATCH/tf/this_is_a_very_long_ivy_filename.ivy"
run_case "a test file that exists renders unmarked" \
    "ivy-only" "$SCRATCH/cache-tf-present.json" \
    "test:frr_open.ivy" "✗"
run_case "a test file that is gone is marked" \
    "ivy-only" "$SCRATCH/cache-tf-gone.json" \
    "test:frr_open.ivy✗"
run_case "a truncated name that is gone is marked after the ellipsis" \
    "ivy-only" "$SCRATCH/cache-tf-long-gone.json" \
    "test:this_is_a_very_long…✗"
run_case "a section with no path renders unmarked" \
    "ivy-only" "$SCRATCH/cache-healthy.json" \
    "test:frr_open.ivy" "✗"

printf '{"version":1,"groups":{"bgp":{"test_file":{"basename":"mine.ivy","path":"%s"}}}}' \
    "$SCRATCH/tf/mine-gone.ivy" > "$SCRATCH/current-test-mine-gone.json"
for tf_case in "current-test-mine-gone.json|cache-healthy.json|test:mine.ivy✗|frr_open" \
               "current-test-mine.json|cache-tf-gone.json|test:mine.ivy|✗"; do
    IFS='|' read -r tf_current_test tf_cache tf_expect tf_not <<< "$tf_case"
    output_tf="$(render_current_test "$SCRATCH/$tf_cache" "$SCRATCH/$tf_current_test")"
    if [[ "$output_tf" == *"$tf_expect"* ]] && [[ "$output_tf" != *"$tf_not"* ]]; then
        PASS=$((PASS + 1))
        echo "  ok   $tf_current_test over $tf_cache renders $tf_expect"
    else
        FAIL=$((FAIL + 1))
        echo "  FAIL $tf_current_test over $tf_cache renders $tf_expect"
        echo "    got: $output_tf"
    fi
done

echo "# the protocol segment is the selection alone"
# 08 Q7 (landed by 17): no selection, no protocol segment. A session file with
# no `selection` section has selected nothing.
jq 'del(.selection)' "$SCRATCH/cache-healthy.json" > "$SCRATCH/cache-no-selection.json"
run_case "no selection hides the protocol segment" \
    "ivy-only" "$SCRATCH/cache-no-selection.json" \
    "wf:verify:compile" "bgp"

echo "# stdin without cwd fields"
# With neither workspace.current_dir nor cwd, the extraction must still emit
# one line per field: `// empty` printed no line for the cwd, so the session
# id was read as the cwd and the workspace was lost (statusline-renderer map,
# ticket 04 site 2). The process cwd is the fallback.
printf '{"session_id":"abcd1234"}' > "$SCRATCH/stdin-sid-only.json"
# The session's file sits in its Session folder under the workspace root the
# cwd walk finds, so `🐍 bgp` shows only when the walk found the workspace.
SID_ONLY_FOLDER="$FAKE_IVY/.observability/sessions/abcd1234"
mkdir -p "$SID_ONLY_FOLDER"
cp "$SCRATCH/cache-healthy.json" "$SID_ONLY_FOLDER/statusline-session.json"
output_sid_only="$(
    cd "$CWD_IN_WS" && \
    NO_COLOR=1 \
    PANTHER_IVY_STATUSLINE_CACHE_PATH="$SCRATCH/cache-healthy.json" \
    PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL" \
    PANTHER_IVY_STATUSLINE_MODE="ivy-only" \
    bash "$MAIN" < "$SCRATCH/stdin-sid-only.json" 2>/dev/null | strip_ansi
)"
if [[ "$output_sid_only" == *"🐍 bgp"* ]] && [[ "$output_sid_only" == *"S:1234"* ]]; then
    PASS=$((PASS + 1))
    echo "  ok   session_id-only stdin keeps the process cwd and the badge"
else
    FAIL=$((FAIL + 1))
    echo "  FAIL session_id-only stdin keeps the process cwd and the badge"
    echo "    got: $output_sid_only"
fi

echo "# outside-workspace delegation"
cat > "$SCRATCH/stdin-outside.json" <<EOF
{"workspace":{"current_dir":"/tmp/no-ivy-here"},"model":{"id":"opus"}}
EOF
output_outside="$(
    NO_COLOR=1 \
    PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL" \
    bash "$MAIN" < "$SCRATCH/stdin-outside.json" 2>/dev/null | strip_ansi
)"
if [[ "$output_outside" == "GLOBAL[unset]" ]]; then
    PASS=$((PASS + 1))
    echo "  ok   outside workspace delegates to global unchanged"
else
    FAIL=$((FAIL + 1))
    echo "  FAIL outside workspace delegates to global unchanged"
    echo "    got: $output_outside"
fi

# Global script exits non-zero while outside workspace — must NOT append a
# fallback token after the global's output (regression test for the ERR trap
# bug caught in review).
FAKE_GLOBAL_FAILS="$SCRATCH/fake-global-fails.sh"
cat > "$FAKE_GLOBAL_FAILS" <<'EOF'
#!/usr/bin/env bash
cat >/dev/null
echo "partial global"
exit 7
EOF
chmod +x "$FAKE_GLOBAL_FAILS"
output_fail="$(
    NO_COLOR=1 \
    PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL_FAILS" \
    bash "$MAIN" < "$SCRATCH/stdin-outside.json" 2>/dev/null | strip_ansi
)"
if [[ "$output_fail" == "partial global" ]]; then
    PASS=$((PASS + 1))
    echo "  ok   global non-zero exit does not trigger fallback after output"
else
    FAIL=$((FAIL + 1))
    echo "  FAIL global non-zero exit does not trigger fallback after output"
    echo "    got: $(printf '%q' "$output_fail")"
fi

# Global script times out while inside workspace — output should collapse to
# ivy-only behind the dim `!` join token (ticket 22, from ticket 05 Q4), not
# corrupt both halves of the bar.
FAKE_GLOBAL_SLOW="$SCRATCH/fake-global-slow.sh"
cat > "$FAKE_GLOBAL_SLOW" <<'EOF'
#!/usr/bin/env bash
cat >/dev/null
sleep 3
echo "never reached"
EOF
chmod +x "$FAKE_GLOBAL_SLOW"
# Force a 0.3s timeout so the test completes quickly and is not racy with
# the default budget.
output_slow="$(
    NO_COLOR=1 \
    PANTHER_IVY_STATUSLINE_CACHE_PATH="$SCRATCH/cache-healthy.json" \
    PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL_SLOW" \
    PANTHER_IVY_STATUSLINE_GLOBAL_TIMEOUT="0.3" \
    PANTHER_IVY_STATUSLINE_MODE="suppress-overlaps" \
    bash "$MAIN" < "$SCRATCH/stdin.json" 2>/dev/null | strip_ansi
)"
# A timed-out global is a failed one: its `!` stands where its text would be.
# No session on this stdin, so no selection and no protocol segment.
if [[ "$output_slow" != *"never reached"* ]] && [[ "$output_slow" == "! │ wf:verify:compile"* ]]; then
    PASS=$((PASS + 1))
    echo "  ok   slow global times out and collapses to ivy-only"
else
    FAIL=$((FAIL + 1))
    echo "  FAIL slow global times out and collapses to ivy-only"
    echo "    got: $output_slow"
fi

# This suite's session, its file the healthy fixture.
stage_session "$SCRATCH/obs-healthy" sess-run-case "$SCRATCH/cache-healthy.json"

# A failed global prints a dim `!` at the join, where its text would be,
# whatever the segments show (statusline-renderer map, ticket 22, from ticket
# 05 Q4); no segment is marked. Until 22 the `!` replaced the stale `?` on the
# server segments, and ticket 04 site 1 had found it assigned inside the
# command substitution that ran the global, where it died with the subshell.
output_bang="$(
    NO_COLOR=1 \
    PANTHER_IVY_STATUSLINE_CACHE_PATH="$SCRATCH/cache-healthy.json" \
    IVY_OBSERVABILITY_DIR="$SCRATCH/obs-healthy" \
    PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL_FAILS" \
    PANTHER_IVY_STATUSLINE_MODE="suppress-overlaps" \
    bash "$MAIN" < "$SCRATCH/stdin-run.json" 2>/dev/null | strip_ansi
)"
if [[ "$output_bang" == "! │ 🐍 bgp · "* ]] && [[ "$output_bang" == *"lsp:ready · mcp:up 34ms"* ]] && \
   [[ "$output_bang" != *"ready!"* ]] && [[ "$output_bang" != *"partial global"* ]]; then
    PASS=$((PASS + 1))
    echo "  ok   a failed global prints ! at the join and marks no segment"
else
    FAIL=$((FAIL + 1))
    echo "  FAIL a failed global prints ! at the join and marks no segment"
    echo "    got: $output_bang"
fi

# A global that succeeds, and a mode that runs none, print no `!`.
output_nobang="$(
    NO_COLOR=1 \
    PANTHER_IVY_STATUSLINE_CACHE_PATH="$SCRATCH/cache-healthy.json" \
    IVY_OBSERVABILITY_DIR="$SCRATCH/obs-healthy" \
    PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL_FAILS" \
    PANTHER_IVY_STATUSLINE_MODE="ivy-only" \
    bash "$MAIN" < "$SCRATCH/stdin-run.json" 2>/dev/null | strip_ansi
)"
if [[ "$output_nobang" == "🐍 bgp · "* ]] && [[ "$output_nobang" != *"!"* ]]; then
    PASS=$((PASS + 1))
    echo "  ok   ivy-only runs no global and prints no !"
else
    FAIL=$((FAIL + 1))
    echo "  FAIL ivy-only runs no global and prints no !"
    echo "    got: $output_nobang"
fi
output_okglobal="$(
    NO_COLOR=1 \
    PANTHER_IVY_STATUSLINE_CACHE_PATH="$SCRATCH/cache-healthy.json" \
    IVY_OBSERVABILITY_DIR="$SCRATCH/obs-healthy" \
    PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL" \
    PANTHER_IVY_STATUSLINE_MODE="minimal" \
    bash "$MAIN" < "$SCRATCH/stdin-run.json" 2>/dev/null | strip_ansi
)"
if [[ "$output_okglobal" == "GLOBAL[git model context] │ 🐍 bgp · "* ]] && [[ "$output_okglobal" != *"!"* ]]; then
    PASS=$((PASS + 1))
    echo "  ok   a global that succeeds prints no !"
else
    FAIL=$((FAIL + 1))
    echo "  FAIL a global that succeeds prints no !"
    echo "    got: $output_okglobal"
fi

# NO_COLOR=1 + CLAUDE_STATUSLINE_EMOJIS=false should suppress both escapes
# and emoji markers.
output_bare="$(
    NO_COLOR=1 CLAUDE_STATUSLINE_EMOJIS=false \
    PANTHER_IVY_STATUSLINE_CACHE_PATH="$SCRATCH/cache-healthy.json" \
    PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL" \
    PANTHER_IVY_STATUSLINE_MODE="ivy-only" \
    bash "$MAIN" < "$SCRATCH/stdin.json" 2>/dev/null
)"
if [[ "$output_bare" != *$'\033'* ]] && [[ "$output_bare" != *"🐍"* ]] && \
   [[ "$output_bare" == *"wf:verify:compile"* ]]; then
    PASS=$((PASS + 1))
    echo "  ok   NO_COLOR and emoji-off suppress both markers"
else
    FAIL=$((FAIL + 1))
    echo "  FAIL NO_COLOR and emoji-off suppress both markers"
    echo "    got: $(printf '%q' "$output_bare")"
fi

# Cache keys must agree between the renderer and the writers.
CACHE_KEY_WS="$SCRATCH/fake-ws/panther/plugins/services/testers/panther_ivy"
# A Workspace root holds `protocol-testing/` (ticket 18): without it the
# writers have nothing to key and print no path at all.
mkdir -p "$CACHE_KEY_WS/protocol-testing"
#
# The renderer (cache.sh) and the writers (lib/statusline_cache/paths.py) each
# compute the same paths from the same (root, group, session): a shell
# `shasum` digest and a Python `hashlib.sha1` one. This used to be checked
# through a `statusline_cache.py` CLI that was deleted, so the case failed on
# the missing file and checked nothing (statusline-renderer map, ticket 04
# site 5). Which root each side is *handed* is ticket 09's question; this pins
# only that the same root yields the same path on both sides. The shell side is
# handed the real path, as main.sh hands it (workspace.sh resolves before it
# walks); the Python side resolves for itself. Below a symlink (macOS's /tmp)
# the two used to hash different strings (found running the suite on a /tmp
# copy for statusline-renderer map ticket 19's mutation check). Since ticket 23
# main.sh hashes the root once and the path functions reuse that digest for that
# root alone; each shell side below carries a digest remembered for ANOTHER
# root, which must not leak into this one's path.
CACHE_KEY_SH_ROOT="$(cd "$CACHE_KEY_WS" && pwd -P)"
cache_key_fail=""
for key_group in default bgp; do
    sh_path="$(
        unset PANTHER_IVY_STATUSLINE_CACHE_PATH
        PANTHER_IVY_STATUSLINE_CACHE_ROOT="$SCRATCH/cache-key-home"
        source "$PLUGIN_ROOT/scripts/statusline/cache.sh"
        STATUSLINE_DIGEST_ROOT="/not/this/root" STATUSLINE_WORKSPACE_DIGEST="ffffffffffff"
        statusline_cache_path "$CACHE_KEY_SH_ROOT" "$key_group"
    )"
    py_path="$(
        env -u PANTHER_IVY_STATUSLINE_CACHE_PATH \
        PANTHER_IVY_STATUSLINE_CACHE_ROOT="$SCRATCH/cache-key-home" \
        STATUSLINE_HOOK_DIR="$PLUGIN_ROOT/hooks/scripts" \
        "${TEST_PYTHON:-python3}" - "$CACHE_KEY_WS" "$key_group" <<'PY'
import os, sys
sys.path.insert(0, os.environ["STATUSLINE_HOOK_DIR"])
from lib.statusline_cache import cache_path_for
print(cache_path_for(sys.argv[1], sys.argv[2]))
PY
    )"
    if [ -z "$sh_path" ] || [ "$sh_path" != "$py_path" ]; then
        cache_key_fail="$cache_key_fail
    $key_group: shell=$sh_path python=$py_path"
    fi
done
if [ -z "$cache_key_fail" ]; then
    PASS=$((PASS + 1))
    echo "  ok   renderer and writers compute the same group file paths"
else
    FAIL=$((FAIL + 1))
    echo "  FAIL renderer and writers compute the same group file paths$cache_key_fail"
fi

# This session's two files: the renderer finds the Session folder from its
# start directory by the launcher's root rule (workspace.sh), and the writers
# are handed the launcher's root from the same start; both must name the same
# files, with the observability override set and without it. The deeper pin,
# against the records' own resolver across every start layout, is
# tests/test_statusline_session_folder_parity.py.
session_key_fail=""
for key_obs in "" "$SCRATCH/obs-key"; do
    for key_start in "$CACHE_KEY_WS" "$CACHE_KEY_WS/protocol-testing"; do
        sh_path="$(
            unset IVY_WORKSPACE_ROOT
            IVY_OBSERVABILITY_DIR="$key_obs"
            source "$PLUGIN_ROOT/scripts/statusline/workspace.sh"
            source "$PLUGIN_ROOT/scripts/statusline/cache.sh"
            statusline_session_folder "$key_start" sess_key \
                && printf '%s %s' "$STATUSLINE_SESSION_FOLDER/$STATUSLINE_SESSION_FILE_NAME" \
                    "$STATUSLINE_SESSION_FOLDER/$STATUSLINE_CURRENT_TEST_FILE_NAME"
        )"
        py_path="$(
            cd "$key_start" && env -u IVY_WORKSPACE_ROOT \
            IVY_OBSERVABILITY_DIR="$key_obs" \
            STATUSLINE_HOOK_DIR="$PLUGIN_ROOT/hooks/scripts" \
            "${TEST_PYTHON:-python3}" - <<'PY'
import os, sys
sys.path.insert(0, os.environ["STATUSLINE_HOOK_DIR"])
from lib.statusline_cache import current_test_path_for, session_path_for
from lib.workspace_root import launcher_workspace_root
root = str(launcher_workspace_root())
print(f"{session_path_for(root, 'sess_key')} {current_test_path_for(root, 'sess_key')}", end="")
PY
        )"
        if [ -z "$sh_path" ] || [ "$sh_path" != "$py_path" ]; then
            session_key_fail="$session_key_fail
    obs=${key_obs:-unset} $key_start: shell=$sh_path python=$py_path"
        fi
    done
done
if [ -z "$session_key_fail" ]; then
    PASS=$((PASS + 1))
    echo "  ok   renderer and writers compute the same session file paths"
else
    FAIL=$((FAIL + 1))
    echo "  FAIL renderer and writers compute the same session file paths$session_key_fail"
fi

# ...and are handed the same root: the Workspace root (statusline-renderer map,
# ticket 18, landing 09's Q5 and Q2). From any start, both sides find the
# nearest directory holding `protocol-testing/` -- the PANTHER step down kept,
# no `panther_ivy` name check -- within ten levels, by real path, resolved
# BEFORE the walk (the link from outside the tree into `bgp/` finds nothing
# when its own path is walked). Each start is compared through the whole path
# both sides hash, and every start but the last two must reach the fixture's
# `panther_ivy`. The no-workspace start lives outside the plugin tree: under
# $SCRATCH the walk would reach the real `panther_ivy` nine levels up.
KEY_BGP="$CACHE_KEY_WS/protocol-testing/bgp"
mkdir -p "$KEY_BGP/a/b/c/d/e/f/g/h"
: > "$KEY_BGP/.ivyworkspace"
ln -s "$CACHE_KEY_WS" "$SCRATCH/ws-link"
mkdir -p "$SCRATCH/elsewhere"
ln -s "$KEY_BGP" "$SCRATCH/elsewhere/bgp-link"
KEY_NONE="$(mktemp -d "${TMPDIR:-/tmp}/statusline-no-ws.XXXXXX")"
KEY_REAL="$(cd "$CACHE_KEY_WS" && pwd -P)"
root_key_fail=""
for key_case in \
    "found|$CACHE_KEY_WS" "found|$CACHE_KEY_WS/" "found|$KEY_BGP" \
    "found|$SCRATCH/ws-link" "found|$SCRATCH/elsewhere/bgp-link" \
    "found|$SCRATCH/fake-ws" "found|$KEY_BGP/a/b/c/d/e/f/g" \
    "none|$KEY_BGP/a/b/c/d/e/f/g/h" "none|$KEY_NONE"; do
    key_want="${key_case%%|*}"
    key_start="${key_case#*|}"
    sh_key="$(
        unset PANTHER_IVY_STATUSLINE_CACHE_PATH
        PANTHER_IVY_STATUSLINE_CACHE_ROOT="$SCRATCH/cache-key-home"
        source "$PLUGIN_ROOT/scripts/statusline/workspace.sh"
        source "$PLUGIN_ROOT/scripts/statusline/cache.sh"
        if detect_statusline_workspace "$key_start"; then
            printf '%s %s' "$STATUSLINE_WORKSPACE_ROOT" \
                "$(statusline_cache_path "$STATUSLINE_WORKSPACE_ROOT" bgp)"
        else
            printf 'none'
        fi
    )"
    py_key="$(
        env -u PANTHER_IVY_STATUSLINE_CACHE_PATH \
        PANTHER_IVY_STATUSLINE_CACHE_ROOT="$SCRATCH/cache-key-home" \
        STATUSLINE_HOOK_DIR="$PLUGIN_ROOT/hooks/scripts" \
        "${TEST_PYTHON:-python3}" - "$key_start" bgp <<'PY'
import os, sys
sys.path.insert(0, os.environ["STATUSLINE_HOOK_DIR"])
from lib.statusline_cache import cache_path_for, workspace_root_for
key = workspace_root_for(sys.argv[1])
print("none" if key is None else f"{key} {cache_path_for(str(key), sys.argv[2])}", end="")
PY
    )"
    if [ "$key_want" = "found" ]; then
        key_ok=""
        [ "${sh_key%% *}" = "$KEY_REAL" ] && [ "$sh_key" = "$py_key" ] && key_ok=1
    else
        key_ok=""
        [ "$sh_key" = "none" ] && [ "$py_key" = "none" ] && key_ok=1
    fi
    if [ -z "$key_ok" ]; then
        root_key_fail="$root_key_fail
    $key_want $key_start: shell=$sh_key python=$py_key"
    fi
done
rm -rf "$KEY_NONE"
if [ -z "$root_key_fail" ]; then
    PASS=$((PASS + 1))
    echo "  ok   renderer and writers find the same Workspace root from any start"
else
    FAIL=$((FAIL + 1))
    echo "  FAIL renderer and writers find the same Workspace root from any start$root_key_fail"
fi

# A standalone Ivy project -- `protocol-testing/` in a directory not named
# `panther_ivy` -- gets a bar (ticket 18, 09 Q5): the renderer no longer
# checks the name, so it no longer hands such a project to the global line.
STANDALONE="$SCRATCH/my-models"
mkdir -p "$STANDALONE/protocol-testing/coap"
printf '{"cwd":"%s","session_id":"standalone-18"}' \
    "$STANDALONE/protocol-testing/coap" > "$SCRATCH/stdin-standalone.json"
standalone_out="$(
    NO_COLOR=1 \
    PANTHER_IVY_STATUSLINE_CACHE_PATH="$SCRATCH/standalone-none.json" \
    PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL" \
    PANTHER_IVY_STATUSLINE_MODE="ivy-only" \
    bash "$MAIN" < "$SCRATCH/stdin-standalone.json" 2>/dev/null | strip_ansi
)" || standalone_out="[exit $?]"
if [[ "$standalone_out" == *"[ivy: initializing]"* ]]; then
    PASS=$((PASS + 1))
    echo "  ok   a standalone Ivy project gets a bar"
else
    FAIL=$((FAIL + 1))
    printf '  FAIL a standalone Ivy project gets a bar\n    got: %s\n' "$standalone_out"
fi

echo "# partitioned cache: two files, one bar"
# `workflow` and `test_file` are per-protocol, filed in the selected group's
# partition (hook-review ticket 39, R2). `mcp` and `lsp` describe this
# session's own servers, filed in its Session folder's `statusline-session.json` whatever
# group is selected (statusline-renderer map, ticket 19, from ticket 10 Q9);
# until 19 they were workspace-wide, in `default/`. The renderer reads the group
# file and this session's file, and a missing one leaves only its own segments
# empty. `default/` keeps `workspace`, which no segment renders, so it is not
# read: its fixture below still holds an `mcp` written before 19, which must
# not reach the bar. These cases go through PANTHER_IVY_STATUSLINE_CACHE_ROOT
# rather than the CACHE_PATH override the cases above use, because that
# override collapses every file into one and so cannot see the split at all.
# Each root holds its own observability root, `<root>/obs`, for the session
# files, which run_root_case hands the renderer.
PART_ROOT="$SCRATCH/cache-partitioned"
# Hashed by real path, as the renderer keys the cache since ticket 18: a suite
# run from below a symlink (macOS's /tmp -> /private/tmp) otherwise seeds a
# digest the renderer never reads (found running the suite on a /tmp copy for
# ticket 19's mutation check).
WS_HASH="$(printf '%s' "$(cd "$FAKE_IVY" && pwd -P)" | shasum -a 1 | cut -c1-12)"
RUN_SESSION="obs/sessions/sess-run-case/statusline-session.json"
PEER_SESSION="obs/sessions/sess-run-peer/statusline-session.json"
mkdir -p "$PART_ROOT/$WS_HASH/default" "$PART_ROOT/$WS_HASH/bgp" \
    "$(dirname "$PART_ROOT/$RUN_SESSION")"
cat > "$PART_ROOT/$WS_HASH/default/statusline.json" <<EOF
{"version":1,
 "workspace":{"root":"$FAKE_IVY","detected_at":"$NOW_ISO"},
 "mcp":{"status":"down","last_error":"orphan","last_checked_at":"$NOW_ISO"}}
EOF
cp "$PID_DIR"/*.pid "$(dirname "$PART_ROOT/$RUN_SESSION")/"
cat > "$PART_ROOT/$RUN_SESSION" <<EOF
{"version":1,
 "selection":{"group":"bgp","set_by":"explicit"},
 "mcp":{"status":"up","latency_ms":34,"last_checked_at":"$NOW_ISO"},
 "lsp":{"status":"ready","last_checked_at":"$NOW_ISO"},
 "model":{"status":"ready","last_checked_at":"$NOW_ISO"}}
EOF
cat > "$PART_ROOT/$WS_HASH/bgp/statusline.json" <<EOF
{"version":1,
 "workflow":{"name":"verify","phase":"compile","started":"2026-01-01T00:00:00+00:00"},
 "test_file":{"basename":"frr_open.ivy","source":"workflow-focus"}}
EOF

# run_root_case NAME MODE CACHE_ROOT EXPECTED_SUBSTRING [UNEXPECTED_SUBSTRING]
# The stdin is $RUN_STDIN when set, else this suite's session, sess-run-case.
run_root_case() {
    local name="$1" mode="$2" root="$3" expect="$4" not_expect="${5:-}"
    local stdin="${RUN_STDIN:-$SCRATCH/stdin-run.json}"
    local output
    output="$(
        NO_COLOR=1 \
        PANTHER_IVY_STATUSLINE_CACHE_ROOT="$root" \
        IVY_OBSERVABILITY_DIR="$root/obs" \
        PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL" \
        PANTHER_IVY_STATUSLINE_MODE="$mode" \
        bash "$MAIN" < "$stdin" 2>/dev/null | strip_ansi
    )" || output="[exit $?]"
    if [[ "$output" != *"$expect"* ]]; then
        FAIL=$((FAIL + 1))
        printf '  FAIL %s\n    expected substring: %s\n    got: %s\n' "$name" "$expect" "$output"
        return
    fi
    if [ -n "$not_expect" ] && [[ "$output" == *"$not_expect"* ]]; then
        FAIL=$((FAIL + 1))
        printf '  FAIL %s\n    should not contain: %s\n    got: %s\n' "$name" "$not_expect" "$output"
        return
    fi
    PASS=$((PASS + 1))
    printf '  ok   %s\n' "$name"
}

run_root_case "server segments come from this session's file while bgp is selected" \
    "ivy-only" "$PART_ROOT" \
    "🐍 bgp · wf:verify:compile · S:case · lsp:ready · mcp:up 34ms · model:ready · test:frr_open.ivy" \
    "mcp:down"

# Another session of the same workspace reads its own file: two sessions, two
# bars (ticket 19's done-when). Its server is down -- its PID file names a dead
# process (ticket 22) -- and this suite's is up.
write_pid_file sess-run-peer "$DEAD_PID"
mkdir -p "$(dirname "$PART_ROOT/$PEER_SESSION")"
cat > "$PART_ROOT/$PEER_SESSION" <<EOF
{"version":1,
 "mcp":{"status":"down","last_error":"died","last_checked_at":"$NOW_ISO"},
 "lsp":{"status":"ready","last_checked_at":"$NOW_ISO"}}
EOF
sed 's|}$|,"session_id":"sess-run-peer"}|' "$SCRATCH/stdin.json" > "$SCRATCH/stdin-peer.json"
RUN_STDIN="$SCRATCH/stdin-peer.json" run_root_case \
    "another session's bar shows its own server" \
    "ivy-only" "$PART_ROOT" \
    "S:peer · lsp:ready · mcp:down ⚠" "mcp:up"

# No session on stdin: no session file, so both server segments are `?` (10
# Q9/Q11) -- and default/'s pre-19 `mcp` is not read in their place.
# With no session there is no selection either: the default partition, whose
# fixture holds no workflow, so `wf:—`.
RUN_STDIN="$SCRATCH/stdin.json" run_root_case \
    "a stdin naming no session renders both server segments ?" \
    "ivy-only" "$PART_ROOT" \
    "wf:— · lsp:? · mcp:?" "mcp:down"

# `unknown` is what the writers record when they cannot tell (10 Q3): `?`.
UNKNOWN_ROOT="$SCRATCH/cache-unknown"
mkdir -p "$(dirname "$UNKNOWN_ROOT/$RUN_SESSION")"
cp "$PID_DIR"/*.pid "$(dirname "$UNKNOWN_ROOT/$RUN_SESSION")/"
cat > "$UNKNOWN_ROOT/$RUN_SESSION" <<EOF
{"version":1,
 "mcp":{"status":"unknown","last_checked_at":"$NOW_ISO"},
 "lsp":{"status":"ready","last_checked_at":"$NOW_ISO"}}
EOF
run_root_case "an unknown mcp renders ?" \
    "ivy-only" "$UNKNOWN_ROOT" \
    "lsp:ready · mcp:?" "mcp:unknown"

# This session's file only: the server segments still render, the workflow one
# empties.
SESSION_ONLY_ROOT="$SCRATCH/cache-session-only"
mkdir -p "$(dirname "$SESSION_ONLY_ROOT/$RUN_SESSION")"
cp "$PID_DIR"/*.pid "$(dirname "$SESSION_ONLY_ROOT/$RUN_SESSION")/"
cp "$PART_ROOT/$RUN_SESSION" "$SESSION_ONLY_ROOT/$RUN_SESSION"
run_root_case "this session's file alone renders the server segments" \
    "ivy-only" "$SESSION_ONLY_ROOT" \
    "mcp:up 34ms" "[ivy: initializing]"
run_root_case "this session's file alone leaves the workflow segment empty" \
    "ivy-only" "$SESSION_ONLY_ROOT" \
    "wf:—" "test:frr_open.ivy"

# Group file only: the workflow segments still render. With no session file
# there is no selection, so the group file read is the default partition's.
GROUP_ONLY_ROOT="$SCRATCH/cache-group-only"
mkdir -p "$GROUP_ONLY_ROOT/$WS_HASH/default"
cp "$PART_ROOT/$WS_HASH/bgp/statusline.json" \
    "$GROUP_ONLY_ROOT/$WS_HASH/default/statusline.json"
run_root_case "group file alone renders the workflow segments" \
    "ivy-only" "$GROUP_ONLY_ROOT" \
    "wf:verify:compile" "[ivy: initializing]"

# Neither file: the cold-start visual, and only then.
run_root_case "neither file shows the initializing token" \
    "ivy-only" "$SCRATCH/cache-empty" \
    "[ivy: initializing]"

# An unreadable partition blanks only its own half (statusline-renderer map,
# ticket 06 Q1/Q4, landed by 13): the `[ivy: cache error]` token stands where
# that file's segments would be, and the healthy file still renders. A wrong
# or absent `version` counts as unreadable, as it does for the writers'
# `_read_cache` (06 Q5).
make_root() {  # make_root NAME SESSION_BODY GROUP_BODY  ("-" = copy the healthy one)
    local root="$SCRATCH/$1"
    mkdir -p "$(dirname "$root/$RUN_SESSION")" "$root/$WS_HASH/bgp"
    cp "$PID_DIR"/*.pid "$(dirname "$root/$RUN_SESSION")/"
    if [ "$2" = "-" ]; then
        cp "$PART_ROOT/$RUN_SESSION" "$root/$RUN_SESSION"
    else
        printf '%s' "$2" > "$root/$RUN_SESSION"
    fi
    if [ "$3" = "-" ]; then
        cp "$PART_ROOT/$WS_HASH/bgp/statusline.json" "$root/$WS_HASH/bgp/statusline.json"
    else
        printf '%s' "$3" > "$root/$WS_HASH/bgp/statusline.json"
    fi
    echo "$root"
}
# The session's file also carries its `selection`, so a corrupt one loses the
# selected group with the server segments: the default partition is read, and
# its fixture holds no workflow.
CORRUPT_SESSION_ROOT="$(make_root cache-corrupt-session 'not json' -)"
run_root_case "a corrupt session file blanks the server segments and the selection" \
    "ivy-only" "$CORRUPT_SESSION_ROOT" \
    "wf:— · S:case · [ivy: cache error]" "mcp:"
run_root_case "a corrupt session file blanks the model segment too" \
    "ivy-only" "$CORRUPT_SESSION_ROOT" \
    "S:case · [ivy: cache error]" "model:"
CORRUPT_GROUP_ROOT="$(make_root cache-corrupt-group - 'not json')"
run_root_case "corrupt group file blanks only the workflow segments" \
    "ivy-only" "$CORRUPT_GROUP_ROOT" \
    "🐍 bgp · [ivy: cache error] · S:case · lsp:ready · mcp:up 34ms" "wf:"
CORRUPT_BOTH_ROOT="$(make_root cache-corrupt-both 'not json' 'not json')"
# A corrupt session file selects nothing, so the group file read is default's.
mkdir -p "$CORRUPT_BOTH_ROOT/$WS_HASH/default"
printf 'not json' > "$CORRUPT_BOTH_ROOT/$WS_HASH/default/statusline.json"
run_root_case "both files corrupt show the single cache-error token" \
    "ivy-only" "$CORRUPT_BOTH_ROOT" \
    "[ivy: cache error]" "wf:"
WRONG_VERSION_ROOT="$(make_root cache-wrong-version \
    "{\"version\":2,\"mcp\":{\"status\":\"up\",\"last_checked_at\":\"$NOW_ISO\"},\"lsp\":{\"status\":\"ready\",\"last_checked_at\":\"$NOW_ISO\"}}" -)"
run_root_case "a wrong-version session file is unreadable too" \
    "ivy-only" "$WRONG_VERSION_ROOT" \
    "S:case · [ivy: cache error]" "mcp:up"

echo "# the ticket this session holds"
# The `claim` Session section names the tickets this session holds, as a list
# of {source, where, id}. The bar shows the first as `tk:<where>/<id>`, right
# after the session badge, and ` +N` when the list holds N more. Holding none
# is the ordinary state, so the token is hidden then and never reads `tk:?`.
#
# claim_session CLAIM_JSON: a healthy session file that also carries CLAIM_JSON
# as its `claim`.
claim_session() {
    printf '{"version":1,"selection":{"group":"bgp","set_by":"explicit"},"mcp":{"status":"up","latency_ms":34,"last_checked_at":"%s"},"lsp":{"status":"ready","last_checked_at":"%s"},"model":{"status":"ready","last_checked_at":"%s"},"claim":%s}' \
        "$NOW_ISO" "$NOW_ISO" "$NOW_ISO" "$1"
}
ONE_TICKET='{"tickets":[{"source":"wayfinder","where":"route-audit","id":"07"}]}'
CLAIM_ONE_ROOT="$(make_root cache-claim-one "$(claim_session "$ONE_TICKET")" -)"
run_root_case "a held ticket shows right after the session badge" \
    "ivy-only" "$CLAIM_ONE_ROOT" \
    "🐍 bgp · wf:verify:compile · S:case · tk:route-audit/07 · lsp:ready · mcp:up 34ms · model:ready · test:frr_open.ivy"
run_root_case "a held ticket shows beside the global too" \
    "suppress-overlaps" "$CLAIM_ONE_ROOT" \
    "│ 🐍 bgp · wf:verify:compile · S:case · tk:route-audit/07 · lsp:ready"

# The first entry is the one shown; the number is printed as stored, so `07`
# keeps its zero.
CLAIM_SEVERAL_ROOT="$(make_root cache-claim-several "$(claim_session \
    '{"tickets":[{"source":"wayfinder","where":"route-audit","id":"07"},{"source":"wayfinder","where":"route-audit","id":"108"},{"source":"wayfinder","where":"timer-review","id":"12"}]}')" -)"
run_root_case "several held tickets show the first and count the rest" \
    "ivy-only" "$CLAIM_SEVERAL_ROOT" \
    "S:case · tk:route-audit/07 +2 · lsp:ready"

run_root_case "a session that holds no ticket shows no ticket token" \
    "ivy-only" "$PART_ROOT" \
    "S:case · lsp:ready" "tk:"
CLAIM_EMPTY_ROOT="$(make_root cache-claim-empty "$(claim_session '{"tickets":[]}')" -)"
run_root_case "an empty ticket list hides the token" \
    "ivy-only" "$CLAIM_EMPTY_ROOT" \
    "S:case · lsp:ready · mcp:up 34ms" "tk:"

# The map name is cut to 20 characters with `…`, as `test:` cuts a file name.
CLAIM_LONG_ROOT="$(make_root cache-claim-long "$(claim_session \
    '{"tickets":[{"source":"wayfinder","where":"a-map-name-longer-than-twenty","id":"07"}]}')" -)"
run_root_case "a map name longer than 20 characters is cut with an ellipsis" \
    "ivy-only" "$CLAIM_LONG_ROOT" \
    "S:case · tk:a-map-name-longer-t…/07 · lsp:ready"
CLAIM_TWENTY_ROOT="$(make_root cache-claim-twenty "$(claim_session \
    '{"tickets":[{"source":"wayfinder","where":"exactly-twenty-chars","id":"07"}]}')" -)"
run_root_case "a map name of exactly 20 characters is not cut" \
    "ivy-only" "$CLAIM_TWENTY_ROOT" \
    "S:case · tk:exactly-twenty-chars/07 · lsp:ready" "…"

# A `claim` of any other shape hides the token and leaves this session's other
# segments as they are: it must not make the file unreadable. In turn: not an
# object (twice), `tickets` not a list, an entry that is not an object, an
# entry with no `id`, one with no `where`, an `id` that is not a string, and a
# `where` that is not a string.
shape_n=0
for shape in '"held"' 'null' \
    '{"tickets":{"where":"route-audit","id":"07"}}' \
    '{"tickets":["route-audit/07"]}' \
    '{"tickets":[{"source":"wayfinder","where":"route-audit"}]}' \
    '{"tickets":[{"source":"wayfinder","id":"07"}]}' \
    '{"tickets":[{"source":"wayfinder","where":"route-audit","id":7}]}' \
    '{"tickets":[{"source":"wayfinder","where":7,"id":"07"}]}'; do
    shape_n=$((shape_n + 1))
    SHAPE_ROOT="$(make_root "cache-claim-shape-$shape_n" "$(claim_session "$shape")" -)"
    run_root_case "a claim of the wrong shape hides the token ($shape_n)" \
        "ivy-only" "$SHAPE_ROOT" \
        "S:case · lsp:ready · mcp:up 34ms · model:ready" "tk:"
done

# An unreadable session file leaves the token out with its other segments.
CLAIM_WRONG_VERSION_ROOT="$(make_root cache-claim-wrong-version \
    "{\"version\":2,\"lsp\":{\"status\":\"ready\"},\"claim\":$ONE_TICKET}" -)"
run_root_case "a wrong-version session file shows no ticket token" \
    "ivy-only" "$CLAIM_WRONG_VERSION_ROOT" \
    "S:case · [ivy: cache error]" "tk:"
run_root_case "a corrupt session file shows no ticket token" \
    "ivy-only" "$CORRUPT_SESSION_ROOT" \
    "S:case · [ivy: cache error]" "tk:"

# The token is this session's own: a `claim` in the group file is nobody's, and
# another session's ticket shows on that session's bar alone.
CLAIM_GROUP_ROOT="$(make_root cache-claim-group - \
    "{\"version\":1,\"workflow\":{\"name\":\"verify\",\"phase\":\"compile\"},\"claim\":$ONE_TICKET}")"
run_root_case "a claim in the group file is not this session's" \
    "ivy-only" "$CLAIM_GROUP_ROOT" \
    "wf:verify:compile · S:case · lsp:ready" "tk:"
PEER_ONLY_ROOT="$(make_root cache-claim-peer-only - -)"
mkdir -p "$(dirname "$PEER_ONLY_ROOT/$PEER_SESSION")"
claim_session '{"tickets":[{"source":"wayfinder","where":"timer-review","id":"12"}]}' \
    > "$PEER_ONLY_ROOT/$PEER_SESSION"
run_root_case "a peer's ticket does not show on this session's bar" \
    "ivy-only" "$PEER_ONLY_ROOT" \
    "S:case · lsp:ready" "tk:"

echo "# the specialist this session dispatched last"
# The `specialist` Session section names the specialist dispatched last in this
# session and the agents running. The bar shows `sp:<name>` right after the
# workflow, with `▸` while that specialist runs and ` +N` for the other
# specialists running. A session that dispatched none shows no token, never
# `sp:?`.
#
# specialist_session SPECIALIST_JSON: a healthy session file that also carries
# SPECIALIST_JSON as its `specialist`.
specialist_session() {
    printf '{"version":1,"selection":{"group":"bgp","set_by":"explicit"},"mcp":{"status":"up","latency_ms":34,"last_checked_at":"%s"},"lsp":{"status":"ready","last_checked_at":"%s"},"model":{"status":"ready","last_checked_at":"%s"},"specialist":%s}' \
        "$NOW_ISO" "$NOW_ISO" "$NOW_ISO" "$1"
}
SP_STOPPED='{"agent":"ivy-refiner-agent","running":[]}'
SP_RUNNING='{"agent":"ivy-refiner-agent","running":[{"id":"a1","agent":"ivy-refiner-agent"}]}'
SP_OTHER='{"agent":"ivy-builder-agent","running":[{"id":"a1","agent":"ivy-reviewer-agent"}]}'
SP_BOTH='{"agent":"ivy-builder-agent","running":[{"id":"a1","agent":"ivy-reviewer-agent"},{"id":"a2","agent":"ivy-builder-agent"}]}'
SP_META='{"agent":"ivy-meta-agent","running":[{"id":"a1","agent":"ivy-meta-agent"}]}'

SP_STOPPED_ROOT="$(make_root cache-sp-stopped "$(specialist_session "$SP_STOPPED")" -)"
run_root_case "the specialist dispatched last shows right after the workflow" \
    "ivy-only" "$SP_STOPPED_ROOT" \
    "🐍 bgp · wf:verify:compile · sp:refiner · S:case · lsp:ready · mcp:up 34ms · model:ready · test:frr_open.ivy"
SP_RUNNING_ROOT="$(make_root cache-sp-running "$(specialist_session "$SP_RUNNING")" -)"
run_root_case "a specialist that runs is marked" \
    "ivy-only" "$SP_RUNNING_ROOT" \
    "wf:verify:compile · sp:refiner▸ · S:case"
run_root_case "a specialist that runs is marked beside the global too" \
    "suppress-overlaps" "$SP_RUNNING_ROOT" \
    "│ 🐍 bgp · wf:verify:compile · sp:refiner▸ · S:case"
SP_OTHER_ROOT="$(make_root cache-sp-other "$(specialist_session "$SP_OTHER")" -)"
run_root_case "another specialist running is counted, and the named one is not marked" \
    "ivy-only" "$SP_OTHER_ROOT" \
    "wf:verify:compile · sp:builder +1 · S:case"
SP_BOTH_ROOT="$(make_root cache-sp-both "$(specialist_session "$SP_BOTH")" -)"
run_root_case "the named specialist running and another counted" \
    "ivy-only" "$SP_BOTH_ROOT" \
    "wf:verify:compile · sp:builder▸ +1 · S:case"
SP_META_ROOT="$(make_root cache-sp-meta "$(specialist_session "$SP_META")" -)"
run_root_case "the maintainer command's agent is named too" \
    "ivy-only" "$SP_META_ROOT" \
    "wf:verify:compile · sp:meta▸ · S:case"
run_root_case "a session that dispatched no specialist shows no token" \
    "ivy-only" "$PART_ROOT" \
    "wf:verify:compile · S:case · lsp:ready" "· sp:"

# A `specialist` of any other shape hides the token and leaves this session's
# other segments as they are: not an object (twice), a name that is not a
# string, no name, and an empty name with an entry running.
shape_n=0
for shape in '"refiner"' 'null' '{"agent":7,"running":[]}' '{"running":[]}' \
    '{"agent":"","running":[{"id":"a1","agent":""}]}'; do
    shape_n=$((shape_n + 1))
    SHAPE_ROOT="$(make_root "cache-sp-shape-$shape_n" "$(specialist_session "$shape")" -)"
    run_root_case "a specialist of the wrong shape hides the token ($shape_n)" \
        "ivy-only" "$SHAPE_ROOT" \
        "S:case · lsp:ready · mcp:up 34ms · model:ready" "· sp:"
done
# A running list of the wrong shape, or an entry of the wrong shape, marks and
# counts nothing; the name still shows.
shape_n=0
for shape in '{"agent":"ivy-refiner-agent","running":"a1"}' \
    '{"agent":"ivy-refiner-agent","running":[{"id":1,"agent":"ivy-refiner-agent"}]}' \
    '{"agent":"ivy-refiner-agent","running":["a1"]}'; do
    shape_n=$((shape_n + 1))
    SHAPE_ROOT="$(make_root "cache-sp-running-shape-$shape_n" "$(specialist_session "$shape")" -)"
    run_root_case "a running list of the wrong shape marks nothing ($shape_n)" \
        "ivy-only" "$SHAPE_ROOT" \
        "wf:verify:compile · sp:refiner · S:case · lsp:ready" "▸"
done

# An unreadable session file leaves the token out with its other segments, and
# a `specialist` in the group file is nobody's.
SP_WRONG_VERSION_ROOT="$(make_root cache-sp-wrong-version \
    "{\"version\":2,\"lsp\":{\"status\":\"ready\"},\"specialist\":$SP_RUNNING}" -)"
run_root_case "a wrong-version session file shows no specialist token" \
    "ivy-only" "$SP_WRONG_VERSION_ROOT" \
    "S:case · [ivy: cache error]" "· sp:"
SP_GROUP_ROOT="$(make_root cache-sp-group - \
    "{\"version\":1,\"workflow\":{\"name\":\"verify\",\"phase\":\"compile\"},\"specialist\":$SP_RUNNING}")"
run_root_case "a specialist in the group file is not this session's" \
    "ivy-only" "$SP_GROUP_ROOT" \
    "wf:verify:compile · S:case · lsp:ready" "· sp:"
RUN_STDIN="$SCRATCH/stdin-peer.json" run_root_case \
    "another session's bar shows its own ticket" \
    "ivy-only" "$PEER_ONLY_ROOT" \
    "S:peer · tk:timer-review/12 · lsp:ready"
# No session: no session file and no selection, and this root has no default
# partition, so only the initializing token renders.
RUN_STDIN="$SCRATCH/stdin.json" run_root_case \
    "a stdin naming no session shows no ticket token" \
    "ivy-only" "$CLAIM_ONE_ROOT" \
    "[ivy: initializing]" "tk:"

# The group name `sessions` is reserved (plan-time ruling P6): the session
# files' directory sits beside the partitions, so such a selection is filed,
# and read, as `default`.
RESERVED_ROOT="$SCRATCH/cache-reserved"
mkdir -p "$RESERVED_ROOT/$WS_HASH/default" "$(dirname "$RESERVED_ROOT/$RUN_SESSION")"
printf '{"version":1,"selection":{"group":"sessions","set_by":"explicit"}}' \
    > "$RESERVED_ROOT/$RUN_SESSION"
printf '{"version":1,"workflow":{"name":"from-default","phase":"x"}}' \
    > "$RESERVED_ROOT/$WS_HASH/default/statusline.json"
run_root_case "a selection named sessions reads the default partition" \
    "ivy-only" "$RESERVED_ROOT" \
    "wf:from-default:x" "🐍 sessions"

# A corrupt current-test file stays silent (06 Q6): the segment falls back
# to the shared test_file, no token.
printf 'not json' > "$SCRATCH/current-test-corrupt.json"
output_ctc="$(render_current_test "$SCRATCH/cache-healthy.json" "$SCRATCH/current-test-corrupt.json")"
if [[ "$output_ctc" == *"test:frr_open.ivy"* ]] && [[ "$output_ctc" != *"cache error"* ]]; then
    PASS=$((PASS + 1))
    echo "  ok   a corrupt current-test file falls back silently"
else
    FAIL=$((FAIL + 1))
    echo "  FAIL a corrupt current-test file falls back silently"
    echo "    got: $output_ctc"
fi

echo "# spawn ratchet"
# What a render costs is counted, not timed (statusline-renderer map, ticket 11
# Q4/Q5, landed by 23): a wall-clock cap on a loaded machine measures the load.
# PATH shims log every exec of the commands a render spawns -- jq, python3,
# shasum and cut, which 11 named, and dirname, one per level of the workspace
# walk -- and each case asserts the count per command for one render, per mode.
# Per command and not a total, because trading a jq (11 ms, ticket 03) for a
# python3 (41 ms) raises the cost and leaves a total unchanged.
#
# The pin moves down only on purpose: a landing that lowers a count lowers the
# pin in the same commit, and one that raises a count says why in its own
# commit, which re-pins it. The fixture is a healthy render as Claude Code runs
# it: the real hashed cache layout (no path override), the group file, this
# session's file and current-test file, this session's server alive, and a non-idle
# PROJECT.md in the selected protocol.
SHIM_DIR="$SCRATCH/shims"
mkdir -p "$SHIM_DIR"
for shim_cmd in jq python3 shasum cut dirname; do
    shim_real="$(command -v "$shim_cmd")"
    printf '#!/bin/sh\necho %s >> "$SHIM_LOG"\nexec %s "$@"\n' \
        "$shim_cmd" "$shim_real" > "$SHIM_DIR/$shim_cmd"
    chmod +x "$SHIM_DIR/$shim_cmd"
done
RATCHET_ROOT="$SCRATCH/cache-ratchet"
cp -R "$PART_ROOT" "$RATCHET_ROOT"
printf '{"version":1,"groups":{"bgp":{"test_file":{"basename":"frr_open.ivy","path":""}}}}' \
    > "$RATCHET_ROOT/obs/sessions/sess-run-case/statusline-current-test.json"
cat > "$FAKE_IVY/protocol-testing/bgp/PROJECT.md" <<'EOF'
---
protocol: bgp
version: rfc4271
mode: build
phase: phase-4-core-stack
journal_pointer: .panther-ivy/workflow-journal.yaml#null
last_verify:
  status: NOT_RUN
  timestamp: null
  isolate: null
rfc_sections_covered: []
open_counterexamples: []
last_iut_run: null
---
EOF

# spawn_counts LOG: "jq=N python3=N shasum=N cut=N dirname=N", from a shim log
# whose lines each start with the command's name.
spawn_counts() {
    local log="$1" cmd n line out=""
    for cmd in jq python3 shasum cut dirname; do
        n=0
        while IFS= read -r line; do
            [ "${line%% *}" = "$cmd" ] && n=$((n + 1))
        done < "$log"
        out="$out${out:+ }$cmd=$n"
    done
    printf '%s' "$out"
}

# ratchet_case NAME MODE PIN EXPECTED_SUBSTRING [UNEXPECTED_SUBSTRING]
ratchet_case() {
    local name="$1" mode="$2" pin="$3" expect="$4" not_expect="${5:-}"
    local log="$SCRATCH/spawns-$mode.log" output counts
    : > "$log"
    output="$(
        NO_COLOR=1 \
        PATH="$SHIM_DIR:$PATH" SHIM_LOG="$log" \
        PANTHER_IVY_STATUSLINE_CACHE_ROOT="$RATCHET_ROOT" \
        IVY_OBSERVABILITY_DIR="$RATCHET_ROOT/obs" \
        PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL" \
        PANTHER_IVY_STATUSLINE_MODE="$mode" \
        bash "$MAIN" < "$SCRATCH/stdin-run.json" 2>/dev/null | strip_ansi
    )"
    counts="$(spawn_counts "$log")"
    if [[ "$output" != *"$expect"* ]]; then
        FAIL=$((FAIL + 1))
        printf '  FAIL %s\n    expected substring: %s\n    got: %s\n' "$name" "$expect" "$output"
    elif [ -n "$not_expect" ] && [[ "$output" == *"$not_expect"* ]]; then
        FAIL=$((FAIL + 1))
        printf '  FAIL %s\n    should not contain: %s\n    got: %s\n' "$name" "$not_expect" "$output"
    elif [ "$counts" != "$pin" ]; then
        FAIL=$((FAIL + 1))
        printf '  FAIL %s\n    spawned: %s\n    pinned:  %s\n' "$name" "$counts" "$pin"
        printf '    a lower count lowers the pin; a higher one is a cost increase, re-pinned only in its own commit\n'
    else
        PASS=$((PASS + 1))
        printf '  ok   %s (%s)\n' "$name" "$counts"
    fi
}

# Pinned 2026-10-03 at plugin 02b039a, before 23's cuts: five jq passes (the
# stdin, the selection, this session's file, the group file, the overlay -- now
# this session's current-test file), one
# python3 (render-mode-phase.py), three `printf | shasum | cut` path digests,
# and dirname once for main.sh's own directory plus once per walk level. The
# fake global spawns none of the counted commands, so the two modes agree.
#
# python3 0: the Mode/Phase segment is gone (23's plan-time ruling P1, amending
# 11 Q2) -- it showed the active-workflow flag that `wf:` already shows -- and
# with it the one python a render ran. The non-idle PROJECT.md stays in the
# fixture so that a segment reading it again would show here.
#
# shasum 1, cut 0: the Workspace root is hashed once per render, for the group
# file, cut to its twelve characters by parameter expansion (11 Q2, landed by 23
# site 2). This session's two files are in its Session folder, found by a walk
# that takes each parent by parameter expansion, so it adds no dirname either.
ratchet_case "an ivy-only render spawns what its pin allows" "ivy-only" \
    "jq=5 python3=0 shasum=1 cut=0 dirname=3" \
    "🐍 bgp · wf:verify:compile · S:case" "Mode:"
ratchet_case "a render with the global spawns what its pin allows" "suppress-overlaps" \
    "jq=5 python3=0 shasum=1 cut=0 dirname=3" \
    "│ 🐍 bgp · wf:verify:compile · S:case" "Mode:"

# A held ticket costs no spawn: its values come out of the jq pass this
# session's file already gets, so both pins hold with the token on the bar.
# The fixture's own session file is put back for the cases that follow.
cp "$RATCHET_ROOT/$RUN_SESSION" "$SCRATCH/ratchet-session.json"
claim_session "$ONE_TICKET" > "$RATCHET_ROOT/$RUN_SESSION"
ratchet_case "an ivy-only render with a held ticket spawns the same" "ivy-only" \
    "jq=5 python3=0 shasum=1 cut=0 dirname=3" \
    "S:case · tk:route-audit/07 · lsp:ready"
ratchet_case "a render with the global and a held ticket spawns the same" "suppress-overlaps" \
    "jq=5 python3=0 shasum=1 cut=0 dirname=3" \
    "S:case · tk:route-audit/07 · lsp:ready"
# So does the specialist: its three values come out of the same pass.
specialist_session "$SP_BOTH" > "$RATCHET_ROOT/$RUN_SESSION"
ratchet_case "an ivy-only render with a specialist spawns the same" "ivy-only" \
    "jq=5 python3=0 shasum=1 cut=0 dirname=3" \
    "wf:verify:compile · sp:builder▸ +1 · S:case"
ratchet_case "a render with the global and a specialist spawns the same" "suppress-overlaps" \
    "jq=5 python3=0 shasum=1 cut=0 dirname=3" \
    "wf:verify:compile · sp:builder▸ +1 · S:case"
cp "$SCRATCH/ratchet-session.json" "$RATCHET_ROOT/$RUN_SESSION"
rm -f "$FAKE_IVY/protocol-testing/bgp/PROJECT.md"

echo "# the global runs beside the Ivy half"
# The global statusline is started before the Ivy segments are built and
# collected after them, so a render costs the slower of the two, not their sum
# (statusline-renderer map, ticket 11 Q3, landed by 23 site 3). Checked by
# order, not by clock: this case's global marks when it starts and when it
# ends, sleeping 2 s between, and its jq shim -- after the first call, the stdin
# read, which comes before the global starts -- waits for the start mark (5 s
# at most) and logs whether the end mark exists. Run beside the global, every
# later jq reads `started=y finished=n`; run after it, `finished=y`. A loaded
# machine only lengthens the wait, so it cannot fail the case by itself.
ORDER_SHIMS="$SCRATCH/shims-order"
mkdir -p "$ORDER_SHIMS"
printf '%s\n' '#!/bin/sh' \
    'if [ -s "$SHIM_LOG" ]; then' \
    '    i=0' \
    '    while [ ! -e "$GLOBAL_MARK.started" ] && [ "$i" -lt 100 ]; do sleep 0.05; i=$((i + 1)); done' \
    'fi' \
    's=n; f=n' \
    '[ -e "$GLOBAL_MARK.started" ] && s=y' \
    '[ -e "$GLOBAL_MARK.finished" ] && f=y' \
    'echo "jq started=$s finished=$f" >> "$SHIM_LOG"' \
    "exec $(command -v jq) \"\$@\"" > "$ORDER_SHIMS/jq"
chmod +x "$ORDER_SHIMS/jq"
ORDER_GLOBAL="$SCRATCH/fake-global-marked.sh"
printf '%s\n' '#!/usr/bin/env bash' \
    'cat >/dev/null' \
    ': > "$GLOBAL_MARK.started"' \
    'sleep 2' \
    ': > "$GLOBAL_MARK.finished"' \
    'echo "GLOBAL[marked]"' > "$ORDER_GLOBAL"
chmod +x "$ORDER_GLOBAL"
ORDER_LOG="$SCRATCH/order.log"
: > "$ORDER_LOG"
order_out="$(
    NO_COLOR=1 \
    PATH="$ORDER_SHIMS:$PATH" SHIM_LOG="$ORDER_LOG" GLOBAL_MARK="$SCRATCH/global" \
    PANTHER_IVY_STATUSLINE_CACHE_ROOT="$RATCHET_ROOT" \
    IVY_OBSERVABILITY_DIR="$RATCHET_ROOT/obs" \
    PANTHER_IVY_GLOBAL_STATUSLINE="$ORDER_GLOBAL" \
    PANTHER_IVY_STATUSLINE_GLOBAL_TIMEOUT=6 \
    PANTHER_IVY_STATUSLINE_MODE="suppress-overlaps" \
    bash "$MAIN" < "$SCRATCH/stdin-run.json" 2>/dev/null | strip_ansi
)"
order_bad=""
order_n=0
while IFS= read -r order_line; do
    order_n=$((order_n + 1))
    [ "$order_n" -eq 1 ] && continue
    [ "$order_line" = "jq started=y finished=n" ] || order_bad="$order_bad
      call $order_n: $order_line"
done < "$ORDER_LOG"
if [[ "$order_out" != *"GLOBAL[marked] │ 🐍 bgp · wf:verify:compile"* ]]; then
    FAIL=$((FAIL + 1))
    printf '  FAIL the Ivy half is built while the global runs\n    got: %s\n' "$order_out"
elif [ "$order_n" -lt 2 ] || [ -n "$order_bad" ]; then
    FAIL=$((FAIL + 1))
    printf '  FAIL the Ivy half is built while the global runs (%d jq calls)%s\n' \
        "$order_n" "$order_bad"
else
    PASS=$((PASS + 1))
    printf '  ok   the Ivy half is built while the global runs (%d jq calls)\n' "$order_n"
fi

echo "# one ordered list names the segments"
# The bar's segments are named once, in display order, and both the loop that
# sources each segment's file and the loop that renders it read that list. A
# copy of the renderer gets a stub segment appended to the list, and the stub
# must be sourced and rendered last. A copy in which the list's text is not
# found on exactly one line fails here instead of passing without a stub.
LIST_COPY="$SCRATCH/statusline-list-copy"
cp -R "$PLUGIN_ROOT/scripts/statusline" "$LIST_COPY"
printf '%s\n' 'render_stub() { printf "STUB"; }' > "$LIST_COPY/segments/stub.sh"
LIST_NAMES="protocol workflow specialist session claim lsp mcp model testfile"
list_lines="$(grep -c -- "$LIST_NAMES" "$LIST_COPY/main.sh")"
sed "s/$LIST_NAMES/$LIST_NAMES stub/" "$LIST_COPY/main.sh" > "$LIST_COPY/main.sh.new"
mv "$LIST_COPY/main.sh.new" "$LIST_COPY/main.sh"
stub_lines="$(grep -c -- "$LIST_NAMES stub" "$LIST_COPY/main.sh")"
write_cache "$SCRATCH/cache-list.json"
stage_session "$SCRATCH/obs-case" sess-run-case "$SCRATCH/cache-list.json"
list_out="$(
    NO_COLOR=1 \
    PANTHER_IVY_STATUSLINE_CACHE_PATH="$SCRATCH/cache-list.json" \
    IVY_OBSERVABILITY_DIR="$SCRATCH/obs-case" \
    PANTHER_IVY_GLOBAL_STATUSLINE="$FAKE_GLOBAL" \
    PANTHER_IVY_STATUSLINE_MODE="ivy-only" \
    bash "$LIST_COPY/main.sh" < "$SCRATCH/stdin-run.json" 2>/dev/null | strip_ansi
)"
if [ "$list_lines" != "1" ] || [ "$stub_lines" != "1" ]; then
    FAIL=$((FAIL + 1))
    printf '  FAIL a segment added to the ordered list is sourced and rendered\n'
    printf '    the list appears on %s line(s) of main.sh, and on %s after the append (want 1 and 1)\n' \
        "$list_lines" "$stub_lines"
elif [[ "$list_out" != *"test:frr_open.ivy · STUB"* ]]; then
    FAIL=$((FAIL + 1))
    printf '  FAIL a segment added to the ordered list is sourced and rendered\n'
    printf '    expected substring: test:frr_open.ivy · STUB\n    got: %s\n' "$list_out"
else
    PASS=$((PASS + 1))
    printf '  ok   a segment added to the ordered list is sourced and rendered\n'
fi

# --- Summary ---
echo
printf 'pass: %d, fail: %d\n' "$PASS" "$FAIL"
exit "$FAIL"
