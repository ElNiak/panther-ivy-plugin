#!/usr/bin/env bash
# Shared workspace detection, ivy-lsp resolution and engine pinning functions.
# Sourced by start-ivy-server.sh and start-serena.sh.

set -euo pipefail

# Resolved once; used by find_panther_ivy and resolve_session_id.
_HOOK_SCRIPTS_DIR="${CLAUDE_PLUGIN_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}/hooks/scripts"
# What starts Python, for every call below. `bash -p` reads no BASH_ENV file, which
# could print into an answer.
_START_PYTHON=(bash -p "${_HOOK_SCRIPTS_DIR%/hooks/scripts}/scripts/start-python.sh")

# Run one call the launcher delegates to Python, and say so when it fails.
# Usage: run_python_call <call> <stand-in> <command...>
#   <call> names the call and its module, e.g. "Session id lookup
#   (lib.hook_utils.session)"; <stand-in> is what the caller takes instead.
# Sets PYTHON_CALL_OUTPUT to the call's standard output; returns its exit status.
#
# A call that exits non-zero has failed: the launcher's log gets one line that
# names the call and its stand-in and ends with the last line of the call's
# error output (or its exit status, when it wrote none), then every line of
# that error output. The error output is kept in a temporary file, as
# pin_engine_snapshot keeps its own; when none can be made, the line says the
# error output was lost. A call that exits 0 has answered, even with nothing, and
# its error output is dropped. Never run this in a $(...) subshell: the lines
# it logs are kept in this shell until the log is open.
PYTHON_CALL_OUTPUT=""
run_python_call() {
    local call="$1" stand_in="$2"
    shift 2
    local errfile rc=0
    errfile="$(mktemp "${TMPDIR:-/tmp}/ivy-launcher-call.XXXXXX" 2>/dev/null)" || errfile=""
    PYTHON_CALL_OUTPUT="$("$@" 2>"${errfile:-/dev/null}")" || rc=$?
    local error_output=""
    if [ -n "$errfile" ]; then
        if [ "$rc" -ne 0 ]; then
            error_output="$(cat "$errfile" 2>/dev/null)" || error_output=""
        fi
        rm -f "$errfile" 2>/dev/null || true
    fi
    if [ "$rc" -eq 0 ]; then
        return 0
    fi
    # The substitution above dropped the newlines at its end, so this is the last
    # line that is not empty. `tail` takes it: the system bash needs some ten
    # seconds to cut a line of a hundred thousand characters off a text.
    local reason
    reason="$(printf '%s\n' "$error_output" | tail -n 1)" || reason=""
    if [ -z "$reason" ]; then
        reason="it exited with status ${rc}"
        if [ -z "$errfile" ]; then
            reason="${reason}; its error output was lost: no temporary file could be made"
        fi
    fi
    _launcher_report "${call} FAILED; its stand-in is ${stand_in}: ${reason}"
    _launcher_report_lines "$error_output"
    return "$rc"
}

# One line into the launcher's own log: through the launcher's `log`, which
# adds its prefix, when it defines one, else through launcher_log.
_launcher_report() {
    if declare -F log >/dev/null; then
        log "$1"
    else
        launcher_log "$1"
    fi
}

# Every line of <text> into the launcher's own log; nothing for an empty text.
# Usage: _launcher_report_lines <text>
#
# Read through a pipe: a here-string is kept in a temporary file, and a full disk
# that refuses it would end the launch. The lines get their prefix in a subshell and
# are logged as one text: for some thousand lines the system bash takes minutes to
# cut them off a text, or to add them to the kept lines, one by one.
_launcher_report_lines() {
    local lines
    [ -n "$1" ] || return 0
    lines="$(
        launcher_log() { printf '%s\n' "$1"; }
        printf '%s\n' "$1" | while IFS= read -r line; do
            _launcher_report "$line"
        done
    )" || return 0
    launcher_log "$lines"
}

# Find panther_ivy directory by walking up from a starting directory.
# Usage: find_panther_ivy "$PWD"
# Returns: path to panther_ivy directory (with protocol-testing/ inside)
find_panther_ivy() {
    local dir="$1"
    # Delegate to canonical Python implementation in hook_utils.
    local result
    result=$(cd "$dir" && "${_START_PYTHON[@]}" -c \
        "import sys; sys.path.insert(0, '$_HOOK_SCRIPTS_DIR'); from lib.workspace_root import resolve_workspace_root; print(resolve_workspace_root() or '')" \
        2>/dev/null) || true
    if [ -n "$result" ] && [ -d "$result/protocol-testing" ]; then
        echo "$result"
        return 0
    fi
    walk_for_panther_ivy "$dir"
}

# The bash walk: up to ten ancestors of a starting directory, for a
# panther/plugins/services/testers/panther_ivy holding protocol-testing/. It
# stands in for the resolver when its call fails, and runs no Python.
# Usage: walk_for_panther_ivy "$PWD"
# Returns: path to panther_ivy directory (with protocol-testing/ inside)
walk_for_panther_ivy() {
    local dir="$1"
    local check="$dir"
    local depth=0
    while [ "$check" != "/" ] && [ $depth -lt 10 ]; do
        local candidate="$check/panther/plugins/services/testers/panther_ivy"
        if [ -d "$candidate/protocol-testing" ]; then
            echo "$candidate"
            return 0
        fi
        check="$(dirname "$check")"
        depth=$((depth + 1))
    done
    return 1
}

# Detect Ivy workspace root and type.
# Sets: DETECTED_ROOT, DETECTED_TYPE, panther_ivy_dir
# Usage: detect_ivy_workspace
#
# The root is hooks/scripts/lib/workspace_root.py's launcher_workspace_root,
# the one every hook and the SessionStart card (hooks/scripts/workspace/
# detect.py's _detect_via_hook_utils) take theirs from, so the launcher, the
# card and the hooks name one root (tests/test_workspace_detection.py pins the
# launcher and the card on the same layouts): an IVY_WORKSPACE_ROOT override,
# verbatim, else find_panther_ivy's PANTHER root, else a .ivyworkspace root.
# It is typed as the launchers type an override they are handed:
#   1. a root holding protocol-testing/, typed panther;
#   2. any other root, typed standalone;
#   3. no root: the cwd, typed fallback.
# Until 41, the standalone step was a walk that adopted the first directory, up
# to eight ancestors up, holding three or more .ivy files within depth 2. Every
# live engine keeps ivy-lsp-stage-* farms of .ivy links in the system temp root,
# so a session rooted under a temp directory adopted the temp root, prewarmed
# everything in it and missed Claude Code's 30 s connect budget.
#
# An override that names no folder is taken all the same, and its Session folder
# is then made below it unless IVY_OBSERVABILITY_DIR is set, so it is logged: it
# may be a mistyped path. It is tested without its outer blanks, as it is taken.
detect_ivy_workspace() {
    DETECTED_ROOT=""
    DETECTED_TYPE=""
    panther_ivy_dir=""
    strip_outer "${IVY_WORKSPACE_ROOT:-}"
    if [ -n "$STRIPPED" ] && [ ! -d "$STRIPPED" ]; then
        _launcher_report "IVY_WORKSPACE_ROOT names no existing folder: $STRIPPED"
    fi

    # An empty answer is "no root". Only a failed call (a non-zero exit)
    # leaves the root to the bash walk, which stands in for it; the walk runs
    # no second Python call, so one failure is logged once.
    local helper_root
    if run_python_call "Workspace root lookup (lib.workspace_root)" \
        "the bash walk for a PANTHER tree from $PWD, then the start directory, typed fallback" \
        "${_START_PYTHON[@]}" -c \
        "import sys; sys.path.insert(0, '$_HOOK_SCRIPTS_DIR'); from lib.workspace_root import launcher_workspace_root; print(launcher_workspace_root() or '')"; then
        helper_root="$PYTHON_CALL_OUTPUT"
        if [ -n "$helper_root" ]; then
            DETECTED_ROOT="$helper_root"
            if [ -d "$helper_root/protocol-testing" ]; then
                DETECTED_TYPE="panther"
                panther_ivy_dir="$helper_root"
            else
                DETECTED_TYPE="standalone"
            fi
            return 0
        fi
    else
        panther_ivy_dir="$(walk_for_panther_ivy "$PWD")" || true
        if [ -n "$panther_ivy_dir" ]; then
            DETECTED_ROOT="$panther_ivy_dir"
            DETECTED_TYPE="panther"
            return 0
        fi
    fi

    # 3. Fallback to CWD
    DETECTED_ROOT="$PWD"
    DETECTED_TYPE="fallback"

    # Canonicalize through symlinks for worktree consistency
    if run_python_call "Real path lookup (os.path.realpath)" "the path as given, $DETECTED_ROOT" \
        "${_START_PYTHON[@]}" -c "import os; print(os.path.realpath('$DETECTED_ROOT'))"; then
        DETECTED_ROOT="$PYTHON_CALL_OUTPUT"
    fi
}

# Resolve ivy-lsp source path.
# Priority: IVY_LSP_DEV_ROOT > local submodule (via panther_ivy_dir) > empty (use remote)
# Sets: IVY_LSP_SRC
# Usage: resolve_ivy_lsp_source
resolve_ivy_lsp_source() {
    IVY_LSP_SRC=""

    # 1. Explicit dev root
    if [ -n "${IVY_LSP_DEV_ROOT:-}" ] && [ -d "$IVY_LSP_DEV_ROOT/ivy_lsp" ]; then
        IVY_LSP_SRC="$IVY_LSP_DEV_ROOT"
        return 0
    fi

    # 2. Local submodule (requires panther_ivy_dir to be set by detect_ivy_workspace)
    if [ -n "${panther_ivy_dir:-}" ]; then
        local local_lsp="$panther_ivy_dir/submodules/ivy-lsp"
        if [ -d "$local_lsp/ivy_lsp" ]; then
            IVY_LSP_SRC="$local_lsp"
            return 0
        fi
    fi

    # 3. Walk up from CWD looking for submodules/ivy-lsp/
    local check="$PWD"
    local depth=0
    while [ "$check" != "/" ] && [ $depth -lt 10 ]; do
        local candidate="$check/panther/plugins/services/testers/panther_ivy/submodules/ivy-lsp"
        if [ -d "$candidate/ivy_lsp" ]; then
            IVY_LSP_SRC="$candidate"
            return 0
        fi
        candidate="$check/submodules/ivy-lsp"
        if [ -d "$candidate/ivy_lsp" ]; then
            IVY_LSP_SRC="$candidate"
            return 0
        fi
        check="$(dirname "$check")"
        depth=$((depth + 1))
    done
}

# Put the workspace's panther_ivy directory first on PYTHONPATH, so a server
# imports Ivy (the `ivy` package and the compiler its ivyc subprocesses load)
# from the local source tree rather than from a copy installed in its
# environment's site-packages.
# Usage: prepend_panther_ivy_to_pythonpath
#
# Reads panther_ivy_dir (detect_ivy_workspace, or a launcher's own workspace
# branch); does nothing unless it names a directory holding ivy/. A launcher
# calls this before pin_engine_snapshot, which then puts the engine's entry in
# front of it. No empty entry is ever written: Python reads one as the working
# directory, which would put whatever the server's working directory holds on
# its search path.
#
# Sets PANTHER_IVY_PATH_NOTE (one line for the caller to log; empty when nothing
# was added) on every call. Always returns 0.
prepend_panther_ivy_to_pythonpath() {
    PANTHER_IVY_PATH_NOTE=""
    if [ -n "${panther_ivy_dir:-}" ] && [ -d "$panther_ivy_dir/ivy" ]; then
        export PYTHONPATH="${panther_ivy_dir}${PYTHONPATH:+:$PYTHONPATH}"
        PANTHER_IVY_PATH_NOTE="Dev mode: added $panther_ivy_dir to PYTHONPATH"
    fi
    return 0
}

# Export the commit and the uncommitted count of the live engine tree
# ($IVY_LSP_SRC), for the two modes that run it. IVY_ENGINE_COMMIT is left
# unset when git cannot name the commit; IVY_ENGINE_UNCOMMITTED reads "unknown"
# when git status fails. Both stay so for a tree that is not the top of its own
# work tree: for a plain copy inside another repository git answers for that
# repository, and for a copy of a submodule, whose .git file still resolves, it
# answers for the submodule. Git is asked whether the tree is inside its work
# tree and where ("true" and an empty prefix at the top), because no path is
# then compared and a symlinked tree reads as its target. A GIT_DIR or
# GIT_WORK_TREE the launcher inherited can name another repository, so git runs
# without them. The count is the line count of the status that
# scripts/session-snapshot.py counts for a pinned server, so every mode counts
# alike. Always returns 0.
_export_live_engine_state() {
    local place commit porcelain count
    local engine_git=(env -u GIT_DIR -u GIT_WORK_TREE git -C "$IVY_LSP_SRC")
    place="$("${engine_git[@]}" rev-parse \
        --is-inside-work-tree --show-prefix 2>/dev/null)" || place=""
    if [ "$place" != "true" ]; then
        export IVY_ENGINE_UNCOMMITTED=unknown
        return 0
    fi
    if commit="$("${engine_git[@]}" rev-parse --verify --quiet HEAD 2>/dev/null)" \
        && [ -n "$commit" ]; then
        export IVY_ENGINE_COMMIT="$commit"
    fi
    if porcelain="$(GIT_OPTIONAL_LOCKS=0 "${engine_git[@]}" \
        status --porcelain -- ivy_lsp 2>/dev/null)"; then
        if [ -z "$porcelain" ]; then
            count=0
        else
            count="$(printf '%s\n' "$porcelain" | wc -l | tr -d ' ')" || count=""
        fi
    else
        count=""
    fi
    if [ -z "$count" ]; then
        count=unknown
    fi
    export IVY_ENGINE_UNCOMMITTED="$count"
    return 0
}

# Pin the engine package a server imports to the engine tree's current commit.
# Usage: pin_engine_snapshot <server pid> <session id, or empty>
#
# Every server the plugin starts imports ivy_lsp from a working tree that other
# sessions edit, so a running server could meet another session's half-written
# or newer engine code. A launcher calls this before its exec: it has
# scripts/session-snapshot.py export the tree's current commit (an engine
# snapshot) and puts that export FIRST on PYTHONPATH. The search path decides
# because the engine environment's editable install is found by a finder that
# runs after the path search, and a uvx install sits in site-packages, behind
# PYTHONPATH: the first entry that holds ivy_lsp wins for every module it holds.
#
# <server pid> is the process that will run the server (a launcher's own `$$`,
# which its exec keeps); the export records it under the snapshot so that the
# snapshot is kept while that server runs. The session id goes into the same
# record when there is one.
#
# Reads IVY_LSP_SRC (resolve_ivy_lsp_source). Four cases:
#   - no local engine tree (IVY_LSP_SRC empty): nothing is exported and
#     PYTHONPATH is left alone; that launcher tier runs a published release.
#   - live by choice (IVY_ENGINE_LIVE on, under _plugin_bool's spellings):
#     mode live-optin, and the tree goes first.
#   - pinned (the export succeeded and its directory holds
#     ivy_lsp/__init__.py): mode pinned, and the snapshot goes first.
#   - live after a failed export (a non-zero exit, no line printed, or a
#     directory without the package): mode live-fallback, the tree goes first,
#     and one line on the launcher's standard error says so. The exporter
#     refuses a tree that is not the top of its own work tree, by the test of
#     _export_live_engine_state. That test passes a copy of a linked worktree,
#     which is then pinned to the worktree's commit.
#
# Exports IVY_ENGINE_MODE (pinned, live-optin or live-fallback),
# IVY_ENGINE_COMMIT (the commit; unset when git cannot name it or, in a live
# mode, when the tree is not the top of its own work tree),
# IVY_ENGINE_UNCOMMITTED (the uncommitted changes under ivy_lsp in the tree,
# which a pinned server is not running; "unknown" when git cannot say and, in a
# live mode, for such a tree) and, for live-fallback only,
# IVY_ENGINE_SNAPSHOT_ERROR (the reason). All four are unset first in every case,
# so nothing a launcher inherited reaches its server.
#
# Sets ENGINE_PIN_NOTE (one line for the caller to log; empty when there is
# nothing to say) and ENGINE_PIN_ERROR_OUTPUT (the failed export's whole error
# output; empty otherwise) on every call, so a caller under `set -u` can read
# both. Always returns 0: an export that fails runs the live tree and never
# ends the launcher.
pin_engine_snapshot() {
    local server_pid="$1" session_id="${2:-}"
    ENGINE_PIN_NOTE=""
    ENGINE_PIN_ERROR_OUTPUT=""
    unset IVY_ENGINE_MODE IVY_ENGINE_COMMIT IVY_ENGINE_UNCOMMITTED IVY_ENGINE_SNAPSHOT_ERROR
    if [ -z "${IVY_LSP_SRC:-}" ]; then
        return 0
    fi

    local commit_text
    if [ "$(_plugin_bool "${IVY_ENGINE_LIVE:-}")" = "1" ]; then
        export IVY_ENGINE_MODE="live-optin"
        export PYTHONPATH="${IVY_LSP_SRC}${PYTHONPATH:+:$PYTHONPATH}"
        _export_live_engine_state
        commit_text="an unknown commit"
        if [ -n "${IVY_ENGINE_COMMIT:-}" ]; then
            commit_text="commit $IVY_ENGINE_COMMIT"
        fi
        ENGINE_PIN_NOTE="Engine runs LIVE by choice (IVY_ENGINE_LIVE): the engine tree ${IVY_LSP_SRC} at ${commit_text}; uncommitted engine files running: ${IVY_ENGINE_UNCOMMITTED}"
        return 0
    fi

    # The exporter beside this library's hooks, started as the library's other
    # calls are, and its error output kept the way scripts/launch/ivy-claude
    # keeps it: in a temporary file, or nowhere when none can be made.
    local exporter="${_HOOK_SCRIPTS_DIR%/hooks/scripts}/scripts/session-snapshot.py"
    local errfile line rc=0
    errfile="$(mktemp "${TMPDIR:-/tmp}/ivy-engine-pin.XXXXXX" 2>/dev/null)" || errfile=""
    if [ -n "$session_id" ]; then
        line="$("${_START_PYTHON[@]}" "$exporter" --kind engine --repo "$IVY_LSP_SRC" \
            --server-pid "$server_pid" --server-mode pinned --session-id "$session_id" \
            2>"${errfile:-/dev/null}")" || rc=$?
    else
        line="$("${_START_PYTHON[@]}" "$exporter" --kind engine --repo "$IVY_LSP_SRC" \
            --server-pid "$server_pid" --server-mode pinned \
            2>"${errfile:-/dev/null}")" || rc=$?
    fi
    local error_output=""
    if [ -n "$errfile" ]; then
        error_output="$(cat "$errfile" 2>/dev/null)" || error_output=""
        rm -f "$errfile" 2>/dev/null || true
    fi

    # One line, three tab-separated fields: the snapshot directory, the commit,
    # the uncommitted count.
    local snap="" commit="" count=""
    if [ "$rc" -eq 0 ] && [ -n "$line" ]; then
        snap="${line%%$'\t'*}"
        line="${line#*$'\t'}"
        commit="${line%%$'\t'*}"
        count="${line#*$'\t'}"
    fi
    if [ -n "$snap" ] && [ -f "$snap/ivy_lsp/__init__.py" ]; then
        export IVY_ENGINE_MODE="pinned"
        export IVY_ENGINE_COMMIT="$commit"
        export IVY_ENGINE_UNCOMMITTED="$count"
        export PYTHONPATH="${snap}${PYTHONPATH:+:$PYTHONPATH}"
        ENGINE_PIN_NOTE="Engine pinned to commit ${commit}: running the engine snapshot ${snap}; uncommitted engine files not running: ${count}"
        return 0
    fi

    # The export failed. Its reason: for a directory without the package, that;
    # else the last line of its error output, without the helper's own prefix;
    # else its exit status.
    ENGINE_PIN_ERROR_OUTPUT="$error_output"
    local reason
    if [ "$rc" -eq 0 ] && [ -n "$snap" ]; then
        reason="the engine snapshot ${snap} holds no ivy_lsp/__init__.py"
    else
        # Not cut off in bash, for the reason run_python_call names. A byte that is
        # no character of the locale stops `sed`, unless that is C.
        reason="$(printf '%s\n' "$error_output" | tail -n 1 \
            | LC_ALL=C sed 's/^session-snapshot: //')" || reason=""
        if [ -z "$reason" ]; then
            reason="session-snapshot.py exited with status ${rc}"
            if [ "$rc" -eq 0 ]; then
                reason="${reason} and printed no snapshot"
            fi
        fi
    fi
    # A system limits the bytes that a program may be started with, and too many of them
    # would start no server. The log has the whole reason. The last character of the short
    # one goes when it has several bytes, because some of them may be cut off. The reason can
    # have several lines, and `head` ends before a long one is written to it.
    local handed="$reason"
    if [ "$(printf '%s' "$reason" | wc -c)" -gt 500 ]; then
        handed="$(printf '%s' "$reason" 2>/dev/null | head -c 500 \
            | LC_ALL=C sed $'$s/[\300-\377][\200-\277]*$//' || true)..."
    fi
    export IVY_ENGINE_MODE="live-fallback"
    export IVY_ENGINE_SNAPSHOT_ERROR="$handed"
    export PYTHONPATH="${IVY_LSP_SRC}${PYTHONPATH:+:$PYTHONPATH}"
    _export_live_engine_state
    ENGINE_PIN_NOTE="Engine snapshot export (session-snapshot.py) FAILED; its stand-in is the live engine tree ${IVY_LSP_SRC}: ${reason}"
    _write_text "${0##*/}: engine snapshot FAILED (${reason}); the live engine tree runs: ${IVY_LSP_SRC}"$'\n' >&2 2>/dev/null || true
    return 0
}

# Resolve the Claude session id through the plugin's Python resolver.
# Usage: resolve_session_id
#
# Journal map ticket 11, ruling 1 (landed by 19): one written order, in
# lib.hook_utils.session.resolve_session_id_with_source's docstring, mirrored
# by the engine's get_session_id and pinned by tests/test_session_id_order_parity.py.
# This function is a caller of that order, not a third copy: until 19 it fell
# back to its own bash list (CLAUDE_SESSION_ID, CLAUDE_CODE_SESSION_ID,
# IVY_SESSION_ID -- a different order) and then echoed the literal "unknown",
# which the launcher's non-empty check accepted as an id and turned into a
# sessions/unknown/ directory.
#
# The order's step 5 reads Claude Code's own record of the launcher's parent
# (Statusline Repair 61), so `$PPID` is passed: the Python below is this
# shell's child, and its own parent is the launcher, not Claude Code. That step
# is what gives the LSP .lsp.json launches its own session's id -- Claude Code
# sets no session variable for an lspServers child.
#
# Sets RESOLVED_SESSION_ID to the bare id and RESOLVED_SESSION_SOURCE to what
# supplied it (the env var's name, "claude session record", or "session
# file"), and RESOLVED_SESSION_PROC_START to the start Claude Code's record of
# the launcher's parent carries, or the empty string when there is none; one
# call answers all three, so no second Python starts. Returns 0. Unresolved
# -- the call failed, or the resolver's own "unknown" sentinel -- sets
# RESOLVED_SESSION_ID to the empty string and RESOLVED_SESSION_SOURCE to
# "unresolved" and returns 1, so a caller that needs an id creates nothing.
# Deliberately NOT `echo`: a caller that captured `$(resolve_session_id)`
# would run it in a subshell and never see the source variable.
RESOLVED_SESSION_ID=""
RESOLVED_SESSION_SOURCE="unresolved"
RESOLVED_SESSION_PROC_START=""
resolve_session_id() {
    local scripts_dir="$_HOOK_SCRIPTS_DIR"
    local result=""
    if run_python_call "Session id lookup (lib.hook_utils.session)" \
        "no id, so the launch runs unresolved" \
        "${_START_PYTHON[@]}" -c \
        "import sys; sys.path.insert(0, '$scripts_dir'); from lib.hook_utils.session import claude_record_start, resolve_session_id_with_source; sid, source = resolve_session_id_with_source(claude_pid=$PPID); start = claude_record_start($PPID); print(sid + chr(9) + source + chr(9) + (start or ''))"; then
        result="$PYTHON_CALL_OUTPUT"
    fi
    local sid="${result%%$'\t'*}"
    local rest="${result#*$'\t'}"
    local source="${rest%%$'\t'*}"
    local start=""
    case "$rest" in
        *$'\t'*) start="${rest#*$'\t'}" ;;
    esac
    if [ -n "$sid" ] && [ "$sid" != "unknown" ] && [ "$source" != "unresolved" ]; then
        RESOLVED_SESSION_ID="$sid"
        RESOLVED_SESSION_SOURCE="$source"
        RESOLVED_SESSION_PROC_START="$start"
        return 0
    fi
    RESOLVED_SESSION_ID=""
    RESOLVED_SESSION_SOURCE="unresolved"
    RESOLVED_SESSION_PROC_START=""
    return 1
}

# Leave this Claude Code process a pointer to its Language Server's log.
# Usage: write_lsp_pointer <workspace hash> <Claude Code pid> <procStart> <log path>
#
# A /clear starts a new session inside the same Claude Code process, and the
# Language Server that process started keeps logging into the earlier
# session's folder. The hooks find that log through this file,
# <runtime dir>/ivy-lsp-<workspace hash>-<Claude Code pid>.pointer, where the
# runtime dir is the engine's (IVY_LSP_RUNTIME_DIR, /tmp by default) and the
# name is the one hooks/scripts/lib/server_evidence.py::lsp_pointer_path
# builds. It holds two lines, procStart=<the start Claude Code's record
# carries> and log=<path>, and a reader trusts it only while its own parent's
# record carries the same start. The next launch under the same process
# overwrites it, and hooks/scripts/cleanup/stale-pids.py removes it once that
# process is gone. It is written to a partial file and moved into place, so a
# reader never sees half of it. Sets LSP_POINTER_PATH; returns non-zero when it
# could not be written.
LSP_POINTER_PATH=""
write_lsp_pointer() {
    local directory="${IVY_LSP_RUNTIME_DIR:-/tmp}"
    LSP_POINTER_PATH="${directory}/ivy-lsp-$1-$2.pointer"
    local partial="${LSP_POINTER_PATH}.$$.partial"
    if mkdir -p "$directory" 2>/dev/null \
        && _write_text "procStart=$3"$'\n'"log=$4"$'\n' 2>/dev/null >"$partial" \
        && mv -f "$partial" "$LSP_POINTER_PATH" 2>/dev/null; then
        return 0
    fi
    rm -f "$partial" 2>/dev/null || true
    return 1
}

# Resolve the per-session log directory the way the engine resolves it.
# Usage: resolve_session_log_dir <session_id>
#
# Journal map ticket 10, ruling 1 (landed by 18): Python owns the session
# directory and bash delegates it exactly as it delegates the id -- one
# Python call through lib.hook_utils.resolve_log_dir, whose precedence
# ($IVY_OBSERVABILITY_DIR/sessions/<id>, else <workspace root>/.observability/
# sessions/<id>, else the tempdir) is pinned equal to the engine's
# resolve_session_log_dir by tests/test_log_dir_parity.py. Until 18 this
# script computed its own "${IVY_WORKSPACE_ROOT}/.observability/sessions/<id>"
# and put the launcher's log and the debug trace there while the engine put
# its events under IVY_OBSERVABILITY_DIR: one session, two roots.
#
# Sets RESOLVED_SESSION_LOG_DIR to the directory. Returns 0 when Python
# answered and 1 when the bash expression below stood in for it; a failed call
# is logged by run_python_call, and a call that answered nothing is logged
# here. Deliberately NOT `echo`, as resolve_session_id: run in a $(...)
# subshell, the lines it logs would be lost.
#
# The optional second argument is the launcher's detected type. A launcher
# typed "fallback" has no workspace above the directory it started in: its
# root is that directory, a last resort that marks nothing. The session's
# hooks start there too, are handed no root and resolve none, so they file
# their records in the temp fallback folder. Asked with the launcher's own
# root in its environment, Python would answer a second folder under the
# start directory, so in that case the root is left out of the call and the
# answer is the hooks' own. The stand-in answers the temp folder there too.
#
# That temp folder can be the start directory itself: Python's last resort, where
# no temporary folder can be written, is the working directory. The files stay
# there, together with the session's records, and one line on standard error says
# where they are.
RESOLVED_SESSION_LOG_DIR=""
resolve_session_log_dir() {
    local session_id="$1"
    local detected_type="${2:-}"
    local scripts_dir="$_HOOK_SCRIPTS_DIR"
    local program="import sys; sys.path.insert(0, '$scripts_dir'); from lib.hook_utils import resolve_log_dir; print(resolve_log_dir('$session_id'))"
    local call="Session folder lookup (lib.hook_utils.resolve_log_dir)"
    local stand_in
    if [ "$detected_type" = "fallback" ]; then
        local temp_root="${TMPDIR:-/tmp}"
        stand_in="${temp_root%/}/ivy-observability-$(id -ru)/sessions/${session_id}"
    else
        stand_in="${IVY_WORKSPACE_ROOT:-$PWD}/.observability/sessions/${session_id}"
    fi
    local without_root=()
    if [ "$detected_type" = "fallback" ]; then
        without_root=(env -u IVY_WORKSPACE_ROOT)
    fi
    local answered=1
    RESOLVED_SESSION_LOG_DIR="$stand_in"
    if run_python_call "$call" "the folder $stand_in" \
        ${without_root[@]+"${without_root[@]}"} "${_START_PYTHON[@]}" -c "$program"; then
        if [ -n "$PYTHON_CALL_OUTPUT" ]; then
            RESOLVED_SESSION_LOG_DIR="$PYTHON_CALL_OUTPUT"
            answered=0
        else
            _launcher_report "${call} answered nothing; its stand-in is the folder ${stand_in}"
        fi
    fi
    # Three names below the temporary folder; what is left of "/" is empty.
    local above="${RESOLVED_SESSION_LOG_DIR%/*/*/*}"
    if [ "$detected_type" = "fallback" ] && [ -z "${IVY_OBSERVABILITY_DIR:-}" ] \
        && [ "${above:-/}" -ef "$PWD" ]; then
        _write_text "${0##*/}: The temporary folder is the folder this launch started in; this session's files are in ${RESOLVED_SESSION_LOG_DIR}"$'\n' >&2 2>/dev/null || true
    fi
    return "$answered"
}

# Parse one value under the plugin's boolean spelling set (Statusline Repair
# ticket 16, ruling 4): prints 1 for on (1/true/yes/on), 0 for off
# (0/false/no/off), nothing for an empty or unrecognised value, which is no
# opinion. Case-insensitive, outer whitespace stripped. The same set as
# hooks/scripts/lib/plugin_option.py and the engine's _Key bool kind;
# tests/test_plugin_options.py pins the three (ADR 0002: no shared import).
_plugin_bool() {
    local value
    value="$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')"
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    case "$value" in
        1 | true | yes | on) printf '1' ;;
        0 | false | no | off) printf '0' ;;
    esac
}

# Whether a boolean plugin option is on.
# Usage: if plugin_flag <key> <env-var> <default 0|1>; then ...; fi
#
# Reads the option as Claude Code exports it, CLAUDE_PLUGIN_OPTION_<KEY> (the
# key upper-cased), and its older environment variable. A value that moves the
# behaviour away from the default wins from either (ADR 0005): a default-off
# key is on if either says on, a default-on key is off if either says off.
# Returns 0 for on and 1 for off, so call it only as an `if` condition -- a
# bare call that returns 1 would end a `set -e` script.
plugin_flag() {
    local key="$1" env_name="$2" default="$3"
    local option_name
    option_name="CLAUDE_PLUGIN_OPTION_$(printf '%s' "$key" | tr '[:lower:]' '[:upper:]')"
    local other=$((1 - default))
    local name
    for name in "$option_name" "$env_name"; do
        if [ "$(_plugin_bool "${!name:-}")" = "$other" ]; then
            [ "$other" = 1 ]
            return
        fi
    done
    [ "$default" = 1 ]
}

# Take the blanks at both ends of <text> away.
# Usage: strip_outer <text>
# Sets: STRIPPED
#
# The six characters stripped are spelt out. [[:space:]] follows the locale:
# under UTF-8 it also takes a no-break space, under C it does not, and the
# Python readers of the same values could then disagree with this one.
strip_outer() {
    local outer=$' \t\n\r\f\v'
    STRIPPED="${1#"${1%%[!"$outer"]*}"}"
    STRIPPED="${STRIPPED%"${STRIPPED##*[!"$outer"]}"}"
}

# A string plugin option and the name that supplied it.
# Usage: plugin_string <key> <env-var>
# Sets: PLUGIN_STRING (the value; empty for none)
#       PLUGIN_STRING_SOURCE (<env-var>, or "the plugin option <key>"; empty for none)
#
# The environment variable decides first, so a value set for one launch wins
# over the stored option, CLAUDE_PLUGIN_OPTION_<KEY> (the key upper-cased). A
# value goes through strip_outer and one that is then empty is no value; case
# and inner whitespace are kept. The same rule as plugin_string in
# hooks/scripts/lib/plugin_option.py; tests/test_plugin_options.py holds the
# two equal over one table.
#
# Both names are assigned on every call, so a caller under `set -u` can read
# them, and it always returns 0, so a bare call is safe under `set -e`.
plugin_string() {
    local key="$1" env_name="$2"
    local option_name
    option_name="CLAUDE_PLUGIN_OPTION_$(printf '%s' "$key" | tr '[:lower:]' '[:upper:]')"
    local name
    PLUGIN_STRING=""
    PLUGIN_STRING_SOURCE=""
    for name in "$env_name" "$option_name"; do
        strip_outer "${!name:-}"
        if [ -n "$STRIPPED" ]; then
            PLUGIN_STRING="$STRIPPED"
            if [ "$name" = "$env_name" ]; then
                PLUGIN_STRING_SOURCE="$env_name"
            else
                PLUGIN_STRING_SOURCE="the plugin option $key"
            fi
            return 0
        fi
    done
    return 0
}

# The lines a launcher logs before it knows where its log goes.
#
# A launcher logs from its first step, but the file that belongs to its
# session is known only once the session lookup has answered. Writing the
# early lines to a provisional file leaves a second log for one launch, so
# they are kept here and written first into the log once its path is final.
# One string, not an array: under `set -u` the system bash reads an empty
# array as an unset variable.
_LAUNCHER_HELD_LINES=""

# Write <text> to standard output, which the caller points at a file or at standard
# error; non-zero when that refuses it.
# Usage: _write_text <text> >><path>
#        _write_text <text> >&2 2>/dev/null
#
# In a subshell, because the system bash keeps the bytes a file refused, as on a full
# disk, and writes them to the shell's own standard output later. A server's
# standard output is its protocol channel.
_write_text() {
    (printf '%s' "$1")
}

# Log one line: appended to $LOG_FILE once that is set, kept until then. A line the
# log refuses is lost, and the launch goes on.
# Usage: launcher_log <line>
launcher_log() {
    if [ -n "${LOG_FILE:-}" ]; then
        {
            [ -e "$LOG_FILE" ] || create_private_file "$LOG_FILE"
            _write_text "$1"$'\n' >>"$LOG_FILE"
        } 2>/dev/null || true
    else
        _LAUNCHER_HELD_LINES="${_LAUNCHER_HELD_LINES}$1"$'\n'
    fi
}

# Make <path> the log from here on and write the kept lines into it first, in
# the order they were logged. Creates no file when no line was kept. Only the
# file's owner can read it, a file that was there before included. Returns
# non-zero when the file cannot be made or refuses the lines, which stay kept.
# Sets: LOG_FILE, unless it returns non-zero
# Usage: open_launcher_log <path>
open_launcher_log() {
    # Before LOG_FILE is set, so a line this logs is kept behind the others.
    if [ -n "$_LAUNCHER_HELD_LINES" ] || [ -e "$1" ]; then
        create_private_file "$1" || return 1
    fi
    if [ -n "$_LAUNCHER_HELD_LINES" ]; then
        _write_text "$_LAUNCHER_HELD_LINES" >>"$1" || return 1
        _LAUNCHER_HELD_LINES=""
    fi
    LOG_FILE="$1"
}

# Open the log at <path>. Under `set -e` a log that cannot be opened, or that a full
# disk refuses, would end the launch, and with it the server. So such a launch logs
# to a file of the temporary folder, and to nothing when that one cannot be written
# either; one line on standard error, which Claude Code keeps, names both.
# A file that was made for nothing goes again: the hooks that wait for a server take an
# empty log for one that is starting, and wait for a line that never comes.
# Usage: open_log <path> <launcher name> <time stamp>
#   the name and the time stamp are those of the launcher's own log files.
open_log() {
    local temp_root="${TMPDIR:-/tmp}" path was_there
    for path in "$1" "${temp_root%/}/$2-$3-$$.log" /dev/null; do
        was_there=""
        if [ -e "$path" ] || [ -L "$path" ]; then was_there=1; fi
        if _can_append "$path" && open_launcher_log "$path" 2>/dev/null; then
            break
        fi
        [ -n "$was_there" ] || rm -f "$path" 2>/dev/null || true
    done
    if [ "$path" != "$1" ]; then
        _write_text "[$2] The log $1 cannot be written; this launch logs to $path"$'\n' >&2 2>/dev/null || true
    fi
}
_can_append() { (umask 077 && : >>"$1") 2>/dev/null; }

# Create <path>, empty, with mode 0600, or close it to other users when it is
# there. A device, which a log path may name, keeps its mode.
# Usage: create_private_file <path>
#
# The mask is set in a subshell: `exec` would hand another one to the server.
create_private_file() {
    if [ ! -e "$1" ]; then
        (umask 077 && : >>"$1")
    elif [ -f "$1" ]; then
        _close_to_owner "$1"
    fi
}

# Create the Session folder <path> with mode 0700, or close it to other users
# when it is there. The folders above it keep their modes.
# Returns non-zero when it cannot be made, or when no file can be made in it.
# Usage: make_session_folder <path>
make_session_folder() {
    mkdir -p "$1" || return 1
    _close_to_owner "$1"
    [ -w "$1" ] && [ -x "$1" ]
}

# A mode that is refused stops no launch; the first refusal is one line in the log.
_MODE_REFUSAL_LOGGED=""
_close_to_owner() {
    if ! chmod go-rwx "$1" 2>/dev/null && [ -z "$_MODE_REFUSAL_LOGGED" ]; then
        _MODE_REFUSAL_LOGGED=1
        _launcher_report "Could not close $1 to other users (chmod go-rwx failed); it keeps its mode"
    fi
}

# Expand the performance_profile plugin option into the engine's per-count
# variables, just before a launcher starts its server.
# Usage: export_performance_profile
#
# Reads the option as Claude Code renders it into the server's environment,
# CLAUDE_PLUGIN_OPTION_PERFORMANCE_PROFILE. `low` and `high` each export one
# value per count, and a count already in the environment keeps its value, so
# a developer's own variable still wins for that count. `balanced`, the
# default, exports nothing: the engine then reads its config file and its own
# defaults, which a count exported here would hide.
#
# Any other value also exports nothing. Claude Code offers only the declared
# members, so such a value is expected only from a hand run; it is named in
# PERFORMANCE_PROFILE_NOTE for the caller to log rather than guessed at. The
# note is assigned on every call, empty when there is nothing to say, so a
# caller under `set -u` can read it. Always returns 0.
export_performance_profile() {
    local profile="${CLAUDE_PLUGIN_OPTION_PERFORMANCE_PROFILE:-}"
    PERFORMANCE_PROFILE_NOTE=""
    case "$profile" in
        low)
            export IVY_LSP_FAST_INDEX_WORKERS="${IVY_LSP_FAST_INDEX_WORKERS:-2}"
            export IVY_LSP_PARSE_WORKERS="${IVY_LSP_PARSE_WORKERS:-2}"
            export IVY_LSP_BULK_WORKERS="${IVY_LSP_BULK_WORKERS:-2}"
            export IVY_LSP_COMPILE_WORKERS="${IVY_LSP_COMPILE_WORKERS:-1}"
            export IVY_LSP_MAX_CONCURRENT_TOOLS="${IVY_LSP_MAX_CONCURRENT_TOOLS:-2}"
            ;;
        high)
            export IVY_LSP_FAST_INDEX_WORKERS="${IVY_LSP_FAST_INDEX_WORKERS:-8}"
            export IVY_LSP_PARSE_WORKERS="${IVY_LSP_PARSE_WORKERS:-8}"
            export IVY_LSP_BULK_WORKERS="${IVY_LSP_BULK_WORKERS:-6}"
            export IVY_LSP_COMPILE_WORKERS="${IVY_LSP_COMPILE_WORKERS:-2}"
            export IVY_LSP_MAX_CONCURRENT_TOOLS="${IVY_LSP_MAX_CONCURRENT_TOOLS:-6}"
            ;;
        balanced | "") ;;
        *)
            PERFORMANCE_PROFILE_NOTE="Performance profile '${profile}' is not low, balanced or high; read as balanced"
            ;;
    esac
    return 0
}

# Hand the tool_timeout_scale plugin option to the engine's budget scale, just
# before a launcher starts its server.
# Usage: export_tool_timeout_scale
#
# Reads the option as Claude Code renders it into the server's environment,
# CLAUDE_PLUGIN_OPTION_TOOL_TIMEOUT_SCALE, through strip_outer. A number above 1
# and at most 10 is exported as IVY_LSP_TOOL_TIMEOUT_SCALE, and a scale already
# in the environment keeps its value, so a developer's own variable still wins.
# 1, the default (1.0 too), exports nothing: the engine then reads its config
# file and its own default, which a scale exported here would hide.
#
# The value is compared as a number without a spawned process: a plain decimal
# (digits, at most one point) is split into its whole and fractional digits.
# Anything else, and a number below 1 or above 10, also exports nothing.
# Claude Code's setters keep the option inside 1 to 10, so such a value is
# expected only from a hand run or a hand-edited settings file; it is named in
# TOOL_TIMEOUT_SCALE_NOTE for the caller to log. The note is assigned on every
# call, empty when there is nothing to say, so a caller under `set -u` can read
# it. Always returns 0.
export_tool_timeout_scale() {
    local decimal='^([0-9]*)(\.([0-9]*))?$'
    strip_outer "${CLAUDE_PLUGIN_OPTION_TOOL_TIMEOUT_SCALE:-}"
    local value="$STRIPPED" whole fraction
    TOOL_TIMEOUT_SCALE_NOTE=""
    [ -n "$value" ] || return 0
    if ! [[ $value =~ $decimal && $value == *[0-9]* ]]; then
        TOOL_TIMEOUT_SCALE_NOTE="Tool budget scale '${value}' is not a number from 1 to 10; ignored"
        return 0
    fi
    whole="${BASH_REMATCH[1]}"
    fraction="${BASH_REMATCH[3]}"
    whole="${whole#"${whole%%[!0]*}"}"
    # More than two whole digits is past 10, and too long for shell arithmetic.
    if [ "${#whole}" -gt 2 ]; then
        TOOL_TIMEOUT_SCALE_NOTE="Tool budget scale '${value}' is not a number from 1 to 10; ignored"
        return 0
    fi
    whole=$((${whole:-0}))
    if [ "$whole" -eq 1 ] && [[ $fraction != *[1-9]* ]]; then
        return 0
    fi
    if [ "$whole" -lt 1 ] || [ "$whole" -gt 10 ] \
        || { [ "$whole" -eq 10 ] && [[ $fraction == *[1-9]* ]]; }; then
        TOOL_TIMEOUT_SCALE_NOTE="Tool budget scale '${value}' is not a number from 1 to 10; ignored"
        return 0
    fi
    export IVY_LSP_TOOL_TIMEOUT_SCALE="${IVY_LSP_TOOL_TIMEOUT_SCALE:-$value}"
    return 0
}

# Hand the enable_rfc_offline plugin option to the engine's RFC offline mode,
# just before a launcher starts its server.
# Usage: export_rfc_offline
#
# Reads the option as Claude Code renders it into the server's environment,
# CLAUDE_PLUGIN_OPTION_ENABLE_RFC_OFFLINE, and its older variable,
# IVY_LSP_RFC_OFFLINE, through plugin_flag. The option is off by default, so
# either name saying on turns the mode on (ADR 0005), and IVY_LSP_RFC_OFFLINE is
# then exported as 1 whatever it held: an inherited 0 cannot undo a stored on.
# Off, nothing is exported, so an inherited variable, then the engine's config
# file, then its own default decide, which an export here would hide. Always
# returns 0, so a bare call is safe under `set -e`.
export_rfc_offline() {
    if plugin_flag enable_rfc_offline IVY_LSP_RFC_OFFLINE 0; then
        export IVY_LSP_RFC_OFFLINE=1
    fi
    return 0
}

# Hand the enable_prewarm_model and enable_prewarm_graph plugin options to the
# engine's two pre-warm stages, just before a launcher starts its server.
# Usage: export_prewarm_stages
#
# Reads each option as Claude Code renders it into the server's environment,
# CLAUDE_PLUGIN_OPTION_ENABLE_PREWARM_MODEL and its graph twin, beside its older
# variable, IVY_LSP_PREWARM_MODEL or IVY_LSP_PREWARM_GRAPH, through plugin_flag.
# Both options are off by default (the MCP server then loads its stored indexes
# at the first call that needs them), so either
# name saying on turns that stage on (ADR 0005), and its variable is then
# exported as 1 whatever it held: an inherited 0 cannot undo a stored on. Off,
# nothing is exported, so an inherited variable, then the engine's config file,
# then its own default decide, which an export here would hide. The two stages
# are read apart. Only the MCP server pre-warms a graph; the language server's
# sidecar reads the model stage alone. Always returns 0, so a bare call is safe
# under `set -e`.
export_prewarm_stages() {
    if plugin_flag enable_prewarm_model IVY_LSP_PREWARM_MODEL 0; then
        export IVY_LSP_PREWARM_MODEL=1
    fi
    if plugin_flag enable_prewarm_graph IVY_LSP_PREWARM_GRAPH 0; then
        export IVY_LSP_PREWARM_GRAPH=1
    fi
    return 0
}
