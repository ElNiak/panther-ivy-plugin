# shellcheck shell=bash
# Test-file segment: test:<basename>, truncated to 20 chars with `…`.
#
# Shows the **Current test file**: the .ivy file this session last wrote or
# edited in the selected workspace (statusline-renderer ticket 08 Q4, landed by
# 17). When the file no longer exists the name gets a dim `✗` after it,
# `test:old.ivy✗` (08 Q5): one `[ -f ]` on the stored path, no spawn. A
# section written before 17 carries no path and renders unmarked, as before.
#
# Reads STC_SESSION_TEST_FILE (this session's entry for its group, in its
# current-test file, populated by statusline_current_test_load) and nothing
# else, so two Claude Code windows in the same workspace+protocol see their OWN
# last-edited file, not whichever wrote most recently. A session with no entry
# for its group shows no segment.

_STATUSLINE_TESTFILE_MAXLEN=20

render_testfile() {
    local basename="${STC_SESSION_TEST_FILE:-}"
    local path="${STC_SESSION_TEST_FILE_PATH:-}"
    [ -n "$basename" ] || return 0

    if [ "${#basename}" -gt "$_STATUSLINE_TESTFILE_MAXLEN" ]; then
        local keep=$((_STATUSLINE_TESTFILE_MAXLEN - 1))
        basename="${basename:0:keep}…"
    fi
    local gone=""
    if [ -n "$path" ] && [ ! -f "$path" ]; then
        gone="${C_DIM}✗${C_RESET}"
    fi
    printf 'test:%s%s' "$basename" "$gone"
}
