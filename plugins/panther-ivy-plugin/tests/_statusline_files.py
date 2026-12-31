"""A statusline handle on a given workspace, and where the files behind it are.

The paths are written out here from the layout the bash renderer reads, not asked of the
library: the library gives a hook no path but the one in a write's outcome, and a test that
seeds or reads a file must not find it by the code under test.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from unittest import mock

from tests._selection import selection_path


def door(root: str | Path, session_id: str = "", group: str | None = None):
    """The handle a hook of a session started in ``root`` builds.

    Args:
        root: The launcher's root, which the handle finds through ``IVY_WORKSPACE_ROOT``.
        session_id: The payload's session id; none for a section that needs no session.
        group: The group the session has selected.

    Returns:
        The library's ``Statusline``.
    """
    # Imported here: a test module puts ``hooks/scripts`` on the path before its first use.
    from lib.statusline_cache import Statusline

    with mock.patch.dict(os.environ, {"IVY_WORKSPACE_ROOT": str(root)}):
        return Statusline(session_id, group)


def session_file(root: str | Path, session_id: str) -> Path:
    """The file of a session's Session sections, in its Session folder."""
    return selection_path(Path(root), session_id).with_name("statusline-session.json")


def current_test_file(root: str | Path, session_id: str) -> Path:
    """The file of a session's Current test file per group, in its Session folder."""
    return selection_path(Path(root), session_id).with_name(
        "statusline-current-test.json"
    )


def workspace_digest(root: str | Path) -> str:
    """The name of a Workspace root's directory in the cache, a hash of its real path."""
    return hashlib.sha1(str(Path(root).resolve()).encode()).hexdigest()[:12]


def group_file(root: str | Path, group: str = "default") -> Path:
    """A group's cache file under ``PANTHER_IVY_STATUSLINE_CACHE_ROOT``.

    Args:
        root: The Workspace root: the directory that holds ``protocol-testing/``.
        group: The group's directory name.
    """
    base = Path(os.environ["PANTHER_IVY_STATUSLINE_CACHE_ROOT"])
    return base / workspace_digest(root) / group / "statusline.json"
