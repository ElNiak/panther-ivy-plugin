# shellcheck shell=bash
# Model segment: model:ready | model:building | model:building ! | model:starting
#                | model:failed | model:off | model:?
# Reads STC_MODEL_* populated by statusline_cache_load(), from this session's
# own file (statusline-renderer map, ticket 52).
#
# The semantic model of this session's MCP server -- the thing ivy-tools wait
# on (51's R1/R2) -- as the readiness hooks last read it from the server's log.
# On 2026-10-05 it took 871 s to build with nothing on the bar. ` !` marks a
# build past its reporting deadline (52's plan-time ruling P3), read from the
# engine's `[INDEX-MODEL-DEADLINE]` token, so it costs no spawn. `off` is a
# pre-warm that finished with no model token: the model builds on first use.
# `?` means never written, or a value this segment does not name.

render_model() {
    local status="${STC_MODEL_STATUS:-unknown}"
    [ -z "$status" ] && status="unknown"

    local color="" body=""
    case "$status" in
        ready)
            color="$C_GREEN"; body="ready" ;;
        building)
            color="$C_YELLOW"; body="building"
            [ "${STC_MODEL_LATE:-}" = "1" ] && body="building !"
            ;;
        starting)
            color="$C_YELLOW"; body="starting" ;;
        failed)
            color="$C_RED"; body="failed" ;;
        off)
            color="$C_DIM"; body="off" ;;
        *)
            color="$C_DIM"; body="?" ;;
    esac

    statusline_render_segment "model" "$color" "$body"
}
