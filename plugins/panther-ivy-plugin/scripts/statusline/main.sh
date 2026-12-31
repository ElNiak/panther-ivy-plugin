#!/usr/bin/env bash
# panther-ivy-plugin specialized statusline.
#
# Reads the Claude Code statusline JSON on stdin, detects whether the current
# directory is inside an Ivy protocol workspace, and composes the user's
# existing global statusline with plugin-specific Ivy segments.
#
# Modes (PANTHER_IVY_STATUSLINE_MODE):
#   ivy-only           only Ivy segments
#   minimal            git + model + context + Ivy
#   full-delegate      full global output + Ivy
#   suppress-overlaps  global minus dir + Ivy    (default)
#
# Outside an Ivy workspace this script invokes the user's global statusline
# unchanged. Rendering is cache-driven; hooks maintain the cache at
# ~/.claude/panther-ivy-plugin/cache/<hash>/<group>/statusline.json and, for
# this session's own state, statusline-session.json and
# statusline-current-test.json in the session's Session folder.
#
# Exit code is always 0: a non-zero exit would make Claude Code suppress all
# statusline output, hiding healthy segments along with the failed ones.
#
# Design notes
#   - No `set -e` or ERR trap: either one would fire partway through the
#     pipeline and append fallback text after already-printed output. All
#     fallible commands are guarded explicitly with `|| true` or captured.
#   - `set -u` is OFF to keep the single failure mode of an uninitialized
#     variable from blanking the whole bar. Variables are still initialized
#     defensively at the top of each function.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GLOBAL_STATUSLINE="${PANTHER_IVY_GLOBAL_STATUSLINE:-$HOME/.claude/statusline-command.sh}"

# shellcheck source=colors.sh
source "$SCRIPT_DIR/colors.sh"
# shellcheck source=workspace.sh
source "$SCRIPT_DIR/workspace.sh"
# shellcheck source=cache.sh
source "$SCRIPT_DIR/cache.sh"

# Load segment renderers. Each exports a `render_<name>` function that prints
# its segment or nothing (empty output = hide). A PROJECT.md Mode/Phase segment
# sat between `session` and `lsp` until statusline-renderer map ticket 23: it
# showed the active-workflow flag `wf:` already shows, at the price of the one
# python a render ran, so the user dropped it (23's plan-time ruling P1).
# `model` (statusline-renderer map, ticket 52) follows `mcp`: it is that
# server's semantic model. `claim` follows `session`, so a window's badge and
# the ticket it holds read together. `specialist` follows `workflow`, so the
# workflow and the specialist working on it read together.
#
# This list is the bar's order, and both loops read it: the one below sources
# each segment's file, and the render loop calls each `render_<segment>`.
STATUSLINE_SEGMENTS=(protocol workflow specialist session claim lsp mcp model testfile)
for seg in "${STATUSLINE_SEGMENTS[@]}"; do
    # shellcheck source=segments/protocol.sh
    # shellcheck source=segments/workflow.sh
    # shellcheck source=segments/specialist.sh
    # shellcheck source=segments/session.sh
    # shellcheck source=segments/claim.sh
    # shellcheck source=segments/lsp.sh
    # shellcheck source=segments/mcp.sh
    # shellcheck source=segments/model.sh
    # shellcheck source=segments/testfile.sh
    source "$SCRIPT_DIR/segments/$seg.sh"
done

# The debug log. Once the render has found this session's Session folder and
# the folder exists, the log is `statusline.log` in it, unrotated: the folder
# cap bounds it, as it bounds the servers' logs. Until then -- and in a render
# with no root, no session id or no folder yet, which the renderer never
# creates -- it is the global file below, rotated at 1 MiB with two kept.
_STATUSLINE_FOLDER_LOG=""
_log() {
    [ "${PANTHER_IVY_STATUSLINE_DEBUG:-0}" = "1" ] || return 0
    if [ -n "$_STATUSLINE_FOLDER_LOG" ]; then
        # Only its owner reads a session's file; the subshell keeps the mask here.
        (umask 077 && printf '%s %s\n' "$(date -u +%FT%TZ 2>/dev/null || echo ???)" "$*" \
            >> "$_STATUSLINE_FOLDER_LOG") 2>/dev/null || true
        return 0
    fi
    local log_dir="$HOME/.claude/panther-ivy-plugin/logs"
    mkdir -p "$log_dir" 2>/dev/null || return 0
    local log_file="$log_dir/statusline.log"
    printf '%s %s\n' "$(date -u +%FT%TZ 2>/dev/null || echo ???)" "$*" \
        >> "$log_file" 2>/dev/null || true
    # Rotate at ~1 MB, keep last 2 files. Shift oldest first to avoid the
    # hazard where a failed mv on the older slot leaves an orphaned .1 that
    # the next rotation would overwrite again.
    if [ -f "$log_file" ]; then
        local size
        size="$(wc -c < "$log_file" 2>/dev/null || echo 0)"
        if [ "$size" -gt 1048576 ]; then
            [ -f "${log_file}.1" ] && \
                mv -f "${log_file}.1" "${log_file}.2" 2>/dev/null || true
            mv -f "$log_file" "${log_file}.1" 2>/dev/null || true
        fi
    fi
}

# --- Stdin handling ---------------------------------------------------------
INPUT_JSON=""
if [ ! -t 0 ]; then
    INPUT_JSON="$(cat || true)"
fi

# Extract cwd + session_id from the stdin JSON in ONE jq pass.
#
# Each subprocess costs real time (ticket 03 measured jq 11 ms, shasum 32 ms,
# python 41 ms). Coalescing the two extractions into a single jq invocation
# saves one on every render; the spawn ratchet in tests/statusline/run-tests.sh
# pins how many a render runs (statusline-renderer map, ticket 23).
#
# Output: two newline-separated fields, in this fixed order:
#   <cwd-or-pwd>
#   <session_id-or-empty>
#
# Each jq alternative ends in `// ""`, never `// empty`: `empty` prints no
# line at all, so a payload without cwd fields shifted the session id into
# the cwd slot.
_extract_inputs_from_stdin() {
    local cwd="$PWD"
    local sid=""
    if [ -n "$INPUT_JSON" ] && command -v jq >/dev/null 2>&1; then
        local out
        out="$(printf '%s' "$INPUT_JSON" | jq -r \
            '.workspace.current_dir // .cwd // "",
             .session_id // ""' 2>/dev/null)" || out=""
        if [ -n "$out" ]; then
            local _cwd _sid
            { IFS= read -r _cwd; IFS= read -r _sid; } <<< "$out"
            [ -n "$_cwd" ] && cwd="$_cwd"
            sid="${_sid:-}"
        fi
    fi
    # session_id sanitization: must be filesystem-safe (matches the Python
    # validator regex). An unsafe value silently drops the per-session file
    # paths so a malformed payload cannot escape the Session folder.
    [[ "$sid" =~ ^[A-Za-z0-9_-]+$ ]] || sid=""
    printf '%s\n%s\n' "$cwd" "$sid"
}

{ IFS= read -r CWD; IFS= read -r STATUSLINE_SESSION_ID; } <<< "$(_extract_inputs_from_stdin)"
export STATUSLINE_SESSION_ID

# --- Workspace gate: outside-workspace delegation --------------------------
# We never inject an error token here. If the global script exits non-zero,
# Claude Code will get its partial output, not a synthetic fallback after it.
if ! detect_statusline_workspace "$CWD"; then
    if [ -x "$GLOBAL_STATUSLINE" ]; then
        printf '%s' "$INPUT_JSON" | "$GLOBAL_STATUSLINE" 2>/dev/null || true
    fi
    exit 0
fi

# --- Resolve mode -----------------------------------------------------------
MODE="${PANTHER_IVY_STATUSLINE_MODE:-suppress-overlaps}"
case "$MODE" in
    ivy-only|minimal|full-delegate|suppress-overlaps) ;;
    *)
        _log "unknown mode '$MODE', defaulting to suppress-overlaps"
        MODE="suppress-overlaps"
        ;;
esac

# --- Timeout tool detection (safeguards hard render budget) ----------------
# If neither `timeout` nor `gtimeout` is available we cannot cap the global
# subprocess. Force ivy-only for this session — a hung global would hang the
# whole status bar otherwise.
TIMEOUT_BIN=""
if command -v timeout >/dev/null 2>&1; then
    TIMEOUT_BIN="timeout"
elif command -v gtimeout >/dev/null 2>&1; then
    TIMEOUT_BIN="gtimeout"
fi
if [ -z "$TIMEOUT_BIN" ] && [ "$MODE" != "ivy-only" ]; then
    _log "neither timeout nor gtimeout found; forcing ivy-only"
    MODE="ivy-only"
fi

_global_elements_for_mode() {
    case "$1" in
        minimal) echo "git model context" ;;
        full-delegate) echo "all" ;;
        suppress-overlaps) echo "git model context files tasks gitextra session diagnostics agents planmode permissions" ;;
        *) echo "" ;;
    esac
}

# --- Invoke global statusline subprocess ------------------------------------
# Budget is deliberately loose (default 1 s). The global statusline often
# shells out to git, cost accounting, and a handful of per-element checks
# that add up to 150–300 ms on real machines. Tightening this back to the
# original 200 ms caused every render to silently collapse to ivy-only
# because the global was killed mid-run. Override per session via
# PANTHER_IVY_STATUSLINE_GLOBAL_TIMEOUT=<seconds>.
_GLOBAL_TIMEOUT="${PANTHER_IVY_STATUSLINE_GLOBAL_TIMEOUT:-1}"

# The global runs beside the Ivy half (statusline-renderer map, ticket 23 site
# 3, from ticket 11 Q3): _start_global starts it before the Ivy segments are
# built and _collect_global waits for it after them, so a render costs the
# slower of the two rather than their sum. Until 23 it ran to completion first.
#
# Its exit code and output come back on descriptor 9, from a process
# substitution, the code on the first line. That needs no temp file, no `rm`
# and no `$!` -- bash 3.2 (macOS's /bin/bash) sets none for a process
# substitution -- and `coproc` would need bash 4.
_GLOBAL_STARTED=0
_start_global() {
    local elements="$1"
    [ -n "$elements" ] || return 0
    [ -x "$GLOBAL_STATUSLINE" ] || return 0
    exec 9< <(
        out="$(CLAUDE_STATUSLINE_ELEMENTS="$elements" \
            "$TIMEOUT_BIN" "$_GLOBAL_TIMEOUT" "$GLOBAL_STATUSLINE" \
            <<< "$INPUT_JSON" 2>/dev/null)"
        printf '%s\n%s' "$?" "$out"
    )
    _GLOBAL_STARTED=1
}

# Sets BASE_OUTPUT (and, on failure, GLOBAL_FAILED) in the calling shell. It
# must be called directly, never inside `$(...)`: a command substitution runs
# in a subshell, which silently discarded the failure mark for as long as the
# global's function printed its result instead (statusline-renderer map,
# ticket 04). A missing code -- the descriptor closed early -- is a failure.
_collect_global() {
    BASE_OUTPUT=""
    [ "$_GLOBAL_STARTED" = "1" ] || return 0
    local rc="" output=""
    IFS= read -r rc <&9
    IFS= read -r -d '' output <&9
    exec 9<&-
    _GLOBAL_STARTED=0
    if [ "$rc" != "0" ]; then
        _log "global statusline failed (rc=${rc:-none}); falling back to ivy-only"
        GLOBAL_FAILED=1
        return 0
    fi
    BASE_OUTPUT="$output"
}

BASE_OUTPUT=""
GLOBAL_FAILED=0
if [ "$MODE" != "ivy-only" ]; then
    _start_global "$(_global_elements_for_mode "$MODE")"
fi

# --- Render Ivy segments ----------------------------------------------------
# This session's own file comes first: the group the session has selected is
# its `selection` section, and the group decides which partition is read.
SESSION_FILE=""
CURRENT_TEST_FILE=""
if [ -n "$STATUSLINE_SESSION_ID" ] \
    && statusline_session_folder "$CWD" "$STATUSLINE_SESSION_ID"; then
    SESSION_FILE="$STATUSLINE_SESSION_FOLDER/$STATUSLINE_SESSION_FILE_NAME"
    CURRENT_TEST_FILE="$STATUSLINE_SESSION_FOLDER/$STATUSLINE_CURRENT_TEST_FILE_NAME"
    [ -d "$STATUSLINE_SESSION_FOLDER" ] \
        && _STATUSLINE_FOLDER_LOG="$STATUSLINE_SESSION_FOLDER/statusline.log"
fi
STATUSLINE_ACTIVE_GROUP="$(resolve_active_group "$SESSION_FILE")"
export STATUSLINE_ACTIVE_GROUP
# STC_PROTOCOL is the renderer-side authoritative protocol display value:
# this session's selected group, from its `selection` section, not the
# cwd-walked protocol_dir. Falls back to "" so segments/protocol.sh can hide
# the segment when no group is selected (default partition).
if [ "$STATUSLINE_ACTIVE_GROUP" = "default" ]; then
    STC_PROTOCOL=""
else
    STC_PROTOCOL="$STATUSLINE_ACTIVE_GROUP"
fi
export STC_PROTOCOL

# Two files, one bar. CACHE_FILE is the selected group's partition and
# carries `workflow`; SESSION_FILE is
# this session's own file and carries its Session sections, `mcp` / `lsp`
# (statusline-renderer map, ticket 19, from ticket 10 Q1, Q5 and Q9). It sits
# in the session's Session folder, which workspace.sh finds by the launcher's
# root rule, the rule the hooks file under; CURRENT_TEST_FILE, beside it, keeps
# the session's Current test file per group. With no session id on stdin, or no
# folder found, there is no session file, and both server segments render `?`.
#
# The group file's path takes the one digest of the Workspace root, computed
# here, in this shell, once per render (statusline-renderer map, ticket 23 site
# 2, from ticket 11 Q2): the path function runs inside `$(...)`, so it reads
# the digest set here and could not keep one it computed itself. A path given
# by its test override hashes nothing.
STATUSLINE_DIGEST_ROOT=""
STATUSLINE_WORKSPACE_DIGEST=""
if [ -z "${PANTHER_IVY_STATUSLINE_CACHE_PATH:-}" ]; then
    STATUSLINE_DIGEST_ROOT="$STATUSLINE_WORKSPACE_ROOT"
    STATUSLINE_WORKSPACE_DIGEST="$(statusline_workspace_digest "$STATUSLINE_WORKSPACE_ROOT")"
fi
CACHE_FILE="$(statusline_cache_path "$STATUSLINE_WORKSPACE_ROOT" "$STATUSLINE_ACTIVE_GROUP")"
IVY_SEGMENTS=""
if ! command -v jq >/dev/null 2>&1; then
    IVY_SEGMENTS="${EMO_PROTOCOL}${C_DIM}[ivy: jq missing]${C_RESET}"
elif [ ! -f "$CACHE_FILE" ] && { [ -z "$SESSION_FILE" ] || [ ! -f "$SESSION_FILE" ]; }; then
    # The cold-start visual, and only here: one file present is enough to
    # render its own half of the bar.
    IVY_SEGMENTS="${EMO_PROTOCOL}${C_DIM}[ivy: initializing]${C_RESET}"
else
    # The load doubles as the validity check (one jq pass per existing file,
    # see cache.sh's header) and flags each unreadable file on its own.
    statusline_cache_load "$SESSION_FILE" "$CACHE_FILE"
    CACHE_ERROR_TOKEN="${C_DIM}[ivy: cache error]${C_RESET}"
    if [ "$STC_SESSION_ERROR" = "1" ] || [ "$STC_GROUP_ERROR" = "1" ]; then
        _log "cache unreadable: session=$STC_SESSION_ERROR ($SESSION_FILE) group=$STC_GROUP_ERROR ($CACHE_FILE)"
    fi
fi
if [ -z "$IVY_SEGMENTS" ] && [ "${STC_SESSION_ERROR:-0}" = "1" ] && [ "${STC_GROUP_ERROR:-0}" = "1" ]; then
    # Nothing readable at all: the single token, as before.
    IVY_SEGMENTS="${EMO_PROTOCOL}${CACHE_ERROR_TOKEN}"
elif [ -z "$IVY_SEGMENTS" ]; then
    # The current-test load is best-effort: no entry for this group leaves
    # STC_SESSION_* empty, so the test-file segment is hidden.
    if [ -n "$CURRENT_TEST_FILE" ]; then
        statusline_current_test_load "$CURRENT_TEST_FILE" "$STATUSLINE_ACTIVE_GROUP" || \
            _log "current_test_load returned non-zero"
    fi
    # One unreadable file blanks only its own half (statusline-renderer map,
    # ticket 06 Q1/Q4, and 10 Q11 for the session file): the token stands where
    # that file's first segment would be — `wf` for the group file, `lsp` for
    # this session's — and the session file's other segments (`mcp`, `model`) are
    # left out. `test` needs no arm below: its value is in a third file, the
    # session's current-test file. Nor do `tk` and `sp`, which are this session's
    # too: the loader leaves their values empty when the session file is
    # unreadable, so they print nothing.
    parts=()
    for seg in "${STATUSLINE_SEGMENTS[@]}"; do
        render_fn="render_$seg"
        case "$render_fn" in
            render_workflow)
                [ "$STC_GROUP_ERROR" = "1" ] && { parts+=("$CACHE_ERROR_TOKEN"); continue; } ;;
            render_lsp)
                [ "$STC_SESSION_ERROR" = "1" ] && { parts+=("$CACHE_ERROR_TOKEN"); continue; } ;;
            render_mcp|render_model)
                [ "$STC_SESSION_ERROR" = "1" ] && continue ;;
        esac
        out="$("$render_fn" 2>/dev/null || true)"
        [ -n "$out" ] && parts+=("$out")
    done
    if [ "${#parts[@]}" -gt 0 ]; then
        IVY_SEGMENTS="${parts[0]}"
        for ((i = 1; i < ${#parts[@]}; i++)); do
            IVY_SEGMENTS="${IVY_SEGMENTS} · ${parts[i]}"
        done
    fi
fi

# The global has had the whole Ivy half to finish; wait for whatever is left.
_collect_global

# --- Final assembly ---------------------------------------------------------
# A failed global (non-zero exit, or killed at its timeout) leaves a dim `!`
# where its text would be -- `! │ 🐍 bgp · …` -- whatever the segments show
# (statusline-renderer map, ticket 22, from ticket 05 Q4). Until 22 the `!`
# replaced the stale `?` on the server segments, so it showed only on a stale
# one.
if [ "$GLOBAL_FAILED" = "1" ]; then
    BASE_OUTPUT="${C_DIM}!${C_RESET}"
fi
if [ -n "$BASE_OUTPUT" ] && [ -n "$IVY_SEGMENTS" ]; then
    printf '%s │ %s\n' "$BASE_OUTPUT" "$IVY_SEGMENTS"
elif [ -n "$BASE_OUTPUT" ]; then
    printf '%s\n' "$BASE_OUTPUT"
else
    printf '%s\n' "$IVY_SEGMENTS"
fi

exit 0
