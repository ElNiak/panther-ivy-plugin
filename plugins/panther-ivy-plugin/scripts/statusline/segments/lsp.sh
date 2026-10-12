# shellcheck shell=bash
# LSP segment: lsp:ready | lsp:idx scan 12/40 | lsp:idx 12/40 | lsp:indexing | lsp:starting
#              | lsp:down | lsp:not started | lsp:?
# Reads STC_LSP_* populated by statusline_cache_load(), from this session's
# own file (statusline-renderer map, ticket 19).
#
# The segment is the last state a writer recorded, however old (ticket 22,
# from ticket 05 Q2): `?` means never written, or `unknown`. LSP liveness is
# the readiness gates' job, not the bar's. Until 22 the segment dimmed with `?`
# once its `last_checked_at` was 60 s old, which was the look more than 92 % of
# the time (ticket 03).

render_lsp() {
    local status="${STC_LSP_STATUS:-unknown}"
    [ -z "$status" ] && status="unknown"

    local color="" body=""
    case "$status" in
        ready)
            color="$C_GREEN"; body="ready" ;;
        indexing)
            color="$C_YELLOW"
            if [ -n "${STC_LSP_IDX_DONE:-}" ] && [ -n "${STC_LSP_IDX_TOTAL:-}" ]; then
                # The stage the count belongs to, `scan` then `merge` (ticket 21's
                # user ruling: `lsp:idx scan 412/646`). Any other word is dropped
                # rather than printed, and the count alone renders as before.
                case "${STC_LSP_IDX_PHASE:-}" in
                    scan|merge)
                        body="idx ${STC_LSP_IDX_PHASE} ${STC_LSP_IDX_DONE}/${STC_LSP_IDX_TOTAL}" ;;
                    *)
                        body="idx ${STC_LSP_IDX_DONE}/${STC_LSP_IDX_TOTAL}" ;;
                esac
            else
                body="indexing"
            fi
            ;;
        starting)
            color="$C_YELLOW"; body="starting" ;;
        down)
            color="$C_RED"; body="down" ;;
        "not started")
            # Claude Code launches its LSP at the first .ivy edit or LSP request;
            # none yet is a fact, not a missing reading (Statusline Repair 61, R8).
            color="$C_DIM"; body="not started" ;;
        *)
            color="$C_DIM"; body="?" ;;
    esac

    statusline_render_segment "lsp" "$color" "$body"
}
