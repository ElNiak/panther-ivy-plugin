# shellcheck shell=bash
# Specialist segment: sp:<name>[▸][ +N].
#
# Names the specialist this session dispatched last, from the `specialist`
# Session section of its own file: `▸` while that specialist runs, and ` +N`
# when N other specialists run. The name is the agent's short name without its
# `ivy-` and `-agent`, so `ivy-refiner-agent` reads `refiner`; the maintainer
# command's agent reads `meta`. Reads STC_SPECIALIST_* populated by
# statusline_cache_load(), so it costs no spawn.
#
# Renders nothing when the session dispatched no specialist. That is the
# ordinary state, not a missing reading, so there is no `sp:?`.

render_specialist() {
    local agent="${STC_SPECIALIST_AGENT:-}"
    [ -n "$agent" ] || return 0
    agent="${agent#panther-ivy-plugin:}"
    agent="${agent#ivy-}"
    agent="${agent%-agent}"
    local mark="" more=""
    [ "${STC_SPECIALIST_RUNNING:-}" = "1" ] && mark="▸"
    [ -n "${STC_SPECIALIST_MORE:-}" ] && more=" +${STC_SPECIALIST_MORE}"
    printf 'sp:%s%s%s' "$agent" "$mark" "$more"
}
