"""The home of the **Session sections**: this session's own file.

``statusline-session.json`` at the top level of the session's Session folder, one JSON object
with each section under its name beside ``version``. It is under no group partition, so a group
switch does not move it, and it lasts as long as the folder: no hook removes it at the session's
end. No root is stamped, because the Session folder already lies under one. Which sections are
filed here, and which of them describe the session's servers, is the catalogue's to say.

**Provisional, then final.** SessionStart writes ``mcp`` twice: ``workspace/detect.py`` writes a
value marked ``provisional`` from the evidence it can see without ``ps``, and
``mcp/indexing-wait.py`` writes the verdict. The two hooks run in parallel, so their order is not
fixed; the handle's locked write therefore never lets a provisional value replace one without the
marker. The marker is on the provisional write, not on the final: a write replaces the whole
section, so every later writer drops the marker without carrying anything, and a SessionStart
that re-fires on ``compact`` (where the startup wait does not run) cannot put ``starting`` back
over a live server's ``up``.
"""

# pyright: reportMissingTypeArgument=false
from __future__ import annotations

from pathlib import Path

from lib.statusline_cache.paths import CACHE_VERSION, _session_path_for
from lib.statusline_cache.shared import _read_cache, _with_session_file_lock

#: The key that marks a provisional value.
PROVISIONAL = "provisional"


class SessionFile:
    """The session's own file, whatever group it has selected."""

    per_session = True
    reads_other_versions = False
    locked = staticmethod(_with_session_file_lock)
    load = staticmethod(_read_cache)

    @staticmethod
    def path(root: str, session_id: str, group: str) -> Path:
        """The session's file in the Session folder under the launcher's root ``root``."""
        return _session_path_for(root, session_id)

    @staticmethod
    def sections(body: dict, group: str) -> dict:
        """The part of ``body`` that maps section names to values: all of it."""
        return body

    @staticmethod
    def stamp(body: dict, key: str) -> None:
        """Mark ``body`` with its version."""
        body["version"] = CACHE_VERSION
