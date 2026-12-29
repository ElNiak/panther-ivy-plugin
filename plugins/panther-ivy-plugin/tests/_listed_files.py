"""The harness files a whole-tree test reads.

In a checkout git lists them: the files it tracks, plus the untracked ones that
the repository's own ignore files do not cover. A script saved beside run
outputs is therefore not read, while a new module that is not staged yet is.
Where there is no checkout (an export, a copy) every file is read, those in
hidden folders left out. An export inside a folder another repository ignores is
read so too: git answers there, but lists nothing. :func:`python_files` leaves
hidden folders out of git's list too; :func:`listed_by_git` alone does not.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

# A spawn gets no GIT_* variable: one inherited from a git hook would point git
# at another repository, and the listing must be of the tree this file is in.
GIT_ENV = {
    key: value for key, value in os.environ.items() if not key.startswith("GIT_")
}
GIT_TIMEOUT_S = 60


def listed_by_git(root: Path, folders: tuple[str, ...]) -> list[Path] | None:
    """Return the paths git tracks or would track under the given folders.

    Only the ignore files inside the repository are read. The user's global
    ignore file and the clone's private one are not the repository's, and
    reading them would make the listing differ from one machine to the next.

    Args:
        root: The plugin root, which holds the folders.
        folders: The folders to list, relative to ``root``.

    Returns:
        The paths relative to ``root``, or ``None`` when git lists none: it is
        not installed, ``root`` is not inside a work tree, or the work tree's
        repository ignores the folders. An empty list would let a test that
        looks for something wrong in each file pass without reading any.
    """
    command = ["git", "ls-files", "-z", "--cached", "--others"]
    command += ["--exclude-per-directory=.gitignore", "--", *folders]
    try:
        done = subprocess.run(
            command, cwd=root, env=GIT_ENV, capture_output=True, timeout=GIT_TIMEOUT_S
        )
    except OSError:
        return None
    if done.returncode != 0:
        return None
    listed = [Path(os.fsdecode(name)) for name in done.stdout.split(b"\0") if name]
    return listed or None


def walked(root: Path, folders: tuple[str, ...]) -> list[Path]:
    """List every file under the given folders, leaving hidden folders unvisited."""
    found: list[Path] = []
    for folder in folders:
        for directory, subfolders, names in os.walk(root / folder):
            subfolders[:] = [name for name in subfolders if not name.startswith(".")]
            found += [Path(directory, name).relative_to(root) for name in names]
    return found


def python_files(root: Path, folders: tuple[str, ...]) -> list[Path]:
    """List the Python files to read under the given folders, relative to ``root``.

    Args:
        root: The plugin root, which holds the folders.
        folders: The folders to read, relative to ``root``.

    Returns:
        The sorted paths, relative to ``root``, of every ``.py`` file the
        listing names that exists and has no hidden part.

    Raises:
        AssertionError: There is none, so the caller would check nothing.
    """
    listed = listed_by_git(root, folders)
    if listed is None:
        listed = walked(root, folders)
    found = sorted(
        path
        for path in listed
        if path.suffix == ".py"
        and not any(part.startswith(".") for part in path.parts)
        and (root / path).is_file()
    )
    assert found, f"no Python file to read under {', '.join(folders)} of {root}"
    return found
