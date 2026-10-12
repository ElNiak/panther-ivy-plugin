# shellcheck shell=bash
# Protocol segment: emoji + protocol name in bold white.
#
# Reads STC_PROTOCOL alone — this session's selected group, which main.sh
# takes from the session's `selection` section. No group → segment hidden.
#
# Until statusline-renderer ticket 17 it fell back to STC_WS_PROTOCOL, the
# cache's `workspace.protocol` memo that workspace/change-notify.py writes, so
# a session with no selection showed whichever group some session had last
# chosen. Ticket 08 Q7 dropped the fallback, and no writer files the
# selection in `workspace` any more: it is the session's own section.

render_protocol() {
    local protocol="${STC_PROTOCOL:-}"
    [ -n "$protocol" ] || return 0
    printf '%s%s%s%s' "$EMO_PROTOCOL" "$C_BOLD" "$protocol" "$C_RESET"
}
