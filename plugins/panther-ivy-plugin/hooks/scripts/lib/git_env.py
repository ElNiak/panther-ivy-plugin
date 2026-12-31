"""The ``git`` that a hook runs to read a repository, which may have come from someone else.

Every ``git`` of a hook is started here (``tests/test_git_reads_take_no_lock.py`` reads the hooks
for another one). :func:`run_git` gives git's answer as it is. :func:`read_git` gives its output, or
says in the engine's words why git did not answer (``ivy_lsp/infra/utils/git_reads.py``;
``tests/test_pointer_resolver_parity.py`` compares the texts). The shell's form is ``_reading_git``
in ``scripts/statusline/session-folder.sh``.

Standard library only, and no import of another module of ``lib``.
"""

from __future__ import annotations

import os
import re
import subprocess

#: The ``GIT_*`` variables that name no repository, index or work tree.
_KEPT = re.compile(
    r"GIT_CEILING_DIRECTORIES|GIT_DISCOVERY_ACROSS_FILESYSTEM"
    r"|GIT_CONFIG_(GLOBAL|SYSTEM|NOSYSTEM|PARAMETERS|COUNT|KEY_\d+|VALUE_\d+)"
)

#: Behind the word ``git`` of every such call. The repository's own configuration can name a file
#: system monitor, a command that ``git status`` starts. And a folder of the working tree can be a
#: bare repository that came along with a clone: its configuration can name any command. Git knows
#: the second option since version 2.38, so :func:`run_git` looks for such a folder as well.
NO_COMMANDS = ("-c", "safe.bareRepository=explicit", "-c", "core.fsmonitor=false")


def reading_git_env() -> dict[str, str]:
    """This process's environment, for a ``git`` that only reads.

    ``git status`` also writes what it learned about unchanged files into the index, and takes
    ``.git/index.lock`` for it. A user's ``git add`` at that moment is refused, and a hook's time
    limit that ends the reader then leaves the lock behind. With ``GIT_OPTIONAL_LOCKS=0`` it
    takes none. ``git diff`` does the same and does not read that variable, so a hook asks
    ``git status`` instead.

    A ``GIT_*`` variable that a calling git process set can name another repository, index or work
    tree, so none is handed on but those of :data:`_KEPT`: the ones with which a user names their
    configuration, such as ``safe.directory`` in a container or a setting of ``git -c``, and the
    two that say how far up git searches.

    Returns:
        A new mapping, for ``subprocess.run(["git", *NO_COMMANDS, ...], env=...)``.
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_") or _KEPT.fullmatch(key)
    }
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


class GitFailed(subprocess.SubprocessError):
    """Git gave no answer, or was not asked; the text is its own first line, or says why."""


def run_git(cwd: str, *args: str, timeout: float) -> subprocess.CompletedProcess[bytes]:
    """Run a ``git`` that only reads, in a folder that may have come from someone else.

    Args:
        cwd: The folder to run it in.
        *args: The command and its arguments.
        timeout: Seconds after which git is ended.

    Returns:
        The process as it ended, with whatever exit code.

    Raises:
        GitFailed: Git would use a bare repository, so it was not started.
        subprocess.TimeoutExpired: Git took too long.
        OSError: Git could not be started.
    """
    bare = _bare_repository_around(cwd)
    if bare is not None:
        raise GitFailed(f"git {args[0]}: {bare} is a bare repository, which is not used")
    return subprocess.run(
        ["git", *NO_COMMANDS, *args],
        cwd=cwd,
        capture_output=True,
        timeout=timeout,
        env=reading_git_env(),
    )


def read_git(cwd: str, *args: str, timeout: float) -> bytes:
    """What a ``git`` that only reads writes to its output, run as :func:`run_git` does.

    Args:
        cwd: The folder to run it in.
        *args: The command and its arguments. A value that a record holds goes behind
            ``--end-of-options`` or ``--``.
        timeout: Seconds after which git is ended.

    Returns:
        What git wrote to its output.

    Raises:
        GitFailed: Git gave an error or took too long, or it would use a bare repository.
        OSError: Git could not be started.
    """
    try:
        done = run_git(cwd, *args, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise GitFailed(f"git {args[0]}: no answer in {timeout:g} seconds") from None
    if done.returncode:
        said = done.stderr.decode("utf-8", "replace").strip()
        first = said.splitlines()[0] if said else f"exit code {done.returncode}"
        raise GitFailed(f"git {args[0]}: {first}")
    return done.stdout


def _bare_repository_around(folder: str) -> str | None:
    """The bare repository that git would find from ``folder``, as it goes up."""
    folder = os.path.realpath(folder)
    while not os.path.lexists(os.path.join(folder, ".git")):
        held = {
            name
            for name in ("HEAD", "objects", "refs", "commondir")
            if os.path.lexists(os.path.join(folder, name))
        }
        if held >= {"HEAD", "objects", "refs"} or held >= {"HEAD", "commondir"}:
            return folder
        above = os.path.dirname(folder)
        if above == folder:
            return None
        folder = above
    return None
