#!/usr/bin/env bash
# Launch Serena MCP server with Ivy language support.
#
# Usage: start-serena.sh
#
# Reuses workspace-common.sh for workspace detection, ivy-lsp resolution and the
# engine pin. Ensures ivy_lsp is on PATH (required by Serena's IvyLanguageServer).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=workspace-common.sh
source "$SCRIPT_DIR/workspace-common.sh"

# Serena is optional — disabled by default. Turn the enable_serena plugin option
# on, or set PANTHER_IVY_ENABLE_SERENA to 1/true/yes/on: on if either says on
# (Statusline Repair ticket 16, ruling 7). Until ticket 15 this tested "0" alone,
# so the false the option renders launched Serena anyway (ticket 14, measured).
if ! plugin_flag enable_serena PANTHER_IVY_ENABLE_SERENA 0; then
    _write_text "[serena] Disabled (neither the enable_serena option nor PANTHER_IVY_ENABLE_SERENA is on)."$'\n' >&2 2>/dev/null || true
    exit 0
fi

# --- Log setup ---
# The path of the log is final only once the session lookup below has
# answered: a file in the session's Session folder when a session resolves,
# else the one file named here. Until then `log` keeps its lines in memory
# (launcher_log, workspace-common.sh) and they are written first into that
# log, so a launch leaves one log and never a second file holding only its
# first lines.
_SERENA_LOG_DIR="${IVY_LSP_LOG_DIR:-/tmp}"
_SERENA_LOG_TS="$(date +%Y-%m-%dT%H%M%S)"
_NO_SESSION_LOG="${_SERENA_LOG_DIR}/serena-${_SERENA_LOG_TS}-$$.log"
LOG_FILE=""

log() { launcher_log "[serena] $*"; }

# A launcher that exits before its log is open still leaves what it logged, in
# the file a launch with no session writes; nothing is created when no line
# was kept.
_on_launcher_exit() {
    if [ -z "$LOG_FILE" ] && [ -n "$_LAUNCHER_HELD_LINES" ]; then
        { _can_append "$_NO_SESSION_LOG" && open_launcher_log "$_NO_SESSION_LOG"; } 2>/dev/null || true
    fi
}
trap _on_launcher_exit EXIT

# --- Workspace detection ---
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

log "Detected workspace: $DETECTED_ROOT (type=$DETECTED_TYPE)"
export_workspace_root

# --- Session ID propagation ---
# The same delegation as start-ivy-server.sh (journal map ticket 11, landed by
# 19): the plugin's Python resolver decides in the one written order; until 19
# this script kept its own bash list. Serena's IvyLanguageServer spawns
# ivy_lsp with this environment, so the child pins the same bare id; when
# nothing resolves it runs unresolved and writes no events -- intended.
# The lookup comes before every early exit below, so a launch that fails
# early files its reason in its session's log.
if [ -z "${IVY_SESSION_ID:-}" ] || [ "${IVY_SESSION_ID}" = "unknown" ]; then
    if resolve_session_id; then
        IVY_SESSION_ID="$RESOLVED_SESSION_ID"
        export IVY_SESSION_ID
        _SESSION_ID_SOURCE="$RESOLVED_SESSION_SOURCE"
    else
        unset IVY_SESSION_ID
        _SESSION_ID_SOURCE="unresolved"
    fi
else
    _SESSION_ID_SOURCE="IVY_SESSION_ID"
fi

# --- The log's path ---
# With a session the log is a file in its Session folder, the folder
# resolve_session_log_dir (workspace-common.sh) asks of the plugin's resolver,
# so IVY_OBSERVABILITY_DIR redirects it with the session's other files. The
# detected type is passed so that a launch with no workspace above its start
# directory (type "fallback") files its log in the temp fallback folder the
# session's hooks use. With no session there is no folder, and the log is the
# one file named above. Serena's own log directory is not moved.
if [ -n "${IVY_SESSION_ID:-}" ]; then
    if resolve_session_log_dir "$IVY_SESSION_ID" "$DETECTED_TYPE"; then
        _SESSION_LOG_DIR_SOURCE="python resolver"
    else
        _SESSION_LOG_DIR_SOURCE="stand-in"
    fi
    SESSION_LOG_DIR="$RESOLVED_SESSION_LOG_DIR"
    # A folder that cannot be made or written stops no launch: the log is then where a
    # launch with no session writes it, as start-ivy-server.sh's is.
    if make_session_folder "$SESSION_LOG_DIR"; then
        open_log "${SESSION_LOG_DIR}/serena-${_SERENA_LOG_TS}-$$.log" serena "$_SERENA_LOG_TS"
    else
        log "Session folder $SESSION_LOG_DIR cannot be written; this launch's log is elsewhere"
        open_log "$_NO_SESSION_LOG" serena "$_SERENA_LOG_TS"
    fi
    # A stand-in folder was logged, with its reason, when it was taken, and
    # open_log named the place of a log that is elsewhere.
    if [ "$_SESSION_LOG_DIR_SOURCE" = "python resolver" ] \
        && [ "${LOG_FILE%/*}" = "$SESSION_LOG_DIR" ]; then
        log "Log file in the session dir (python resolver): $SESSION_LOG_DIR"
    fi
    log "Session id resolved: ${IVY_SESSION_ID} (source: ${_SESSION_ID_SOURCE})"
else
    open_log "$_NO_SESSION_LOG" serena "$_SERENA_LOG_TS"
    log "Session id unresolved; the ivy_lsp child runs without one"
fi

# --- Env vars for IvyLanguageServer ---
if [ "$DETECTED_TYPE" = "panther" ]; then
    if [ ! -f "$DETECTED_ROOT/.ivyworkspace" ]; then
        export IVY_LSP_INCLUDE_PATHS="${IVY_LSP_INCLUDE_PATHS:-protocol-testing}"
        export IVY_LSP_EXCLUDE_PATHS="${IVY_LSP_EXCLUDE_PATHS:-submodules,test,doc,examples,notebooks,patches,ivy}"
    fi
fi

# --- Resolve ivy-lsp source and ensure ivy_lsp is on PATH ---
log_passed_over
resolve_ivy_lsp_source

if [ -n "$IVY_LSP_SRC" ]; then
    log "Using LOCAL ivy-lsp: $IVY_LSP_SRC"
else
    log "No local ivy-lsp found — ivy_lsp must already be on PATH"
fi

# --- Resolve panther-serena source ---
SERENA_SRC=""
if [ -n "${panther_ivy_dir:-}" ]; then
    candidate="$panther_ivy_dir/submodules/panther-serena"
    if [ -d "$candidate/src/serena" ] \
        && ! code_may_be_planted "$panther_ivy_dir" "" submodules/panther-serena \
            submodules/panther-serena/src; then
        SERENA_SRC="$candidate"
    fi
fi

if [ -z "$SERENA_SRC" ]; then
    # Walk up from the start folder looking for panther-serena
    for start in "$(real_start_folder)" "$(written_start_folder)"; do
        check="$start"
        depth=0
        while [ "$check" != "/" ] && [ $depth -lt 10 ]; do
            below="$_PANTHER_IVY_BELOW/submodules/panther-serena"
            candidate="$check/$below"
            if [ -d "$candidate/src/serena" ] \
                && ! code_may_be_planted "$check" "$_PANTHER_IVY_BELOW" "$below" "$below/src"; then
                SERENA_SRC="$candidate"
                break 2
            fi
            check="$(dirname "$check")"
            depth=$((depth + 1))
        done
    done
fi

if [ -z "$SERENA_SRC" ]; then
    log "ERROR: panther-serena not found"
    _write_text "Error: panther-serena source not found"$'\n' >&2 2>/dev/null || true
    exit 1
fi

log "Using panther-serena: $SERENA_SRC"

# --- Resolve serena-mcp-server binary ---
SERENA_BIN=""
SERENA_VENV="$SERENA_SRC/.venv"
# An environment that other users may write to is neither used nor filled.
_SERENA_VENV_PLANTED=""
if program_may_be_planted "$SERENA_SRC" .venv serena-mcp-server; then
    _SERENA_VENV_PLANTED=1
    report_not_used "$PLANTED"
fi

# 1. Pre-built .venv (most reliable, sandbox-safe)
if [ -z "$_SERENA_VENV_PLANTED" ] && [ -x "$SERENA_VENV/bin/serena-mcp-server" ]; then
    SERENA_BIN="$SERENA_VENV/bin/serena-mcp-server"
    log "Using pre-built .venv: $SERENA_BIN"
# 2. Already on PATH
elif command -v serena-mcp-server &>/dev/null; then
    SERENA_BIN="$(command -v serena-mcp-server)"
    log "Using PATH: $SERENA_BIN"
# 3. Try uv sync to populate .venv
elif [ -z "$_SERENA_VENV_PLANTED" ]; then
    log "serena-mcp-server not found, trying uv sync..."
    # Standard input and output are the server's channel: uv may touch neither.
    if uv sync --project "$SERENA_SRC" </dev/null >>"$LOG_FILE" 2>&1; then
        if program_may_be_planted "$SERENA_SRC" .venv serena-mcp-server; then
            _SERENA_VENV_PLANTED=1
            report_not_used "$PLANTED"
        elif [ -x "$SERENA_VENV/bin/serena-mcp-server" ]; then
            SERENA_BIN="$SERENA_VENV/bin/serena-mcp-server"
            log "uv sync succeeded: $SERENA_BIN"
        fi
    fi
fi

if [ -z "$SERENA_BIN" ] && [ -n "$_SERENA_VENV_PLANTED" ]; then
    _write_text "ERROR: $PLANTED is not used, because other users may write there or put it there"$'\n' >&2 2>/dev/null || true
    exit 1
elif [ -z "$SERENA_BIN" ]; then
    log "ERROR: serena-mcp-server not found. Run: cd $SERENA_SRC && uv sync"
    _write_text "ERROR: serena-mcp-server not found. Run: cd $SERENA_SRC && uv sync"$'\n' >&2 2>/dev/null || true
    exit 1
fi

# Verify ivy_lsp is available (required by Serena's IvyLanguageServer)
if ! command -v ivy_lsp &>/dev/null \
    && { [ -n "$_SERENA_VENV_PLANTED" ] || [ ! -x "$SERENA_VENV/bin/ivy_lsp" ]; }; then
    log "ERROR: ivy_lsp not found. Serena requires ivy_lsp on PATH."
    log "Fix: cd $SERENA_SRC && uv sync"
    _write_text "ERROR: ivy_lsp not found. Serena requires ivy_lsp on PATH."$'\n' >&2 2>/dev/null || true
    _write_text "Fix: cd $SERENA_SRC && uv sync"$'\n' >&2 2>/dev/null || true
    exit 1
fi

# Ensure ivy_lsp is on PATH (Serena's IvyLanguageServer calls shutil.which("ivy_lsp"))
if [ -z "$_SERENA_VENV_PLANTED" ]; then
    export PATH="$SERENA_VENV/bin:$PATH"
fi

# --- The Ivy source tree, and a refusal on a copy ---
# Serena's IvyLanguageServer starts ivy_lsp with this environment, so the Ivy
# that child imports is decided here. Serena's own environment holds a copy of
# Ivy in its site-packages, which can lag the source tree; the workspace's
# panther_ivy directory goes on PYTHONPATH as start-ivy-server.sh puts it, and
# the engine's entry is put in front of it below. Should the child import a
# copy anyway, the engine's install check makes the tools refuse Ivy work
# rather than answer from it.
prepend_panther_ivy_to_pythonpath
[ -n "$PANTHER_IVY_PATH_NOTE" ] && log "$PANTHER_IVY_PATH_NOTE"
export IVY_LSP_REFUSE_ON_MISMATCH=1

# --- Pin the engine ---
# Serena's IvyLanguageServer starts ivy_lsp with this environment, so the
# engine that child imports is pinned here as start-ivy-server.sh pins its own:
# pin_engine_snapshot (workspace-common.sh) puts an export of the engine tree's
# current commit first on PYTHONPATH, or the live tree when IVY_ENGINE_LIVE is
# on or the export failed. `$$` is Serena's pid (the exec below keeps it), so
# the export is kept while Serena runs.
pin_engine_snapshot "$$" "${IVY_SESSION_ID:-}"
if [ -n "$ENGINE_PIN_NOTE" ]; then
    log "$ENGINE_PIN_NOTE"
fi
_launcher_report_lines "$ENGINE_PIN_ERROR_OUTPUT"

# --- Performance profile ---
# Serena's IvyLanguageServer spawns ivy_lsp with this environment, so the
# worker counts of the performance_profile plugin option are exported here
# for that child.
export_performance_profile
[ -n "$PERFORMANCE_PROFILE_NOTE" ] && log "$PERFORMANCE_PROFILE_NOTE"

# --- Tool budget scale ---
# The same child gets the tool_timeout_scale plugin option's budget scale.
export_tool_timeout_scale
[ -n "$TOOL_TIMEOUT_SCALE_NOTE" ] && log "$TOOL_TIMEOUT_SCALE_NOTE"

# --- RFC offline mode ---
# The same child gets RFC offline mode when the enable_rfc_offline plugin
# option or IVY_LSP_RFC_OFFLINE says on.
export_rfc_offline

# --- Pre-warm stages ---
# The same child gets a pre-warm stage turned on when the enable_prewarm_model
# or enable_prewarm_graph plugin option, or its variable, says on (both are off
# by default).
export_prewarm_stages

# --- Starting workspace ---
# One line saying which starting workspace this launch was handed and which
# name said so. Nothing is exported: both names reach Serena, and the ivy_lsp
# child it spawns, as they are.
plugin_string starting_workspace IVY_STARTING_WORKSPACE
if [ -n "$PLUGIN_STRING" ]; then
    log "Starting workspace: ${PLUGIN_STRING} (source: ${PLUGIN_STRING_SOURCE})"
else
    log "Starting workspace: none set"
fi

# --- Launch Serena MCP server ---
log "Launching serena-mcp-server with project root: $DETECTED_ROOT"
# Ensure serena + ivy-lsp are importable regardless of .pth file state (uv sync race):
# serena's source first, then the engine's entry that pin_engine_snapshot put
# first above (the engine snapshot, or the live tree), then the panther_ivy
# directory holding the Ivy source tree.
export PYTHONPATH="$SERENA_SRC/src${PYTHONPATH:+:$PYTHONPATH}"
exec "$SERENA_BIN" --project "$DETECTED_ROOT" --context claude-code 2>>"$LOG_FILE"
