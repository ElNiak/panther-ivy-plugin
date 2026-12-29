"""The catalogue of statusline sections: where each one is filed, and how it lives.

This is the only file that declares a :class:`Section`. A hook names a section and the
handle (``handle.py``) files it by its entry here, so a hook never picks a file. Two shell
functions read the same files and keep their own copy of the filing:
``scripts/statusline/cache.sh::statusline_cache_load`` (with
``statusline_current_test_load``) and ``scripts/statusline/workspace.sh::resolve_active_group``.
``tests/test_statusline_session_folder_parity.py`` holds the two sides to one another.
"""

# pyright: reportMissingTypeArgument=false
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import NamedTuple

from lib.statusline_cache import specialist


class Home(Enum):
    """The file a section is filed in.

    ``PARTITION`` is the workspace's cache file for the session's selected group, shared
    by every session that selected it. ``SESSION_FILE`` is the session's own file.
    ``CURRENT_TEST_FILE`` is the session's own file with one entry per group.
    """

    PARTITION = "partition"
    SESSION_FILE = "session file"
    CURRENT_TEST_FILE = "current-test file"


class Launch(Enum):
    """What a new launch of the session does to a section it finds.

    ``REMOVE`` is for a reading of the servers of a launch: they died with it. A value
    marked provisional stays, because only the launch that has begun writes one.
    """

    KEEP = "keep"
    REMOVE = "remove"


class Trim(NamedTuple):
    """A launch rule that keeps a section without the part that ended with its launch.

    Attributes:
        label: What the outcome calls the part that went.
        trim: Handed the section's value, of whatever shape the file held; returns the
            value to keep, or the same value when nothing goes.
    """

    label: str
    trim: Callable[[object], object]


@dataclass(frozen=True)
class Section:
    """How one statusline section is filed and how long it lives.

    Attributes:
        home: The file it is filed in.
        stamped: Whether a write that names no ``last_checked_at`` gets one, the time a
            hook last checked.
        provisional: Whether a value may carry the provisional marker, which a final value
            is never replaced by. A marked value of any other section is refused.
        launch: What a new launch does to it. Only a section of the session file has a rule
            other than ``KEEP``.
    """

    home: Home
    stamped: bool = False
    provisional: bool = False
    launch: Launch | Trim = Launch.KEEP


#: Every statusline section, by its name.
SECTIONS: dict[str, Section] = {
    # The active workflow and its phase: every session that selected the group shows it.
    "workflow": Section(Home.PARTITION),
    # The Current test file: this session's own, for each group it has worked in.
    "test_file": Section(Home.CURRENT_TEST_FILE),
    # Three readings of this session's own servers. SessionStart writes ``mcp`` twice, from
    # two hooks that run in parallel: a provisional value, then the final verdict.
    "mcp": Section(
        Home.SESSION_FILE, stamped=True, provisional=True, launch=Launch.REMOVE
    ),
    "lsp": Section(Home.SESSION_FILE, stamped=True, launch=Launch.REMOVE),
    "model": Section(Home.SESSION_FILE, stamped=True, launch=Launch.REMOVE),
    # The tickets the session holds, and the workspace it has selected: a new launch of the
    # same session still holds the tickets and keeps the selection.
    "claim": Section(Home.SESSION_FILE),
    "selection": Section(Home.SESSION_FILE),
    # The specialist dispatched last keeps its name; no agent of a launch that ended runs.
    specialist.SECTION: Section(
        Home.SESSION_FILE,
        launch=Trim("running specialists", specialist.without_running),
    ),
}
