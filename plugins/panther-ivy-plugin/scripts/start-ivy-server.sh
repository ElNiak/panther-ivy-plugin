#!/usr/bin/env bash
# Unified Ivy server launcher for both LSP and MCP modes.
#
# Usage:
#   start-ivy-server.sh --mode lsp        # Language Server Protocol (stdio)
#   start-ivy-server.sh --mode mcp        # Model Context Protocol (stdio, standalone)
#
# Both modes share workspace detection, ivy-lsp source resolution, the engine
# pin, PID tracking, and log setup. They differ in launch flags and workspace
# configuration.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=workspace-common.sh
source "$SCRIPT_DIR/workspace-common.sh"

# --- Parse arguments ---
MODE=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --mode) MODE="$2"; shift 2 ;;
        *)
            _write_text "Unknown argument: $1"$'\n' >&2 2>/dev/null || true
            exit 1
            ;;
    esac
done

if [[ "$MODE" != "lsp" && "$MODE" != "mcp" ]]; then
    _write_text "Usage: $0 --mode lsp|mcp"$'\n' >&2 2>/dev/null || true
    exit 1
fi

# --- Log setup ---
# The path of the log is final only once the session lookup below has
# answered: the session's own log when a session resolves, else the one file
# named here. Until then `log` keeps its lines in memory (launcher_log,
# workspace-common.sh) and they are written first into that log, so a launch
# leaves one log and never a second file holding only its first lines. An
# inherited IVY_LSP_LOG_FILE names the file of a launch with no session; with
# a session it receives nothing.
_IVY_LOG_DIR="${IVY_LSP_LOG_DIR:-/tmp}"
_IVY_LOG_TS="$(date +%Y-%m-%dT%H%M%S)"
_NO_SESSION_LOG="${IVY_LSP_LOG_FILE:-${_IVY_LOG_DIR}/ivy-${MODE}-${_IVY_LOG_TS}-$$.log}"
LOG_FILE=""

log() { launcher_log "[ivy-${MODE}] $*"; }

# A launcher that exits before its log is open still leaves what it logged, in
# the file a launch with no session writes; nothing is created when no line
# was kept. Once this launcher has written its PID file, the same exit removes
# that file (see where the PID file is written); the heartbeat stays. The PID
# file is tracked in a variable of this script, never read from the
# environment: an inherited IVY_PID_FILE names another process's file.
_OWN_PID_FILE=""
_on_launcher_exit() {
    if [ -z "$LOG_FILE" ] && [ -n "$_LAUNCHER_HELD_LINES" ]; then
        { _can_append "$_NO_SESSION_LOG" && open_launcher_log "$_NO_SESSION_LOG"; } 2>/dev/null || true
    fi
    if [ -n "$_OWN_PID_FILE" ]; then
        rm -f "$_OWN_PID_FILE" 2>/dev/null
    fi
}
trap _on_launcher_exit EXIT

# --- Workspace detection ---
# Use the IVY_WORKSPACE_ROOT handed to this launch if it names a folder (avoids re-detection)
if [ -n "${IVY_WORKSPACE_ROOT:-}" ] && [ -d "$IVY_WORKSPACE_ROOT" ]; then
    DETECTED_ROOT="$IVY_WORKSPACE_ROOT"
    if [ -d "$DETECTED_ROOT/protocol-testing" ]; then
        DETECTED_TYPE="panther"
        panther_ivy_dir="$DETECTED_ROOT"
    else
        DETECTED_TYPE="standalone"
    fi
else
    detect_ivy_workspace
fi

# --- Prepend PANTHER venv to PATH ---
# panther_ivy_dir is <PANTHER_ROOT>/panther/plugins/services/testers/panther_ivy.
# Strip that suffix to get the project root, then prepend its .venv/bin so
# subprocess calls (e.g., `panther run`) find the editable-installed CLI
# instead of hitting a pyenv shim or missing binary.
if [ "$DETECTED_TYPE" = "panther" ] && [ -n "${panther_ivy_dir:-}" ]; then
    _PANTHER_ROOT="${panther_ivy_dir%/panther/plugins/services/testers/panther_ivy}"
    if [ -d "${_PANTHER_ROOT}/.venv/bin" ] && ! code_may_be_planted "$_PANTHER_ROOT" "" .venv/bin; then
        export PATH="${_PANTHER_ROOT}/.venv/bin:${PATH}"
        log "Prepended PANTHER venv to PATH: ${_PANTHER_ROOT}/.venv/bin"
    fi
fi

if [ "$MODE" = "mcp" ]; then
    # MCP needs include/exclude paths for workspace scoping
    if [ "$DETECTED_TYPE" = "panther" ]; then
        if [ -f "$DETECTED_ROOT/.ivyworkspace" ]; then
            log "Found .ivyworkspace — deferring path config to Python marker detection"
        else
            export IVY_LSP_INCLUDE_PATHS="${IVY_LSP_INCLUDE_PATHS:-protocol-testing}"
            export IVY_LSP_EXCLUDE_PATHS="${IVY_LSP_EXCLUDE_PATHS:-submodules,test,doc,examples,notebooks,patches,ivy}"
        fi
    fi
fi

log "Detected workspace: $DETECTED_ROOT (type=$DETECTED_TYPE)"
# Ensure the Python detection (Step 1) uses the bash-detected root for both
# MCP and LSP modes.  Without this, LSP mode falls through to git-worktree
# heuristics that can resolve to the wrong worktree sibling.
export_workspace_root
[ "$MODE" = "mcp" ] && log "Include paths: ${IVY_LSP_INCLUDE_PATHS:-<none>}"
[ "$MODE" = "mcp" ] && log "Exclude paths: ${IVY_LSP_EXCLUDE_PATHS:-<none>}"

# Ensure IVY_SESSION_ID tracks the Claude session id.
# The id is bare and passed down (journal map ticket 11, landed by 19): a
# launcher that inherited IVY_SESSION_ID uses it, else the plugin's Python
# resolver decides in the one written order and this log line names the
# source, so the next reader observes what 11 had to infer. An unresolved id
# creates no session directory and exports nothing (the block below is gated
# on a non-empty id); the literal "unknown" is never an id.
if [ -n "${IVY_SESSION_ID:-}" ] && [ "${IVY_SESSION_ID}" != "unknown" ]; then
    _SESSION_ID_SOURCE="IVY_SESSION_ID"
elif resolve_session_id; then
    IVY_SESSION_ID="$RESOLVED_SESSION_ID"
    export IVY_SESSION_ID
    _SESSION_ID_SOURCE="$RESOLVED_SESSION_SOURCE"
else
    IVY_SESSION_ID=""
    _SESSION_ID_SOURCE="unresolved"
fi
# The id line is logged AFTER the redirection below, so it lands in the
# session directory's own log, where a reader of that directory looks for it.

# --- PID tracking for cleanup ---
# The PID file and the heartbeat live in the session's own Session folder,
# beside its logs, so IVY_OBSERVABILITY_DIR redirects them with everything
# else the session writes. A launch with no session of its own writes neither.

# Workspace-scoped hash: differentiates servers for different worktrees. It is
# taken over the root's real path, with no trailing slash, as the hooks take it
# (lib/server_evidence.py::root_workspace_hash): a root handed with a trailing
# slash or through a symlink would otherwise name its PID files with a hash
# that no reader of this root matches.
_WS_ROOT_REAL="$(cd "$DETECTED_ROOT" 2>/dev/null && pwd -P)" || _WS_ROOT_REAL="$DETECTED_ROOT"
# `shasum` comes with Perl and `sha256sum` with coreutils; a system may lack either, or
# have one that does not run, so the first that answers is taken.
_WS_HASH=""
for _checksum in "shasum -a 256" sha256sum; do
    _WS_HASH="$(printf '%s' "$_WS_ROOT_REAL" | $_checksum 2>/dev/null | cut -c1-12)" || _WS_HASH=""
    [ -z "$_WS_HASH" ] || break
done

# Session-scoped PID prefix: each Claude Code session gets its own PID
# namespace.  This prevents a second session on the same worktree from
# killing the first session's server (the root cause of MCP disconnects
# when multiple Claude Code instances share a worktree).
_SESSION_TAG="${IVY_SESSION_ID:-unknown}"
# An id read from the shared hint file names whichever session last started in
# this workspace, not necessarily this launch's. As a tag it let this launch end
# that session's live server and that session's restart end this one, so the
# PID file and the heartbeat take the shared "unknown" tag instead, so neither is
# written; the id still names the log folder, whose readers refuse a borrowed id
# on their own.
if [ "$_SESSION_ID_SOURCE" = "session file" ]; then
    _SESSION_TAG="unknown"
    log "Session id ${IVY_SESSION_ID} came from the shared hint file, which names the last session to start in this workspace; it names the log folder only, and no PID file or heartbeat is written under it"
fi
# With no hash no reader could tell which workspace a PID file belongs to, so this
# launch runs as one with no id of its own.
if [ -z "$_WS_HASH" ]; then
    _SESSION_TAG="unknown"
    log "Neither shasum nor sha256sum answers; the server runs, and this launch leaves no PID file, no heartbeat and no Language Server pointer"
fi
_PID_PREFIX="${MODE}-${_WS_HASH}-${_SESSION_TAG}"

# The engine rewrites the file IVY_PID_FILE names with its own pid, so an
# inherited one, which names another process's file, never reaches it. The
# PID file is written below, once the Session folder is known.
unset IVY_PID_FILE
SESSION_LOG_DIR=""
# Removes this launcher's own PID file if the script exits before its `exec`
# succeeds: a `set -e` failure between the write and the launch, or an `exec`
# that fails -- as it does in the launcher's tests, with no `uvx` on PATH. Once
# `exec` succeeds the bash process is replaced and the trap goes with it; the
# server's own cleanup is the Python atexit handler (__main__.py). The exit
# itself is handled by _on_launcher_exit, set at the top of this script so that
# it also covers an exit before this point; this line keeps the same removal on
# TERM and INT.
trap '[ -z "$_OWN_PID_FILE" ] || rm -f "$_OWN_PID_FILE" 2>/dev/null' TERM INT

# --- Session-aware log redirection ---
# The directory is the engine's answer, not this script's (journal map ticket
# 10, ruling 1, landed by 18): resolve_session_log_dir (workspace-common.sh)
# delegates to lib.hook_utils.resolve_log_dir, so IVY_OBSERVABILITY_DIR
# redirects the launcher's log and the debug trace along with the engine's
# events (ruling 2) and an isolated run leaves nothing in the live tree. The
# bash expression that stands in when the call fails is the one this block
# used to compute, and the library logs the failure with its error output.
#
# With no workspace above the start directory (type "fallback") the directory
# is the temp fallback folder the session's hooks use, and the engine is
# handed that folder's root as IVY_OBSERVABILITY_DIR. The engine resolves the
# folder of its own event files from IVY_WORKSPACE_ROOT, which here is only
# the start directory, and its own last resort is a different temp root; the
# explicit root is the one answer both sides take first, so every file of the
# session lands in one folder. A root the caller set is never replaced. The root
# is handed on also when that folder cannot be written: without it the engine
# would make a folder of its own in the start directory.
_HANDED_OBSERVABILITY_ROOT=""
if [ -n "${IVY_SESSION_ID:-}" ] && [ -n "${IVY_WORKSPACE_ROOT:-}" ]; then
    if resolve_session_log_dir "$IVY_SESSION_ID" "$DETECTED_TYPE"; then
        _SESSION_LOG_DIR_SOURCE="python resolver"
    else
        _SESSION_LOG_DIR_SOURCE="stand-in"
    fi
    SESSION_LOG_DIR="$RESOLVED_SESSION_LOG_DIR"
    if [ "$DETECTED_TYPE" = "fallback" ] && [ -z "${IVY_OBSERVABILITY_DIR:-}" ]; then
        export IVY_OBSERVABILITY_DIR="${SESSION_LOG_DIR%/sessions/*}"
        _HANDED_OBSERVABILITY_ROOT="$IVY_OBSERVABILITY_DIR"
    fi
    # A folder that cannot be made or written stops no launch: the server runs
    # as one with no session does, with one log and no PID file or heartbeat.
    if ! make_session_folder "$SESSION_LOG_DIR"; then
        log "Session folder $SESSION_LOG_DIR cannot be written; this launch leaves no PID file and no heartbeat there, and its log is elsewhere"
        SESSION_LOG_DIR=""
    fi
fi
if [ -n "$SESSION_LOG_DIR" ]; then
    # The PID file goes in the folder as soon as the folder is known, before
    # the log opens and before the python calls that choose the ivy-lsp source.
    # Claude Code starts this script and runs the SessionStart hooks at the same
    # moment, and the startup wait (hooks/scripts/mcp/indexing-wait.py) graces
    # up to 5 s for this session's log or PID file to appear (the whole budget
    # on a resume). `exec` keeps the PID, so the file names the server from here
    # on. The stale sweep below skips `$$`. A launch whose tag is "unknown"
    # writes none: nothing could tell its file from another such launch's.
    # The file is created and written in one step, so that it hardly ever stands
    # empty. The mask is set in a subshell: `exec` would hand another one to the
    # server. A PID that a full disk refuses comes out on the subshell's standard
    # output, so the whole block's is /dev/null and never the server's channel.
    if [ "$_SESSION_TAG" != "unknown" ]; then
        _OWN_PID_FILE="$SESSION_LOG_DIR/${_PID_PREFIX}-$$.pid"
        if (umask 077 && echo $$ > "$_OWN_PID_FILE") 2>/dev/null; then
            export IVY_PID_FILE="$_OWN_PID_FILE"
        else
            log "The PID file $_OWN_PID_FILE cannot be written; this launch leaves none"
            rm -f "$_OWN_PID_FILE" 2>/dev/null || true
            _OWN_PID_FILE=""
        fi
    fi >/dev/null

    open_log "${SESSION_LOG_DIR}/ivy-${MODE}-${_IVY_LOG_TS}-$$.log" "ivy-${MODE}" "$_IVY_LOG_TS"
    export IVY_LSP_LOG_FILE="$LOG_FILE"
    export IVY_LSP_DEBUG_LOG_PATH="${SESSION_LOG_DIR}/debug-trace.log"

    # A stand-in folder was logged, with its reason, when it was taken, and
    # open_log named the place of a log that is elsewhere.
    if [ "$_SESSION_LOG_DIR_SOURCE" = "python resolver" ] \
        && [ "${LOG_FILE%/*}" = "$SESSION_LOG_DIR" ]; then
        log "Log files redirected to session dir (python resolver): $SESSION_LOG_DIR"
    fi
else
    # No session, or no folder that can be written: the log is one file, and the
    # engine is handed its path so that it writes there too and opens no file of
    # its own.
    open_log "$_NO_SESSION_LOG" "ivy-${MODE}" "$_IVY_LOG_TS"
    export IVY_LSP_LOG_FILE="$LOG_FILE"
fi
if [ -n "$_HANDED_OBSERVABILITY_ROOT" ]; then
    log "No workspace above the start directory; the engine is handed the observability root $_HANDED_OBSERVABILITY_ROOT"
fi

if [ -n "${IVY_SESSION_ID:-}" ]; then
    log "Session id resolved: ${IVY_SESSION_ID} (source: ${_SESSION_ID_SOURCE})"
else
    log "Session id unresolved; no session directory will be created"
fi

# --- The Language Server's pointer ---
# Only for the Language Server Claude Code starts (lsp mode), and only when
# Claude Code's own record of this launcher's parent named the session: the
# start that record carries is what a reader matches. See write_lsp_pointer.
if [ "$MODE" = "lsp" ] && [ "$_SESSION_ID_SOURCE" = "claude session record" ] \
    && [ -n "${RESOLVED_SESSION_PROC_START:-}" ] && [ -n "$_WS_HASH" ]; then
    if write_lsp_pointer "$_WS_HASH" "$PPID" "$RESOLVED_SESSION_PROC_START" "$LOG_FILE"; then
        log "Language Server pointer for Claude Code process $PPID written: $LSP_POINTER_PATH"
    else
        log "Language Server pointer for Claude Code process $PPID could NOT be written to $LSP_POINTER_PATH; the hooks read this session's folder alone"
    fi
fi

# --- Resolve ivy-lsp source ---
log_passed_over
resolve_ivy_lsp_source

# --- Dev mode: add local panther_ivy to PYTHONPATH ---
# When running in a PANTHER workspace, prepend the panther_ivy directory so
# ivyc subprocesses load ivy/ivy_to_cpp.py from the local source tree
# (including local Z3 auto-detection and other dev changes).
prepend_panther_ivy_to_pythonpath
[ -n "$PANTHER_IVY_PATH_NOTE" ] && log "$PANTHER_IVY_PATH_NOTE"

# --- Pin the engine ---
# The server imports ivy_lsp from the first PYTHONPATH entry that holds it.
# pin_engine_snapshot (workspace-common.sh) puts there an export of the engine
# tree's current commit, or the live tree when IVY_ENGINE_LIVE is on or the
# export failed, and hands the server IVY_ENGINE_MODE and its companions. It
# runs after the panther_ivy entry above, so the engine's entry is the first.
# `$$` is the server's pid: the exec below keeps it.
pin_engine_snapshot "$$" "${IVY_SESSION_ID:-}"
if [ -n "$ENGINE_PIN_NOTE" ]; then
    log "$ENGINE_PIN_NOTE"
fi
_launcher_report_lines "$ENGINE_PIN_ERROR_OUTPUT"

# The force_reinstall plugin option or IVY_LSP_FORCE_REINSTALL, on if either
# says on (Statusline Repair ticket 16, rulings 1 and 3). Only the local-source
# uvx branch below uses it: a tree with its own .venv-3.11, and the remote git URL,
# never reinstall (ruling 5).
REINSTALL_FLAG=""
if plugin_flag force_reinstall IVY_LSP_FORCE_REINSTALL 0; then
    REINSTALL_FLAG="--reinstall"
fi

# --- Stale PID sweep ---
# The identity it reads (SESSION_LOG_DIR, _PID_PREFIX) and this launcher's own
# PID file were set up once the Session folder was known, above. Both loops
# skip `$$`, that own file, and neither runs for a launch tagged "unknown",
# which has no PID file and no folder of its own to look in. Both pass over a
# young empty file: a launcher that starts at this moment has yet to write its
# PID. An old one belongs to a launcher that died in between; the second loop,
# which reads this session's folder too, removes it.
#
# Both loops act on `ps -p` verdicts, and a `ps` that cannot run (refused by a
# sandbox, or missing) fails exactly as a dead PID does. So one probe of this
# launcher's own PID decides first: when `ps` cannot see it, no verdict can be
# trusted and the whole sweep stands down, deleting nothing (Statusline Repair
# ticket 46, site 2 and its plan-time ruling P1; hook-review ticket 34's ruling
# 2 for cleanup/ivy-lsp.py). The SessionStart sweep collects the files later.
_PS_SEES=1
if ! ps -p "$$" > /dev/null 2>&1; then
    _PS_SEES=0
    log "ps unavailable; stale PID sweep skipped, PID files left in place"
fi

# Kill stale servers from THIS session only (e.g., a restart within the
# same Claude Code session).  Other sessions' servers are left alone.
# A file is this session's only by its whole name, <mode>-<hash>-<id>-<digits>.pid:
# the glob alone also takes a peer whose id extends this one on the right
# (`<id>-x`, `<id>-5`), so relaunching this server ended the peer's (Statusline
# Repair ticket 46, site 1). It is the rule of
# hooks/scripts/lib/server_evidence.py::own_pid_file, which reads `mcp-` names
# of any workspace, kept here in bash for both modes and this workspace's hash;
# tests/test_start_ivy_server.py pins the two to one answer. The prefix is
# quoted so a glob character in an id matches literally.
#
# A launcher that resolved no session id ends none. Its tag is the literal
# "unknown", which every such launcher of this workspace shares, so the name
# cannot tell it its own older server from another launcher's live one. A
# launcher whose id came from the shared hint file carries the same tag (see
# where the tag is set). The SessionStart sweep removes the files of processes
# that have exited.
if [ "$_SESSION_TAG" = "unknown" ]; then
    log "Session tag is 'unknown'; no older server is ended and no PID file is swept, every launch without an id of its own shares this tag"
fi
# A launch tagged "unknown" has no PID file and no folder of its own, so neither
# loop runs and neither glob is expanded (with no session the folder is empty).
if [ "$_SESSION_TAG" != "unknown" ] && [ -n "$SESSION_LOG_DIR" ]; then
    for pidfile in "$SESSION_LOG_DIR"/${_PID_PREFIX}-*.pid; do
        [ "$_PS_SEES" = 1 ] || break
        [ -f "$pidfile" ] || continue
        _pid_tail="${pidfile##*/}"
        _pid_tail="${_pid_tail#"${_PID_PREFIX}-"}"
        _pid_tail="${_pid_tail%.pid}"
        case "$_pid_tail" in
            '' | *[!0-9]*) continue ;;
        esac
        old_pid="$(cat "$pidfile" 2>/dev/null)" || continue
        [ -n "$old_pid" ] || continue
        [ "$old_pid" = "$$" ] && continue
        if ps -p "$old_pid" > /dev/null 2>&1; then
            log "Killing stale ${MODE} server for this session (PID=$old_pid)"
            kill -TERM "$old_pid" 2>/dev/null || true
        fi
        rm -f "$pidfile" 2>/dev/null || true
    done

    # Clean up dead PID files of this workspace root left in any session's folder
    # (stale leftovers from crashed or orphaned processes): the folders beside this
    # session's, under the same sessions directory. A file of another root's hash
    # is left for a session of that root. `$$` is skipped: this launcher's own file
    # exists by now. A blind `ps` no longer reaches this loop (the probe above), so
    # the skip guards only a `ps` that fails between the probe and here.
    for pidfile in "${SESSION_LOG_DIR%/*}"/*/${MODE}-${_WS_HASH}-*.pid; do
        [ "$_PS_SEES" = 1 ] || break
        [ -f "$pidfile" ] || continue
        old_pid="$(cat "$pidfile" 2>/dev/null)" || continue
        if [ -z "$old_pid" ]; then
            find "$pidfile" -empty -mmin +5 -exec rm -f {} \; 2>/dev/null || true
            continue
        fi
        [ "$old_pid" = "$$" ] && continue
        if ! ps -p "$old_pid" > /dev/null 2>&1; then
            rm -f "$pidfile" 2>/dev/null || true
        fi
    done
fi

# --- Session heartbeat ---
# One file, `heartbeat`, in the session's own folder, touched at each launch
# of a session with an id of its own and kept after the process exits: its
# time says when the session last launched a server. Nothing reads it today.
# A launch tagged "unknown" writes none.
if [ "$_SESSION_TAG" != "unknown" ] && [ -n "$SESSION_LOG_DIR" ]; then
    if create_private_file "$SESSION_LOG_DIR/heartbeat" && touch "$SESSION_LOG_DIR/heartbeat"; then
        log "Session registered: ${_SESSION_TAG} (workspace=${_WS_HASH}); heartbeat ${SESSION_LOG_DIR}/heartbeat"
    else
        log "The heartbeat ${SESSION_LOG_DIR}/heartbeat cannot be written"
    fi
elif [ "$_SESSION_TAG" = "unknown" ]; then
    log "Session tag is 'unknown'; skipping heartbeat registration"
fi

# --- Performance profile ---
# The performance_profile plugin option becomes the engine's worker counts
# here, in the environment the server inherits at the exec below.
export_performance_profile
[ -n "$PERFORMANCE_PROFILE_NOTE" ] && log "$PERFORMANCE_PROFILE_NOTE"

# --- Tool budget scale ---
# The tool_timeout_scale plugin option becomes the engine's budget scale here.
# The sidecar that serves delegated calls lives in the language server, so both
# modes export it: the engine warns when two processes hold different budgets.
export_tool_timeout_scale
[ -n "$TOOL_TIMEOUT_SCALE_NOTE" ] && log "$TOOL_TIMEOUT_SCALE_NOTE"

# --- RFC offline mode ---
# The enable_rfc_offline plugin option, or IVY_LSP_RFC_OFFLINE, on if either
# says on. Both modes export it: the MCP server and the language server's
# tool context each build an RFC service.
export_rfc_offline

# --- Pre-warm stages ---
# The enable_prewarm_model and enable_prewarm_graph plugin options, or their
# variables, on if either says on; both are off by default. Both modes export
# them: the language server's sidecar reads the model stage, and the MCP server
# reads both.
export_prewarm_stages

# --- Starting workspace ---
# One line saying which starting workspace this launch was handed and which
# name said so. Nothing is exported: both names reach the server as they are.
plugin_string starting_workspace IVY_STARTING_WORKSPACE
if [ -n "$PLUGIN_STRING" ]; then
    log "Starting workspace: ${PLUGIN_STRING} (source: ${PLUGIN_STRING_SOURCE})"
else
    log "Starting workspace: none set"
fi

# --- Launch ---
# Use exec to replace this process with uvx, preserving stdin/stdout pipes.
# Background (&) would redirect stdin from /dev/null in non-interactive shells,
# breaking MCP/LSP stdio transport.
# Prefer the engine tree's Python 3.11 environment, .venv-3.11, when it
# exists — this picks up editable installs of panther_ms_ivy (and any other
# local patches).  uvx creates an isolated cache venv that pins its own
# panther_ms_ivy copy, so local fixes like the trusted-isolate patch in
# ivy_isolate.py are invisible to it. A tree without .venv-3.11 goes to uvx
# even when it still holds an older .venv, which no branch here starts.
# With a local engine tree, either of the two local branches imports ivy_lsp
# itself from the first PYTHONPATH entry, which pin_engine_snapshot set above
# (the engine snapshot, or the live tree), not from its environment's install.
# The remote branch has no local tree: it runs a published release, unpinned.
resolve_engine_program

if [ "$MODE" = "lsp" ]; then
    if [ -n "$_IVY_LSP_VENV_BIN" ]; then
        log "Using LOCAL ivy-lsp venv: $_IVY_LSP_VENV_BIN"
        exec "$_IVY_LSP_VENV_BIN" 2>>"$LOG_FILE"
    elif [ -n "$IVY_LSP_SRC" ]; then
        log "Using LOCAL ivy-lsp via uvx: $IVY_LSP_SRC"
        # shellcheck disable=SC2086
        exec uvx $REINSTALL_FLAG --from "${IVY_LSP_SRC}[mcp]" --with z3-solver==5.1.0.0 --with pyyaml ivy_lsp 2>>"$LOG_FILE"
    else
        log "Using REMOTE ivy-lsp: git+https://github.com/ElNiak/ivy-lsp"
        exec uvx --from "git+https://github.com/ElNiak/ivy-lsp[mcp]" --with z3-solver==5.1.0.0 --with pyyaml ivy_lsp 2>>"$LOG_FILE"
    fi
else
    if [ -n "$_IVY_LSP_VENV_BIN" ]; then
        log "Using LOCAL ivy-lsp venv: $_IVY_LSP_VENV_BIN"
        exec "$_IVY_LSP_VENV_BIN" --mcp --workspace "$DETECTED_ROOT" 2>>"$LOG_FILE"
    elif [ -n "$IVY_LSP_SRC" ]; then
        log "Using LOCAL ivy-lsp via uvx: $IVY_LSP_SRC"
        # shellcheck disable=SC2086
        exec uvx $REINSTALL_FLAG --from "${IVY_LSP_SRC}[mcp]" ivy_lsp --mcp --workspace "$DETECTED_ROOT" 2>>"$LOG_FILE"
    else
        log "Using REMOTE ivy-lsp: git+https://github.com/ElNiak/ivy-lsp"
        exec uvx --from "git+https://github.com/ElNiak/ivy-lsp[mcp]" ivy_lsp --mcp --workspace "$DETECTED_ROOT" 2>>"$LOG_FILE"
    fi
fi
