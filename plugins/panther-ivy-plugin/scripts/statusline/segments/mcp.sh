# shellcheck shell=bash
# MCP segment: mcp:up 34ms | mcp:starting | mcp:down ⚠ | mcp:?
# Reads STC_MCP_* populated by statusline_cache_load(), from this session's
# own file (statusline-renderer map, ticket 19). The `NNms` is the time
# `mcp/health.py` took to reach this workspace's MCP sidecar: the sidecar this
# session's server delegates to, shared by every session of the workspace
# (ticket 19, plan-time ruling P3).
#
# What the segment rests on is this session's own MCP process, tested live on
# every render (ticket 22, from ticket 05 Q1 and Q5) -- the one thing the
# renderer reads that is not the cache:
#   dead            -> `down ⚠`, whatever the cache says;
#   alive           -> the cached readiness (`up`, `starting`); a cached `down`
#                      or `unknown` disagrees with a live process, so `?` until
#                      a writer runs (Q5), and any other value is `?` too: the
#                      `degraded` branch went with ticket 34, since no writer
#                      records it;
#   no PID file     -> `down ⚠` over a cached `down`, else `?`;
#   undetermined    -> `?`, whatever the cache says.
# A recorded `down` stays until there is evidence of life. A server whose
# relaunch failed leaves no PID file, and `mcp/health.py` keeps the `down` it
# recorded when it finds no evidence either way, so the bar keeps `down ⚠` until
# a live server of this session appears or a new launch clears the section.

# Sets _STATUSLINE_MCP_PID to alive | dead | unknown | none for this session's
# MCP server, from its `mcp-<wshash>-<sid>-<pid>.pid` files in its Session
# folder, STATUSLINE_SESSION_FOLDER (main.sh sets it; no folder found reads
# `none`). Bash builtins only: `kill -0`
# tests a PID without signalling it, and a failure's message is read (one
# fork) only when the first test fails.
#
#   - The name is anchored on the whole session id, as
#     `hooks/scripts/lib/server_evidence.py::_own_pid_file` anchors it: a loose
#     `mcp-*-<sid>-*.pid` also takes a session whose id extends this one's
#     (ticket 22, plan-time ruling P2).
#   - A file holding no number, or 0, is skipped: `kill -0 0` signals the
#     caller's own process group and always succeeds.
#   - "No such process" is dead. "Operation not permitted" means the process
#     exists -- the kernel finds the PID before it checks the permission, which
#     is what a sandbox refuses -- so it is alive (P1). Any other failure is
#     undetermined, never dead. The message is read under LC_ALL=C because a
#     glibc `strerror` translates it.
#   - Several files aggregate as `server_evidence.mcp_pids` does: one alive is
#     enough (a `/mcp` restart leaves the old server's file beside the new
#     one's); otherwise undetermined before dead; no readable file is `none`.
_statusline_mcp_pid_state() {
    _STATUSLINE_MCP_PID="none"
    local sid="${STATUSLINE_SESSION_ID:-}"
    [ -n "$sid" ] || return 0
    local dir="${STATUSLINE_SESSION_FOLDER:-}"
    [ -n "$dir" ] || return 0
    local own="^mcp-[0-9a-f]{12}-${sid}-[0-9]+\.pid\$"
    local f pid err seen_unknown=0 seen_dead=0
    for f in "$dir"/mcp-????????????-"$sid"-*.pid; do
        [ -f "$f" ] || continue
        [[ "${f##*/}" =~ $own ]] || continue
        pid=""
        { IFS= read -r pid || [ -n "$pid" ]; } < "$f" 2>/dev/null
        pid="${pid//[[:space:]]/}"
        [[ "$pid" =~ ^[0-9]+$ ]] || continue
        pid=$((10#$pid))
        [ "$pid" -gt 0 ] || continue
        if kill -0 "$pid" 2>/dev/null; then
            _STATUSLINE_MCP_PID="alive"
            return 0
        fi
        if err="$(LC_ALL=C kill -0 "$pid" 2>&1)"; then
            _STATUSLINE_MCP_PID="alive"
            return 0
        fi
        case "$err" in
            *"No such process"*) seen_dead=1 ;;
            *"Operation not permitted"*) _STATUSLINE_MCP_PID="alive"; return 0 ;;
            *) seen_unknown=1 ;;
        esac
    done
    if [ "$seen_unknown" = "1" ]; then
        _STATUSLINE_MCP_PID="unknown"
    elif [ "$seen_dead" = "1" ]; then
        _STATUSLINE_MCP_PID="dead"
    fi
    return 0
}

render_mcp() {
    local status="${STC_MCP_STATUS:-}"
    _statusline_mcp_pid_state

    local color="" body="" suffix=""
    case "$_STATUSLINE_MCP_PID" in
        dead)
            color="$C_RED"; body="down"; suffix=" $EMO_WARN" ;;
        alive)
            case "$status" in
                up)
                    color="$C_GREEN"; body="up"
                    if [ -n "${STC_MCP_LATENCY:-}" ]; then
                        body="up ${STC_MCP_LATENCY}ms"
                    fi
                    ;;
                starting)
                    color="$C_YELLOW"; body="starting" ;;
                *)
                    color="$C_DIM"; body="?" ;;
            esac
            ;;
        none)
            # No PID file is no evidence of life, so a recorded `down` stands.
            if [ "$status" = "down" ]; then
                color="$C_RED"; body="down"; suffix=" $EMO_WARN"
            else
                color="$C_DIM"; body="?"
            fi
            ;;
        *)
            color="$C_DIM"; body="?" ;;
    esac

    statusline_render_segment "mcp" "$color" "$body" "$suffix"
}
