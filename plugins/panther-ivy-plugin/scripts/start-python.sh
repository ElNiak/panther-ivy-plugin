#!/usr/bin/env -S bash -p
# Start the plugin's own Python: every hook command, and every other place where
# the plugin runs a Python program of its own.
#
# Usage: start-python.sh [--answer-session-start | --answer-prompt] <arguments for Python...>
#
# The Python version and the packages are named here and nowhere else, so the
# python3 on the user's PATH does not matter. uv keeps an environment that holds
# them in its cache. Each start asks uv where that environment's Python is, then
# replaces this process with it (`exec`). So the program keeps this process's
# parent, standard input, output and error output, and gets its signals; its
# exit code is its own, and nothing stays behind when it is ended. It also gets uv, as
# a child that has ended, so it must not wait for "any" child, as os.wait() does. uv
# exits 2 when it cannot do its work, and Claude Code reads a hook's exit 2 as a
# refusal, of a tool call or of the user's prompt. So the start of a hook never exits 2:
# only a hook that runs does.
#
# uv is asked twice at most, and gets ASK_SECONDS for both. The first time it may
# not use the network, which is enough in every start but the first. The second
# time it may, and that fills its cache. uv never downloads Python here, so a uv that
# finds none is not asked the second time. Only where the cause of that is told is uv
# asked once more, in ASK_SECONDS too.
#
# When uv names no Python, the program does not run, no other Python takes its
# place, and the exit code is 1, which stops no tool call:
#   - a hook says nothing;
#   - two hook commands answer in their hook's place and exit 0, with a line for the user
#     and a text for the model, each with the command that puts it right or, where none
#     is known, the one that shows uv's error: the one of a session's start that carries
#     --answer-session-start, and the one of a prompt that carries --answer-prompt. The
#     second keeps no record of what it said, so its line comes at each prompt until the
#     hooks start again;
#   - any other program gets one line on standard error.
# One exception, for a program that is no hook. A command the model runs may
# stand in a sandbox where uv cannot write its cache, and uv then refuses to
# work. Such a program runs under the Python that uv last named, which
# LAST_PYTHON_FILE keeps.
#
# Written for the bash 3.2 that macOS ships. With `-p` bash reads no BASH_ENV file and no
# exported shell option: either can print into the program's answer, or end the shell
# before its first line, which leaves the answer empty and the exit code 0. The first line
# says it for a start by this file's path, and needs `env -S`, because Linux hands over
# all that follows the program's name there as one argument. A start as `bash <this file>`
# does not read that line, so hooks.json and the launchers say `bash -p` themselves.

# bash exits 2 by itself where it cannot read on, as in a file that an update of the plugin
# has half written. The bash of macOS shows that code here with 256 added. A file that ends
# inside the next line still exits 2; one that ends after it does not.
trap 'case $? in 2 | 258) exit 1 ;; esac' EXIT
set -u
# Where a session exports SHELLOPTS, every bash below this one, such as a uv that is a bash
# script, would get the options of this shell, and `set -u` can stop it.
export -n SHELLOPTS
# A session that exports POSIXLY_CORRECT starts bash in its POSIX mode, in which this
# bash cannot read `ask_uv` and ends with exit code 2.
set +o posix
# The home of some other Python: the one that uv names cannot start with it.
unset PYTHONHOME

PYTHON_VERSION="3.11"
YAML_PACKAGE="pyyaml>=6.0,<7.0"
FLAKES_PACKAGE="pyflakes>=3.0"
# Less than the 5 s that most hook commands have. Twice this is less than the 10 s of the
# two that answer.
ASK_SECONDS=4
# Two lines: what uv was asked for, and the Python it named.
LAST_PYTHON_FILE="${CLAUDE_CONFIG_DIR:-${HOME:-}/.claude}/panther-ivy-plugin/hook-python"
ASKED_FOR="python $PYTHON_VERSION, $YAML_PACKAGE, $FLAKES_PACKAGE"

# The event that is answered in the hook's place.
answers=""
case "${1:-}" in
    --answer-session-start) answers=SessionStart; shift ;;
    --answer-prompt) answers=UserPromptSubmit; shift ;;
esac
is_hook=""
case "${1:-}" in
    */hooks/scripts/*) is_hook=1 ;;
esac

# Take away what stops uv, and would not stop a python3, in the place a hook starts in.
# uv refuses to work in a folder that was deleted, such as a removed worktree, so it
# works from / then. It stays in a folder that exists, because UV_CACHE_DIR and other
# variables may hold a path relative to it. It needs a folder for temporary files, and
# without TMPDIR it takes the system's own. The variables that are unset by name are
# about the user's own project, and uv stops when one names nothing. A relative path in
# one would do so as soon as the session's folder changes. Without a cache uv would
# build an environment that is gone before Python starts.
# uv may be a wrapper that is a bash script, and a BASH_ENV file could print into its
# answer. The program itself keeps its folder and these variables. Usage: in a subshell.
make_ready_for_uv() {
    { pwd -P || cd /; } >/dev/null 2>&1
    [ -d "${TMPDIR-}" ] && [ -w "${TMPDIR-}" ] || unset TMPDIR
    unset UV_WORKING_DIR UV_WORKING_DIRECTORY UV_PROJECT UV_ENV_FILE
    unset UV_CONSTRAINT UV_OVERRIDE UV_BUILD_CONSTRAINT BASH_ENV
    export UV_NO_CACHE=false
}

# Replace this shell with uv, which prints the path of the environment's Python.
# `uv tool run --isolated` looks at no project, no virtual environment and no
# installed tool of the user, and its environment stays in the cache when uv has
# ended. The environment of a plain `uv run --with` does not in newer uv versions.
# Its errors go into the answer, where ask_uv reads that uv finds no Python. The path
# stands on a line of its own behind a mark, so nothing else that uv or a wrapper prints
# can join it or be taken for it.
# Usage, in a subshell: become_uv [<uv option>...]
become_uv() {
    make_ready_for_uv
    exec uv tool run --quiet --isolated --no-python-downloads "$@" \
        --python "$PYTHON_VERSION" --from "$YAML_PACKAGE" --with "$FLAKES_PACKAGE" \
        sh -c 'printf "\npython:%s\n" "$(command -v python)"' </dev/null 2>&1
}

# Ask uv for the Python, and give up when SECONDS comes to ASK_SECONDS. The caller sets it
# to 0, once for all the questions that share the time. SECONDS counts whole ones, so the
# limit comes after three to four seconds, and a read that has begun can add one. uv is this
# shell's child for that time, so a signal that ends this shell ends uv first. Before uv
# starts, a child of the same subshell prints its parent's pid, which uv then has:
# this bash has no BASHPID. A signal can come before that line is read, so the trap
# reads it itself then. Only a SIGKILL, which no trap sees, leaves uv to end by
# itself. A signal does not cut a `read` short, and each read after the first lasts
# a second at most.
#
# uv has answered when it named the Python or has ended. A read that fails in no time has
# met the end of its output, so uv has ended. That end is waited for after the Python is
# named too, because a uv that keeps no cache deletes the environment before it ends. It
# takes milliseconds. A child of a wrapper may hold the output or the error output open for
# as long as it likes, and write to it. So the wait after the answer is one read that gets
# nothing, or lines until SECONDS has grown by two, which is more than a second. With one
# read that gets nothing after such lines it is about three. It counts from where this
# shell sees the answer: that uv has ended is looked for between two reads, so up to one
# read later. What uv wrote before it ended is read in that time, unless a child has filled
# the pipe with lines before it. Only a uv that is still there at the end and named nothing
# has not answered.
# Reads: SECONDS. Sets: python, no_interpreter, no_answer
ask_uv() {
    local uv_pid="" answered_at="" line before
    python="" no_interpreter="" no_answer=""
    trap '{ [ -n "$uv_pid" ] || read -r uv_pid <&3; kill "$uv_pid"; } 2>/dev/null; exit 143' TERM INT HUP
    exec 3< <(sh -c 'echo "$PPID"'; become_uv "$@")
    read -r uv_pid <&3
    while [ "$SECONDS" -lt "$ASK_SECONDS" ]; do
        before=$SECONDS
        if [ -z "$answered_at" ] && { [ -n "$python" ] || ! kill -0 "$uv_pid" 2>/dev/null; }; then
            answered_at=$before
        fi
        if read -r -t 1 line <&3; then
            case "$line" in
                python:/*) python=${line#python:} ;;
                *"No interpreter found"*) no_interpreter=1 ;;
            esac
            [ -z "$answered_at" ] || [ $((SECONDS - answered_at)) -lt 2 ] || break
        elif [ -n "$answered_at" ] || [ "$SECONDS" -eq "$before" ]; then
            answered_at=$SECONDS
            break
        fi
    done
    kill "$uv_pid" 2>/dev/null && [ -z "$python$answered_at" ] && no_answer=1
    trap - TERM INT HUP
    exec 3<&-
}

# Keep the Python that uv named, for a later start in a sandbox.
keep_last_python() {
    local asked="" last=""
    { read -r asked && read -r last; } 2>/dev/null <"$LAST_PYTHON_FILE"
    [ "$asked" != "$ASKED_FOR" ] || [ "$last" != "$python" ] || return 0
    {
        mkdir -p "${LAST_PYTHON_FILE%/*}" \
            && printf '%s\n%s\n' "$ASKED_FOR" "$python" >"$LAST_PYTHON_FILE.$$" \
            && mv -f "$LAST_PYTHON_FILE.$$" "$LAST_PYTHON_FILE" \
            || rm -f "$LAST_PYTHON_FILE.$$"
    } 2>/dev/null
}

# Say what is missing and which command puts it right. A Python that uv named and that
# is gone means a uv.toml with `no-cache = true`: a newer uv reads UV_NO_CACHE=false
# before that file, an older one such as 0.7.12 does not. That no Python is found is read
# in uv's own words, because uv exits the same way for an option it does not know or a
# setting it cannot read. For those causes the command is the question itself, which then
# shows uv's error. A uv that finds no Python is asked for one among its own, with the
# same question: another command of uv's reads other settings, such as a uv.toml of the
# user's project. uv looks for the Python before the packages, so it needs no network.
# Where it does find one, a setting told it to leave those alone. The variable of the
# command comes before a uv.toml, and `system` still takes the system's Python first. A uv
# that did not answer is not asked again: that could last until Claude Code ends the
# hook, with nobody told. uv stops when UV_NO_MANAGED_PYTHON or UV_MANAGED_PYTHON stands
# beside that variable, some versions even when the value is `false`.
# The next start in an open session asks uv again, so most causes are gone there with the
# command. A variable is not: the session keeps those of the shell that started it. The
# question itself repairs nothing, except for a uv that was only slow, so its text says no
# more than what it shows. In a session whose own start failed, the hooks of that start
# never ran. Nothing here records that, so the text for a prompt asks the user.
# Changes what uv is given, so the script asks for no Python after it.
# Sets: missing, remedy, at_start, open_session, where
at_start=""
open_session=""
where=""
explain_failure() {
    local ask_by_hand="uv tool run --isolated --python $PYTHON_VERSION --from '$YAML_PACKAGE' --with '$FLAKES_PACKAGE' python --version"
    local allow="${UV_NO_MANAGED_PYTHON:+unset UV_NO_MANAGED_PYTHON; }${UV_MANAGED_PYTHON:+unset UV_MANAGED_PYTHON; }export UV_PYTHON_PREFERENCE=system"
    local by_themselves="the hooks then start again by themselves. If this line comes back, or if the start of this session gave a line like this, start a new session"
    local then_anew="then start a new session"
    missing="uv could not make their environment"
    remedy=$ask_by_hand
    at_start="it only shows uv's error: start a new session when that is gone. If a variable of the shell is the cause, start the session from a shell without that variable"
    open_session="it shows uv's error, and the hooks start again when that is gone. If a variable of the shell is the cause, start a new session from a shell without it. If the start of this session gave a line like this, start a new session too"
    if ! command -v uv >/dev/null 2>&1; then
        missing="uv, which starts them, is not on the PATH"
        remedy="curl -LsSf https://astral.sh/uv/install.sh | sh"
        at_start=$then_anew
        open_session=$by_themselves
        return
    elif [ -n "$python" ]; then
        missing="uv.toml says no-cache, and this version of uv then deletes their environment at once: take that line out, or update uv"
        remedy="uv self update"
        at_start=$then_anew
        open_session=$by_themselves
        return
    elif [ -z "$no_interpreter" ]; then
        [ -n "$no_answer" ] || return
        missing="uv did not answer within $ASK_SECONDS seconds"
        at_start=$then_anew
        open_session=$by_themselves
        return
    fi
    SECONDS=0
    unset UV_NO_MANAGED_PYTHON UV_MANAGED_PYTHON
    export UV_PYTHON_PREFERENCE=only-managed
    ask_uv --offline
    if [ -n "$no_interpreter" ]; then
        missing="uv finds no Python $PYTHON_VERSION"
        remedy="uv python install $PYTHON_VERSION"
        at_start=$then_anew
        open_session=$by_themselves
    elif [ -z "$no_answer" ]; then
        missing="a setting says that uv may not use its own Python $PYTHON_VERSION, and it finds no other"
        remedy=$allow
        at_start="$then_anew from the same shell"
        open_session=$at_start
        where=" -- in the shell call that starts the program, or in the shell that starts the session"
    fi
}

python=""
if command -v uv >/dev/null 2>&1; then
    SECONDS=0
    ask_uv --offline
    [ -x "$python" ] || [ -n "$no_interpreter" ] || ask_uv
fi
if [ -x "$python" ]; then
    keep_last_python
    # Python exits 2 for a file that is not there and for an option it does not know.
    [ -z "$answers$is_hook" ] || [ -r "${1:-}" ] || exit 1
    exec "$python" "$@"
fi

if [ -n "$answers" ]; then
    explain_failure
    no_pass="no gate, no journal record and no check of the plugin works, so do not rely on one and do not read the silence of a hook as a pass"
    if [ "$answers" = SessionStart ]; then
        user="the plugin's hooks do not run: $missing. Run: $remedy -- $at_start."
        model="No hook of panther-ivy-plugin runs in this session: $missing. So $no_pass. Tell the user to run: $remedy -- $at_start."
    else
        user="the plugin's hooks could not start at this prompt: $missing. Run: $remedy -- $open_session."
        model="The hooks of panther-ivy-plugin could not start at this prompt: $missing. Until they start again, $no_pass. Tell the user to run: $remedy -- $open_session."
    fi
    printf '{"systemMessage": "%s", "hookSpecificOutput": {"hookEventName": "%s", "additionalContext": "%s"}}\n' \
        "[ivy-hook] ERROR start-python.sh: $user" "$answers" "$model"
    exit 0
fi
[ -z "$is_hook" ] || exit 1

asked="" last=""
{ read -r asked && read -r last; } 2>/dev/null <"$LAST_PYTHON_FILE"
if [ "$asked" = "$ASKED_FOR" ] && [ -x "$last" ]; then
    exec "$last" "$@"
fi
explain_failure
# In a subshell, because the bash of macOS keeps the bytes that a full disk refused and
# writes them to its own standard output later, where the program's answer is read.
(printf '%s\n' "start-python.sh: the plugin's Python programs do not run: $missing. Run: $remedy$where") >&2 2>/dev/null
exit 1
