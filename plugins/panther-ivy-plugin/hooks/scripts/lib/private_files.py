"""Folders and files that only their owner can read, and files in a folder all users write to.

A Session folder records what was asked and answered, so other users of the machine must not
read it: the folder has mode 0700 and each file a hook makes in it 0600. A folder or a file that
is open to others is closed when a hook next writes to it. The owner's own permissions never
change, and neither does the process's umask, which a subprocess would inherit.

A few files with fixed names stand in the runtime folder, ``/tmp`` by default, where any user can
put a file or a link under such a name first. :func:`read_own_text` reads one only when the user
owns it and it has no second name, and :func:`replace_file` writes one without following what stands there.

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


def no_link_opener(path: str, flags: int) -> int:
    """:func:`private_opener` for a name that others can foresee: a link there is not followed.

    Args:
        path: The file.
        flags: The flags ``open`` chose.

    Returns:
        The file's descriptor.

    Raises:
        OSError: The file cannot be opened, or a symbolic link stands in its place.
    """
    return private_opener(path, flags | os.O_NOFOLLOW)


def is_planted(path: Path) -> bool:
    """Whether what stands at ``path``, in a folder all users write to, may be another user's.

    Args:
        path: A name in such a folder.

    Returns:
        True for a link and for what another user owns. False for the user's own, for a name
        that is still free, and for one that cannot be looked at, where nothing can be
        written either.
    """
    try:
        found = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(found.st_mode) or found.st_uid != os.geteuid()


def read_own_text(path: Path) -> str:
    """Read a file of the user's own from a folder that all users write to.

    Args:
        path: The file.

    Returns:
        Its text; a byte that is not UTF-8 becomes the replacement character.

    Raises:
        OSError: The file is missing or unreadable, is a link or no regular file, belongs to
            another user, or has a second name: with one, another user can put an old file of
            this user back.
    """
    # Not blocking, because a pipe another user put there would wait for its writer.
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with open(descriptor, encoding="utf-8", errors="replace") as handle:
        found = os.fstat(handle.fileno())
        own = stat.S_ISREG(found.st_mode) and found.st_uid == os.geteuid()
        if not own or found.st_nlink > 1:
            raise PermissionError(f"{path} is not a file of this user alone")
        return handle.read()


def replace_file(path: Path, payload: str) -> None:
    """Write ``payload`` to ``path``, mode 0600, via a temp file in the same directory.

    A link at ``path`` is replaced and never followed.

    The cleanup catches ``BaseException``, not ``OSError``: a ``TypeError``, a
    ``KeyboardInterrupt`` or a caller's alarm after the temp file is made would
    each leave a ``.<name>.XXXX`` stray in the directory that nothing ever
    collects. The name is chosen before the file is made, and not by
    ``mkstemp``: an alarm that fires as that returns takes the name with it.

    Args:
        path: The file.
        payload: Its new text.

    Raises:
        OSError: The file cannot be written.
    """
    tmp = path.with_name(f".{path.name}.{os.urandom(8).hex()}")
    try:
        # As ``mkstemp`` does: a new file, which its owner alone may read.
        with open(tmp, "x", encoding="utf-8", opener=private_opener) as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def touch_private(path: Path) -> None:
    """Create ``path`` with mode 0600, or close it when it is there; its time becomes now.

    Args:
        path: The file, such as a flag.

    Raises:
        OSError: The file cannot be created.
    """
    path.touch(mode=0o600)
    close_to_owner(path)
