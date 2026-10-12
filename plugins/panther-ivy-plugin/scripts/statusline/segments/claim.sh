# shellcheck shell=bash
# Ticket segment: tk:<map>/<number>[ +N], the map name truncated to 20 chars
# with `…`.
#
# Shows the ticket this session holds: the first entry of the `claim` Session
# section of its own file, and ` +N` when the section lists N more. Reads
# STC_CLAIM_* populated by statusline_cache_load(), so it costs no spawn.
#
# The number is printed as stored -- `04` stays `04` -- and is not cut.
#
# Renders nothing when the session holds no ticket. That is the ordinary
# state, not a missing reading, so there is no `tk:?`. An entry without a map
# or without a number renders nothing either.

_STATUSLINE_CLAIM_MAP_MAXLEN=20

render_claim() {
    local where="${STC_CLAIM_WHERE:-}"
    local id="${STC_CLAIM_ID:-}"
    [ -n "$where" ] && [ -n "$id" ] || return 0

    if [ "${#where}" -gt "$_STATUSLINE_CLAIM_MAP_MAXLEN" ]; then
        local keep=$((_STATUSLINE_CLAIM_MAP_MAXLEN - 1))
        where="${where:0:keep}…"
    fi
    local more=""
    [ -n "${STC_CLAIM_MORE:-}" ] && more=" +${STC_CLAIM_MORE}"
    printf 'tk:%s/%s%s' "$where" "$id" "$more"
}
