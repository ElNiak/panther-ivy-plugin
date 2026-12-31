"""Whether a repository, by a symbolic link that it holds, leads a folder out of the workspace.

A folder of the workspace may be a link that the user made to a folder elsewhere, and it is
followed. One that the repository holds came with it: its author chose where it leads, on the
disk of whoever cloned it. So the plugin does not follow such a link out of the workspace.

The engine has the same rule in ``ivy_lsp/infra/utils/brought_links.py``, and the launchers and the
status line in ``scripts/statusline/session-folder.sh``; ``tests/test_log_dir_parity.py`` asks all of
them the cases in which they agree. They differ for a link that the repository holds and that leads
to nothing, or to a closed folder, inside the workspace: here its place is inside, and in the shell,
which cannot say where it ends, it leads out. No folder can be made through it, so no file is missed.

Standard library and :mod:`lib.git_env` only.
"""

from __future__ import annotations

import os
import subprocess

from lib.git_env import read_git

#: For each of two calls. A hook is ended after 5 seconds, and no answer refuses the link. The
#: launchers' call, whose answer holds for the server's whole life, sets the engine's 10 seconds.
GIT_TIMEOUT_S = 1.5

#: What a link is that git lists, as the engine calls it.
HELD_BY_THE_REPOSITORY = "a link that the repository holds"

#: What git said of a link, by the link's entry in the file system, so that it is asked once.
_known: dict[tuple[int, int, int], str | None] = {}


def brought_link_out(root: str, place: str) -> tuple[str, str] | None:
    """Find the link by which a repository leads a place out of a folder.

    Git is asked only when there is a link and it leads out.

    Args:
        root: The folder, such as the workspace root. It may be a link itself, as the user named it.
        place: The place, a path from ``root`` without ``..``. It need not exist.

    Returns:
        The link's path, and what it is, a noun phrase. None when the place stays below ``root``,
        and when each link that leads out is one that the user made. The repository in which such a
        link ends counts like ``root`` for the links after it.
    """
    homes = [os.path.realpath(root)]
    here = root
    for name in place.split(os.sep):
        here = os.path.join(here, name)
        if not os.path.islink(here):
            continue
        real = os.path.realpath(here)
        if any(real == home or real.startswith(os.path.join(home, "")) for home in homes):
            continue
        what = _whose(here)
        if what is not None:
            return here, what
        homes[1:] = filter(None, [_nearest_repository(real)])
    return None


def _whose(link: str) -> str | None:
    """What ``link`` is when it does not count as one that the user made, else None."""
    try:
        entry = os.lstat(link)
    except OSError as exc:
        return _no_answer(exc)
    key = (entry.st_dev, entry.st_ino, entry.st_ctime_ns)
    if key not in _known:
        _known[key] = _not_the_users(link, entry)
    return _known[key]


def _no_answer(exc: Exception) -> str:
    return f"a link, and git did not say whether the repository holds it ({exc})"


def _not_the_users(link: str, entry: os.stat_result) -> str | None:
    """That git lists ``link``, or cannot say; None when no repository holds it.

    The links are compared as entries of the file system: it can find one link under several
    names, by the case of a letter, and git holds one of them.
    """
    folder = os.path.realpath(os.path.dirname(os.path.abspath(link)))
    if _nearest_repository(folder) is None:
        return None
    try:
        top = _git(folder, "rev-parse", "--show-toplevel").removesuffix(b"\n")
        listed = _git(os.fsdecode(top), "ls-files", "--stage", "-z")
    except (OSError, subprocess.SubprocessError) as exc:
        return _no_answer(exc)
    for line in listed.split(b"\0"):
        about, _, name = line.partition(b"\t")
        if about.startswith(b"120000 "):
            try:
                if os.path.samestat(os.lstat(os.path.join(top, name)), entry):
                    return HELD_BY_THE_REPOSITORY
            except OSError:
                continue  # It is not in the working tree.
    return None


def _git(folder: str, *args: str) -> bytes:
    return read_git(folder, *args, timeout=GIT_TIMEOUT_S)


def _nearest_repository(folder: str) -> str | None:
    """The working tree that a real path lies in, as its ``.git`` shows it; None without one."""
    while not os.path.lexists(os.path.join(folder, ".git")):
        above = os.path.dirname(folder)
        if above == folder:
            return None
        folder = above
    return folder
