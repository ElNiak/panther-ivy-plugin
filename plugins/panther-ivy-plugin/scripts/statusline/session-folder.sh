# shellcheck shell=bash
# Where a session's folder is when the workspace's own .observability is not used.
#
# Sourced by workspace-common.sh, for the stand-in of the launchers, and by
# workspace.sh. The hooks' own forms are lib/brought_links.py and
# lib/hook_utils/workspace.py; tests/test_log_dir_parity.py asks all of them the cases in
# which they agree. They differ for a link that the repository holds and that leads to
# nothing, or to a closed folder, inside the workspace: here it leads out, because the shell
# cannot say where it ends, and in Python it does not. No folder can be made through it, so
# no file is missed. Nothing here starts a program unless a link stands on the way.

# Whether the repository leads <workspace>/.observability/sessions/<session id> out of the
# workspace by a symbolic link that it holds. A link that the user made is followed. One that
# leads to nothing counts as leading out, and no answer from git as "the repository holds it".
# Usage: repository_leads_out <workspace> <session id>
repository_leads_out() {
    local here="$1" workspace="" other="" name real
    for name in .observability sessions "$2"; do
        here="${here%/}/$name"
        [ -L "$here" ] || continue
        [ -n "$workspace" ] || workspace="$(cd "$1/" 2>/dev/null && pwd -P)" || return 1
        real="$(cd "$here" 2>/dev/null && pwd -P)" || real=""
        case "$real/" in "${workspace%/}"/*) continue ;; esac
        if [ -n "$other" ]; then
            case "$real/" in "${other%/}"/*) continue ;; esac
        fi
        if _held_by_a_repository "$here"; then return 0; fi
        other="$(_nearest_repository "$real")" || other=""
    done
    return 1
}

# The working tree that the real path <folder> lies in; non-zero without one.
_nearest_repository() {
    local folder="$1"
    [ -n "$folder" ] || return 1
    while ! _is_a_name "${folder%/}/.git"; do
        [ "$folder" != / ] || return 1
        folder="${folder%/*}"
        folder="${folder:-/}"
    done
    printf '%s\n' "$folder"
}

# Whether git lists <link>, or cannot say. The links are compared by the number of their entry in
# the file system: it can find one link under several names, by the case of a letter, and git
# holds one of them.
_held_by_a_repository() {
    local folder top held entry
    folder="$(cd "${1%/*}/" 2>/dev/null && pwd -P)" || return 0
    _nearest_repository "$folder" >/dev/null || return 1
    entry="$(_entry_number "$1")" && [ -n "$entry" ] || return 0
    top="$(_reading_git "$folder" rev-parse --show-toplevel)" || return 0
    held="$(
        cd "$top/" 2>/dev/null || exit 1
        # `-z` ends each name with a NUL, which no other tool here reads by the line.
        _reading_git . ls-files --stage -z | LC_ALL=C tr '\0\n' '\n\0' \
            | LC_ALL=C sed -n $'s/^120000 [^\t]*\t//p' | LC_ALL=C tr '\0\n' '\n\0' \
            | xargs -0 ls -di -- 2>/dev/null | sed 's/^ *//; s/ .*//'
        exit "${PIPESTATUS[0]}"
    )" || return 0
    case $'\n'"$held"$'\n' in *$'\n'"$entry"$'\n'*) return 0 ;; esac
    return 1
}

# The number of the entry <link>. Only the first line has it: the path may hold a line break.
# Usage: _entry_number <link>
_entry_number() { ls -di -- "$1" 2>/dev/null | sed -n '1{s/^ *//;s/ .*//;p;}'; }

# Whether git would take a bare repository for the one that <folder> lies in: the question of
# lib/git_env.py's _bare_repository_around. One can come along in a clone, and its configuration
# can name any command.
_in_a_bare_repository() {
    local folder
    folder="$(cd "$1" 2>/dev/null && pwd -P)" || return 1
    while ! _is_a_name "${folder%/}/.git"; do
        if _is_a_name "${folder%/}/HEAD"; then
            if _is_a_name "${folder%/}/commondir"; then return 0; fi
            if _is_a_name "${folder%/}/objects" && _is_a_name "${folder%/}/refs"; then return 0; fi
        fi
        [ "$folder" != / ] || return 1
        folder="${folder%/*}"
        folder="${folder:-/}"
    done
    return 1
}
_is_a_name() { [ -e "$1" ] || [ -L "$1" ]; }

# git for a call that only reads, in a folder that may have come from someone else: in the
# environment and with the options of lib/git_env.py's run_git, and as there in no bare repository.
# Usage: _reading_git <folder> <command> [<argument>...]
_reading_git() (
    for name in "${!GIT_@}"; do
        case "$name" in
            GIT_CEILING_DIRECTORIES | GIT_DISCOVERY_ACROSS_FILESYSTEM | GIT_CONFIG_*) ;;
            *) unset "$name" ;;
        esac
    done
    export GIT_OPTIONAL_LOCKS=0
    cd "$1" 2>/dev/null || exit 1
    shift
    if _in_a_bare_repository .; then exit 1; fi
    exec git -c safe.bareRepository=explicit -c core.fsmonitor=false "$@" 2>/dev/null
)

# The folder of the temporary folder that holds the sessions of this user, or the one in Claude
# Code's folder when the first is a link or another user's: the last level of
# lib/hook_utils/workspace.py's resolve_log_dir_with_source. Like Python's tempfile it passes over
# a TMPDIR that is no folder, or in which no file can be made, and makes a relative one absolute.
# Sets: TEMPORARY_RECORDS_ROOT
temporary_records_root() {
    for TEMPORARY_RECORDS_ROOT in "${TMPDIR:-}" "${TEMP:-}" "${TMP:-}" /tmp /var/tmp /usr/tmp "$PWD"; do
        case "$TEMPORARY_RECORDS_ROOT" in
            "") continue ;;
            /*) ;;
            *) TEMPORARY_RECORDS_ROOT="$PWD/$TEMPORARY_RECORDS_ROOT" ;;
        esac
        if [ -d "$TEMPORARY_RECORDS_ROOT" ] && [ -w "$TEMPORARY_RECORDS_ROOT" ] \
            && [ -x "$TEMPORARY_RECORDS_ROOT" ]; then
            break
        fi
    done
    TEMPORARY_RECORDS_ROOT="${TEMPORARY_RECORDS_ROOT%/}/ivy-observability-$(id -ru)"
    if [ -L "$TEMPORARY_RECORDS_ROOT" ] \
        || { [ -e "$TEMPORARY_RECORDS_ROOT" ] && [ ! -O "$TEMPORARY_RECORDS_ROOT" ]; }; then
        TEMPORARY_RECORDS_ROOT="${CLAUDE_CONFIG_DIR:-${HOME:-}/.claude}/panther-ivy-plugin/observability"
    fi
}
