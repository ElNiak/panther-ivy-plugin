# shellcheck shell=bash
# Cache reader helpers for the panther-ivy-plugin statusline.
#
# statusline_cache_load() fetches every field the segments need in ONE jq
# call PER EXISTING CACHE FILE, leaving the segment renderers free of
# subprocess spawns: a render reads its cache with one jq spawn per file. It
# used to add one python spawn (~41 ms, ticket 03) to compute the age of `mcp`
# and `lsp`, which statusline-renderer map ticket 22 retired with the age
# threshold itself (ticket 05 Q1/Q2): nothing in the bar is "stale" any more.
#
# Two is the ceiling, and it is a budget rather than an implementation detail:
# the per-protocol sections live in the selected group's partition (hook-review
# ticket 39) and this session's own `mcp` / `lsp` in its session file, in its
# Session folder, so a render reads at most those two files. The caller no longer pre-validates either file with a separate
# `jq -e .` pass — an invalid body (or a wrong `version`) is detected by that
# same pass and flagged per file in STC_SESSION_ERROR / STC_GROUP_ERROR, which
# is what keeps the count at two.

# Print the cache key of a Workspace root: the first twelve hex digits of the
# SHA-1 of its path string, as `paths.py::_workspace_digest` computes it. One
# spawn (`shasum`); the twelve are taken by parameter expansion, not `cut`.
statusline_workspace_digest() {
    local sum
    sum="$(printf '%s' "$1" | shasum -a 1)"
    printf '%s' "${sum:0:12}"
}

# Print the digest of ROOT for the path function below: the one main.sh
# computed once per render when ROOT is the root it hashed
# (STATUSLINE_DIGEST_ROOT / STATUSLINE_WORKSPACE_DIGEST), else a fresh one.
# The paths of a render used to hash the same root three times, each with
# `printf | shasum | cut` -- six spawns (statusline-renderer map, ticket 23 site
# 2, from ticket 11 Q2); the group file is the one path still hashed. main.sh
# sets the pair in its own shell: a path function runs inside `$(...)`, where
# an assignment would die with the subshell.
_statusline_digest_for() {
    if [ -n "${STATUSLINE_WORKSPACE_DIGEST:-}" ] \
        && [ "$1" = "${STATUSLINE_DIGEST_ROOT:-}" ]; then
        printf '%s' "$STATUSLINE_WORKSPACE_DIGEST"
    else
        statusline_workspace_digest "$1"
    fi
}

# Resolve the cache path for a (workspace_root, active_group) bucket.
# Priority:
#   1. $PANTHER_IVY_STATUSLINE_CACHE_PATH (test override — short-circuits all path computation)
#   2. $PANTHER_IVY_STATUSLINE_CACHE_ROOT/<hash>/<active_group>/statusline.json (test override)
#   3. ~/.claude/panther-ivy-plugin/cache/<hash>/<active_group>/statusline.json (default)
#
# The active_group component matches the Python writer side
# (statusline_cache.cache_path_for): when the second argument is empty or
# missing, the path falls through to the "default" partition, mirroring
# Python's `_normalize_active_group(None) -> "default"`.
statusline_cache_path() {
    local workspace_root="$1"
    local active_group="${2:-default}"
    if [ -n "${PANTHER_IVY_STATUSLINE_CACHE_PATH:-}" ]; then
        echo "$PANTHER_IVY_STATUSLINE_CACHE_PATH"
        return 0
    fi
    [ -n "$active_group" ] || active_group="default"
    local hash
    hash="$(_statusline_digest_for "$workspace_root")"
    local root="${PANTHER_IVY_STATUSLINE_CACHE_ROOT:-$HOME/.claude/panther-ivy-plugin/cache}"
    echo "$root/$hash/$active_group/statusline.json"
}

# This session's two files live at the top level of its Session folder, which
# `workspace.sh::statusline_session_folder` finds: `statusline-session.json`
# (its Session sections) and `statusline-current-test.json` (its Current test
# file per group). They are not in the cache, and no variable overrides either
# path; a test redirects IVY_OBSERVABILITY_DIR instead.
STATUSLINE_SESSION_FILE_NAME="statusline-session.json"
STATUSLINE_CURRENT_TEST_FILE_NAME="statusline-current-test.json"

# Read every scalar the segments need out of ONE cache file, into the global
# array _STC_FIELDS (19 entries, one per line, in the fixed order below).
#
# A while-read loop is portable across bash 3.2 (macOS system bash) and 4+
# (Linux); mapfile/readarray is 4+ only. Reading line-by-line preserves empty
# fields that an `IFS=$'\t' read` would otherwise collapse.
#
# Returns 3 when the file is **unreadable**: fewer than 19 fields (a corrupt
# or non-object JSON body), or a `version` other than 1 — absent included,
# since every writer stamps it and the writers' `_read_cache` treats a
# mismatch the same way (statusline-renderer map, ticket 06 Q5).
#
# `workspace.protocol` was field 0 until statusline-renderer ticket 17: the
# protocol segment fell back to it, and ticket 08 Q7 dropped that fallback, so
# nothing reads it here. `test_file.path` took its place (08 Q4/Q5). The two
# `last_checked_at` fields went with ticket 22: the writers still stamp them
# (hook-review ticket 39, R5), and the bar no longer reads an age.
# `lsp.indexing.phase` (field 5) came with ticket 21: `scan` or `merge`, the
# stage of the LSP's Phase 1 its `done`/`total` count. `model.status` and
# `model.late` (fields 11 and 12) came with ticket 52, after `version` so no
# earlier index moved; `late` is `1` for a build past its reporting deadline.
#
# The three `claim` fields (13 to 15) are the first held ticket's map, its
# number, and how many more tickets the section lists (empty for none). Each
# is empty unless the section has the shape its writer gives it -- an object
# whose `tickets` is a list of objects with a string `where` and a string `id`
# -- so a `claim` of any other shape hides the token and never makes the file
# unreadable. The number is never converted, so `04` stays `04`. They come
# last, where a stray newline in one could garble only the token itself.
#
# The three `specialist` fields (16 to 18) are the specialist
# dispatched last, `1` while an entry of `running` names it, and how many other
# entries `running` holds (empty for none). Guarded like the claim's: a name
# that is not a string hides the token, a `running` that is not a list, or an
# entry without a string `id` and `agent`, marks and counts nothing, and no
# shape makes the file unreadable.
_statusline_read_cache_fields() {
    local cache_file="$1"
    _STC_FIELDS=()
    local _line
    while IFS= read -r _line; do
        _STC_FIELDS[${#_STC_FIELDS[@]}]="$_line"
    done < <(jq -r '
        (.workflow.name // ""),
        (.workflow.phase // ""),
        (.lsp.status // ""),
        (if (.lsp.indexing.done // null) == null then "" else (.lsp.indexing.done|tostring) end),
        (if (.lsp.indexing.total // null) == null then "" else (.lsp.indexing.total|tostring) end),
        (.lsp.indexing.phase // ""),
        (.mcp.status // ""),
        (if (.mcp.latency_ms // null) == null then "" else (.mcp.latency_ms|tostring) end),
        (.test_file.basename // ""),
        (.test_file.path // ""),
        (.version // "" | tostring),
        (.model.status // ""),
        (if (.model.late // false) == true then "1" else "" end),
        ((.claim | objects | .tickets | arrays | .[0] | objects | .where | strings) // ""),
        ((.claim | objects | .tickets | arrays | .[0] | objects | .id | strings) // ""),
        (((.claim | objects | .tickets | arrays | length) // 0) as $n
            | if $n > 1 then ($n - 1 | tostring) else "" end),
        ((.specialist | objects | .agent | strings) // ""),
        ((.specialist | objects | (.agent | strings) as $a
            | [(.running | arrays // [])[] | objects
                | select((.id | type) == "string" and (.agent | type) == "string")]
            | if any(.[]; .agent == $a) then "1" else "" end) // ""),
        ((.specialist | objects | (.agent | strings) as $a
            | [(.running | arrays // [])[] | objects
                | select((.id | type) == "string" and (.agent | type) == "string")]
            | length - (if any(.[]; .agent == $a) then 1 else 0 end)
            | if . > 0 then tostring else "" end) // "")
    ' "$cache_file" 2>/dev/null)
    [ "${#_STC_FIELDS[@]}" -ge 19 ] || return 3
    [ "${_STC_FIELDS[10]}" = "1" ] || return 3
    return 0
}

# Load all fields from the two cache files into shell variables. Sets:
#   STC_WF_NAME, STC_WF_PHASE
#   STC_LSP_STATUS, STC_LSP_IDX_DONE, STC_LSP_IDX_TOTAL, STC_LSP_IDX_PHASE
#   STC_MCP_STATUS, STC_MCP_LATENCY
#   STC_MODEL_STATUS, STC_MODEL_LATE
#   STC_CLAIM_WHERE, STC_CLAIM_ID, STC_CLAIM_MORE
#   STC_SPECIALIST_AGENT, STC_SPECIALIST_RUNNING, STC_SPECIALIST_MORE
#   STC_TESTFILE, STC_TESTFILE_PATH
#
# The three STC_CLAIM_* come from the session file's `claim` and from nowhere
# else: the tickets a session holds are its own, so a `claim` in a group file
# is not read, and an unreadable session file leaves them empty. The three
# STC_SPECIALIST_* come from its `specialist` the same way.
#
# Takes `<session> <group>`. The **session** file is this session's own and
# carries its Session sections, `mcp`, `lsp` and, since ticket 52, `model`
# (statusline-renderer map, ticket 19, from ticket 10 Q1, Q5 and Q9); an empty
# path — no session id on stdin, or no Session folder found — leaves their
# segments empty, which renders `?`. The **group** file
# carries the per-protocol sections, `workflow` and `test_file` (hook-review
# ticket 39, R2). Until 19 the first argument was the `default` partition,
# where `mcp` and `lsp` were filed as workspace-wide; it still holds
# `workspace`, which no segment renders, so it is not read.
#
# Cost: one jq pass per EXISTING distinct file, so two at most and one when the
# two paths are the same file (only when a test points the group file's
# override at the session file). A missing file
# leaves only its own segments empty; the caller decides whether *neither* file
# existing is a cold start.
#
# An **unreadable** file (see `_statusline_read_cache_fields`) also leaves only
# its own segments empty, and says so: STC_SESSION_ERROR / STC_GROUP_ERROR are
# set to 1 for the file that failed (both, when the two paths are one file),
# and the caller puts `[ivy: cache error]` where that file's segments would be
# (statusline-renderer map, ticket 06 Q1/Q4, and 10 Q11 for the session file).
# Until then one bad file blanked the whole Ivy half, hiding the healthy one.
#
# Missing / null fields become empty strings.
statusline_cache_load() {
    local session_file="$1"
    local group_file="${2:-$1}"
    STC_WF_NAME=""; STC_WF_PHASE=""
    STC_LSP_STATUS=""; STC_LSP_IDX_DONE=""; STC_LSP_IDX_TOTAL=""; STC_LSP_IDX_PHASE=""
    STC_MCP_STATUS=""; STC_MCP_LATENCY=""
    STC_MODEL_STATUS=""; STC_MODEL_LATE=""
    STC_CLAIM_WHERE=""; STC_CLAIM_ID=""; STC_CLAIM_MORE=""
    STC_SPECIALIST_AGENT=""; STC_SPECIALIST_RUNNING=""; STC_SPECIALIST_MORE=""
    STC_TESTFILE=""; STC_TESTFILE_PATH=""
    STC_SESSION_ERROR=0; STC_GROUP_ERROR=0

    command -v jq >/dev/null 2>&1 || return 2

    local same=0
    [ "$session_file" = "$group_file" ] && same=1

    if [ -n "$session_file" ] && [ -f "$session_file" ] \
        && ! _statusline_read_cache_fields "$session_file"; then
        STC_SESSION_ERROR=1
        [ "$same" = "1" ] && STC_GROUP_ERROR=1
    elif [ -n "$session_file" ] && [ -f "$session_file" ]; then
        STC_LSP_STATUS="${_STC_FIELDS[2]}"
        STC_LSP_IDX_DONE="${_STC_FIELDS[3]}"
        STC_LSP_IDX_TOTAL="${_STC_FIELDS[4]}"
        STC_LSP_IDX_PHASE="${_STC_FIELDS[5]}"
        STC_MCP_STATUS="${_STC_FIELDS[6]}"
        STC_MCP_LATENCY="${_STC_FIELDS[7]}"
        STC_MODEL_STATUS="${_STC_FIELDS[11]}"
        STC_MODEL_LATE="${_STC_FIELDS[12]}"
        STC_CLAIM_WHERE="${_STC_FIELDS[13]}"
        STC_CLAIM_ID="${_STC_FIELDS[14]}"
        STC_CLAIM_MORE="${_STC_FIELDS[15]}"
        STC_SPECIALIST_AGENT="${_STC_FIELDS[16]}"
        STC_SPECIALIST_RUNNING="${_STC_FIELDS[17]}"
        STC_SPECIALIST_MORE="${_STC_FIELDS[18]}"
        if [ "$same" = "1" ]; then
            STC_WF_NAME="${_STC_FIELDS[0]}"
            STC_WF_PHASE="${_STC_FIELDS[1]}"
            STC_TESTFILE="${_STC_FIELDS[8]}"
            STC_TESTFILE_PATH="${_STC_FIELDS[9]}"
        fi
    fi

    if [ "$same" = "0" ] && [ -f "$group_file" ]; then
        if _statusline_read_cache_fields "$group_file"; then
            STC_WF_NAME="${_STC_FIELDS[0]}"
            STC_WF_PHASE="${_STC_FIELDS[1]}"
            STC_TESTFILE="${_STC_FIELDS[8]}"
            STC_TESTFILE_PATH="${_STC_FIELDS[9]}"
        else
            STC_GROUP_ERROR=1
        fi
    fi

    export STC_WF_NAME STC_WF_PHASE \
        STC_LSP_STATUS STC_LSP_IDX_DONE STC_LSP_IDX_TOTAL STC_LSP_IDX_PHASE \
        STC_MCP_STATUS STC_MCP_LATENCY STC_MODEL_STATUS STC_MODEL_LATE \
        STC_CLAIM_WHERE STC_CLAIM_ID STC_CLAIM_MORE \
        STC_SPECIALIST_AGENT STC_SPECIALIST_RUNNING STC_SPECIALIST_MORE \
        STC_TESTFILE STC_TESTFILE_PATH STC_SESSION_ERROR STC_GROUP_ERROR
    return 0
}

# Load this session's Current test file for its group, from its current-test
# file. Sets:
#   STC_SESSION_TEST_FILE      — the group's test_file.basename, or "" when absent
#   STC_SESSION_TEST_FILE_PATH — the group's test_file.path, or "" when absent
#
# Takes `<file> <group>`. The file keeps one entry per group the session has
# worked in, under `groups`, so after a switch the bar shows the new group's
# test, not the previous one's; a segment renders the basename and tests the
# path (the Current test file, statusline-renderer ticket 08 Q4/Q5, landed by
# 17). Both fields and the file's own `version` come from one jq pass.
#
# Best-effort: a missing file, missing jq, a corrupt body, no entry for the
# group, or a `version` other than 1 (absent included) leaves both empty,
# silently, so the segment renderers fall through to the group file's values
# from statusline_cache_load -- no `[ivy: cache error]` token
# (statusline-renderer map, ticket 06 Q6). `read_current_test` drops a
# mismatched version the same way.
statusline_current_test_load() {
    local current_test_file="$1"
    local group="${2:-default}"
    STC_SESSION_TEST_FILE=""
    STC_SESSION_TEST_FILE_PATH=""

    if [ -n "$current_test_file" ] && [ -f "$current_test_file" ] \
        && command -v jq >/dev/null 2>&1; then
        local _ct_fields=() _line
        while IFS= read -r _line; do
            _ct_fields[${#_ct_fields[@]}]="$_line"
        done < <(jq -r --arg g "$group" '
            (.groups[$g].test_file.basename // ""),
            (.groups[$g].test_file.path // ""),
            (.version // "" | tostring)' "$current_test_file" 2>/dev/null)
        if [ "${#_ct_fields[@]}" -ge 3 ] && [ "${_ct_fields[2]}" = "1" ]; then
            STC_SESSION_TEST_FILE="${_ct_fields[0]}"
            STC_SESSION_TEST_FILE_PATH="${_ct_fields[1]}"
        fi
    fi

    export STC_SESSION_TEST_FILE STC_SESSION_TEST_FILE_PATH
    return 0
}

# Render a `<prefix>:<body>` segment, the LSP and MCP segments' shared form:
# `$body` in `$color`, then `$suffix` verbatim after the color reset (e.g. the
# MCP warn emoji). Its stale form -- dim, with a `?` (or, after a failed global,
# `!`) after the body -- went with the age threshold (statusline-renderer map,
# ticket 22, from ticket 05 Q1, Q2 and Q4).
statusline_render_segment() {
    local prefix="$1"
    local color="$2"
    local body="$3"
    local suffix="${4:-}"
    printf '%s:%s%s%s%s' "$prefix" "$color" "$body" "$C_RESET" "$suffix"
}
