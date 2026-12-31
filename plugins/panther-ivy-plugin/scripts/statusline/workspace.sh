# shellcheck shell=bash
# Workspace detection for the panther-ivy-plugin statusline.
#
# Exports after detect_statusline_workspace() on success:
#   STATUSLINE_WORKSPACE_ROOT   — the Workspace root: the real path of the
#                                 nearest directory holding protocol-testing/
#                                 (in PANTHER, panther_ivy/).
#
# Returns 0 if detection succeeded, 1 otherwise.
#
# The cache is keyed on STATUSLINE_WORKSPACE_ROOT. The currently-focused
# protocol and active workflow/test-file are fields inside the cache file
# written by hooks; this script does not need to resolve them to find the
# cache path.
#
# The rule is the writers' (lib/statusline_cache/paths.py::workspace_root_for;
# statusline-renderer map, ticket 18, landing 09's Q5 and Q2), step for step:
# resolve the start to its real path FIRST, then walk it and its ancestors, ten
# levels at most, testing <dir>/protocol-testing before the PANTHER step down
# <dir>/panther/plugins/services/testers/panther_ivy/protocol-testing. There
# is no panther_ivy name check, so a standalone Ivy project gets a bar. Until
# 18 this walked the start's own string path and required the name, so a
# trailing slash, a symlinked root or a link into a protocol directory keyed
# to a directory the writers never wrote -- or climbed to an unrelated
# workspace above. A start that does not exist has no Workspace root.

# shellcheck source=session-folder.sh
source "${BASH_SOURCE[0]%/*}/session-folder.sh"

_statusline_find_workspace_root() {
    local check
    check="$(cd "$1" 2>/dev/null && pwd -P)" || return 1
    [ -n "$check" ] || return 1
    local depth=0
    while [ $depth -lt 10 ]; do
        # $check is already real (the start was resolved; dirname keeps it
        # so); only the step down can pass through a link.
        if [ -d "$check/protocol-testing" ]; then
            echo "$check"
            return 0
        fi
        local candidate="$check/panther/plugins/services/testers/panther_ivy"
        if [ -d "$candidate/protocol-testing" ]; then
            (cd "$candidate" && pwd -P)
            return 0
        fi
        [ "$check" != "/" ] || return 1
        check="$(dirname "$check")"
        depth=$((depth + 1))
    done
    return 1
}

detect_statusline_workspace() {
    STATUSLINE_WORKSPACE_ROOT=""

    local cwd="${1:-$PWD}"
    local workspace_root
    workspace_root="$(_statusline_find_workspace_root "$cwd")" || return 1

    STATUSLINE_WORKSPACE_ROOT="$workspace_root"
    export STATUSLINE_WORKSPACE_ROOT
    return 0
}

# The launcher's root, the root a session's records are filed under: the rule
# of hooks/scripts/lib/workspace_root.py::launcher_workspace_root, step for
# step. It is not the Workspace root above. From a start four or more levels
# below protocol-testing/, or inside a panther_ivy checkout outside PANTHER, it
# is the protocol directory, whose own .ivyworkspace the walk meets first;
# everywhere else the two agree. Used only to find the Session folder; the
# group cache stays keyed on the Workspace root.
#
#   1. IVY_WORKSPACE_ROOT, verbatim and unchecked;
#   2. else the PANTHER root: the first marker root (step a) when it holds
#      protocol-testing/, else the first of ten levels whose PANTHER step down
#      holds protocol-testing/;
#   3. else the first marker root when it holds a .ivyworkspace file.
#
# (a) The first marker root: the start's real path and its ancestors, ten
# levels at most, each tested itself and then at the PANTHER step down; the
# first candidate holding a .ivyworkspace file or a protocol-testing/
# directory. A candidate is printed as the walk composed it, not resolved, as
# the Python does.
_statusline_marker_root() {
    local check="$1"
    local depth=0 candidate
    while [ $depth -lt 10 ]; do
        for candidate in "$check" "${check%/}/panther/plugins/services/testers/panther_ivy"; do
            if [ -f "$candidate/.ivyworkspace" ] || [ -d "$candidate/protocol-testing" ]; then
                echo "$candidate"
                return 0
            fi
        done
        [ "$check" != "/" ] || return 1
        # The parent, by expansion: no dirname spawn, which a render counts.
        check="${check%/*}"
        [ -n "$check" ] || check="/"
        depth=$((depth + 1))
    done
    return 1
}

_statusline_launcher_root() {
    local override="${IVY_WORKSPACE_ROOT:-}"
    if [ -n "${override//[[:space:]]/}" ]; then
        # Path(override): surrounding blanks and a trailing slash go.
        override="${override#"${override%%[![:space:]]*}"}"
        override="${override%"${override##*[![:space:]]}"}"
        [ "$override" = "/" ] || override="${override%/}"
        echo "$override"
        return 0
    fi
    local start
    start="$(cd "$1" 2>/dev/null && pwd -P)" || return 1
    [ -n "$start" ] || return 1
    local marker
    marker="$(_statusline_marker_root "$start")" || marker=""
    if [ -n "$marker" ] && [ -d "$marker/protocol-testing" ]; then
        echo "$marker"
        return 0
    fi
    local check="$start" depth=0 candidate
    while [ $depth -lt 10 ]; do
        candidate="${check%/}/panther/plugins/services/testers/panther_ivy"
        if [ -d "$candidate/protocol-testing" ]; then
            echo "$candidate"
            return 0
        fi
        [ "$check" != "/" ] || break
        # The parent, by expansion: no dirname spawn, which a render counts.
        check="${check%/*}"
        [ -n "$check" ] || check="/"
        depth=$((depth + 1))
    done
    if [ -n "$marker" ] && [ -f "$marker/.ivyworkspace" ]; then
        echo "$marker"
        return 0
    fi
    return 1
}

# Find this session's Session folder, where its statusline files are: the
# order of hooks/scripts/lib/hook_utils/workspace.py::resolve_log_dir_with_source.
#
#   1. $IVY_OBSERVABILITY_DIR/sessions/<session id>, when that is set;
#   2. else <launcher root>/.observability/sessions/<session id>;
#   3. else, when a link that the repository holds leads that folder out of the
#      workspace, the one below the temp folder.
#
# No root and no override is no folder: the writers then write nothing, so the
# temp folder would hold nothing to read.
#
# Usage: statusline_session_folder <start dir> <session id>
# Sets STATUSLINE_SESSION_FOLDER (empty when none is found); returns 0 when
# one is found, 1 otherwise. The folder need not exist yet.
statusline_session_folder() {
    STATUSLINE_SESSION_FOLDER=""
    local start="$1" session_id="$2"
    [ -n "$session_id" ] || return 1
    local explicit="${IVY_OBSERVABILITY_DIR:-}"
    explicit="${explicit#"${explicit%%[![:space:]]*}"}"
    explicit="${explicit%"${explicit##*[![:space:]]}"}"
    if [ -n "$explicit" ]; then
        STATUSLINE_SESSION_FOLDER="${explicit%/}/sessions/$session_id"
        return 0
    fi
    local root
    root="$(_statusline_launcher_root "$start")" || return 1
    if repository_leads_out "$root" "$session_id"; then
        temporary_records_root
        STATUSLINE_SESSION_FOLDER="$TEMPORARY_RECORDS_ROOT/sessions/$session_id"
        return 0
    fi
    STATUSLINE_SESSION_FOLDER="${root%/}/.observability/sessions/$session_id"
    return 0
}

# Resolve this session's selected group: the `group` of the `selection` Session
# section in the session's statusline file, which its hooks write at session
# start and after every `ivy_workspace` call. The renderer reads only its cache:
# never a session's selection file, never a peer session's.
#
# Takes the session file's path. Echoes the validated group name (e.g. "bgp",
# "quic") on stdout, or the sentinel "default" when:
#   - no session file is given, or it is missing (no session id, no folder)
#   - jq is not installed (no JSON parser available)
#   - the file is unreadable / malformed, or its `version` is not 1 (the
#     loader counts such a file as unreadable too)
#   - the section or its group is absent, null or empty (no group selected)
#   - the group fails the safety regex (must be [A-Za-z0-9_-]+)
#   - the group is `sessions`, the name the session files' directory takes
#     beside the partitions
#
# This mirrors `lib/statusline_cache/paths.py::_normalize_active_group` so the bash
# renderer and the Python writers agree on the partition key.
resolve_active_group() {
    local session_file="${1:-}"
    [ -n "$session_file" ] && [ -f "$session_file" ] || { echo "default"; return 0; }
    command -v jq >/dev/null 2>&1 || { echo "default"; return 0; }

    local raw
    raw="$(jq -r 'if .version == 1 then (.selection.group // "") else "" end
        | if . == "" then "default" else . end' \
        "$session_file" 2>/dev/null || echo "default")"
    [ -n "$raw" ] && [ "$raw" != "null" ] || raw="default"

    # Path-safe sanitization: anything outside [A-Za-z0-9_-] collapses to
    # "default" so a malformed session file cannot escape the cache directory.
    if [[ "$raw" =~ ^[A-Za-z0-9_-]+$ ]] && [ "$raw" != "sessions" ]; then
        echo "$raw"
    else
        echo "default"
    fi
}
