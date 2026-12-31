"""The home of ``test_file``: this session's **Current test file**, for each group.

``statusline-current-test.json`` in the session's Session folder, with one entry per group the
session has worked in:

    {"version": 1, "groups": {"bgp": {"test_file": {...}}, "quic": {...}}}

The groups sit under one ``groups`` key so that no group name can meet a top-level key. The
renderer reads the entry of the session's group, and shows no test file when it finds none. Two
Claude Code windows in the same workspace and group thus see the same ``workflow`` but each its
own test file.

The file has its own sibling ``statusline-current-test.json.lock``, so a write here never waits on
the session file's writers. It carries ``version`` and nothing else beside ``groups``: its folder
already lies under one root, so it keeps no root stamp. It lasts as long as the session's Session
folder; no hook removes it at the session's end.
"""

# pyright: reportMissingTypeArgument=false
from __future__ import annotations

import json
from pathlib import Path

from lib.statusline_cache.paths import _current_test_path_for
from lib.statusline_cache.shared import _CacheRead, _with_session_file_lock

# The file's own schema version, checked by every reader, the bash renderer's
# included. It is not the shared cache's ``CACHE_VERSION``: the two shapes
# differ and change apart.
CURRENT_TEST_VERSION = 1

_GROUPS = "groups"


def _skeleton() -> dict:
    return {"version": CURRENT_TEST_VERSION, _GROUPS: {}}


def _read_file(path: Path) -> _CacheRead:
    """Read the file, or a fresh skeleton if missing or unreadable as one.

    A file that exists but is unparseable, not a JSON object, of another
    ``version`` (absent included), or whose ``groups`` is not an object comes
    back ``rebuilt``, with the count of the groups it held (``None`` when they
    cannot be counted). Any other ``OSError`` on an existing file is raised,
    not rebuilt over.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return _CacheRead(_skeleton())
    except ValueError:
        return _CacheRead(_skeleton(), rebuilt=True, sections_lost=None)
    if not isinstance(data, dict):
        return _CacheRead(_skeleton(), rebuilt=True)
    groups = data.get(_GROUPS)
    if data.get("version") != CURRENT_TEST_VERSION or not isinstance(groups, dict):
        lost = len(groups) if isinstance(groups, dict) else None
        return _CacheRead(_skeleton(), rebuilt=True, sections_lost=lost)
    return _CacheRead(data)


class CurrentTestFile:
    """The session's current-test file, one entry per group."""

    per_session = True
    reads_other_versions = False
    locked = staticmethod(_with_session_file_lock)
    load = staticmethod(_read_file)

    @staticmethod
    def path(root: str, session_id: str, group: str) -> Path:
        """The session's file in the Session folder under the launcher's root ``root``."""
        return _current_test_path_for(root, session_id)

    @staticmethod
    def sections(body: dict, group: str) -> dict:
        """The entry of ``group``, which a write fills; a damaged entry reads as an empty one."""
        entry = body[_GROUPS].get(group)
        if not isinstance(entry, dict):
            entry = body[_GROUPS][group] = {}
        return entry

    @staticmethod
    def stamp(body: dict, key: str) -> None:
        """Mark ``body`` with its version."""
        body["version"] = CURRENT_TEST_VERSION
