"""Folders and files that only their owner can read: Session folders and what is in them.

A Session folder records what was asked and answered, so other users of the machine must not
read it: the folder has mode 0700 and each file a hook makes in it 0600. A folder or a file that
is open to others is closed when a hook next writes to it. The owner's own permissions never
change, and neither does the process's umask, which a subprocess would inherit.

A file system or an owner that refuses a mode stops no write and is not reported here: a hook has
no log of its own, and the launcher of the servers says it once in theirs.

Standard library only, and no import of another module of ``lib``: every hook run loads it.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

#: What the group and all others may do; a private path has none of it.
_OTHERS = stat.S_IRWXG | stat.S_IRWXO


def close_to_owner(path: str | Path | int) -> None:
    """Take every permission on ``path`` away from all but its owner.

    Args:
        path: A folder or file, or the descriptor of an open one.

    Raises:
        OSError: ``path`` cannot be looked at. A refused change is not an error.
    """
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode & _OTHERS:
        try:
            os.chmod(path, mode & ~_OTHERS)
        except OSError:
            pass


def make_private_folder(folder: Path) -> None:
    """Create ``folder`` with mode 0700, or close it when it is there.

    Missing parents are created with the usual mode, and an existing parent is never changed:
    only ``folder`` is known to hold nothing but one session's files.

    Args:
        folder: A Session folder, or a folder in one.

    Raises:
        OSError: The folder cannot be created.
    """
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    close_to_owner(folder)


def private_opener(path: str, flags: int) -> int:
    """Open ``path`` for ``open(..., opener=private_opener)``.

    A new file gets mode 0600; one that is there is closed to other users.

    Args:
        path: The file.
        flags: The flags ``open`` chose.

    Returns:
        The file's descriptor.

    Raises:
        OSError: The file cannot be opened.
    """
    descriptor = os.open(path, flags, 0o600)
    try:
        close_to_owner(descriptor)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def touch_private(path: Path) -> None:
    """Create ``path`` with mode 0600, or close it when it is there; its time becomes now.

    Args:
        path: The file, such as a flag.

    Raises:
        OSError: The file cannot be created.
    """
    path.touch(mode=0o600)
    close_to_owner(path)
