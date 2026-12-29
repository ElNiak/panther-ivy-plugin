"""The statusline cache: what the plugin's hooks file for the status bar.

A hook builds a :class:`Statusline` from its payload's session id and the group the session has
selected, and names a section: ``write``, ``clear`` or ``read``. Where the section lives belongs
to its entry in the catalogue (``catalogue.py``). The three files behind it, with their paths,
are the package's own; the bash renderer (``scripts/statusline/``) reads them.

Beside the handle, the package gives what a hook needs to compose its line and to check it:

- :class:`WriteOutcome`, which every write and clear returns, and two of its reasons a hook acts
  on: ``UNCHANGED`` and ``NOTHING_TO_CLEAR``.
- ``PROVISIONAL``, the key that marks a value the final verdict replaces.
- :func:`workspace_root_for`, the one rule for whether a session has a file to write.
- The must-use check the emit layer runs: ``UNREAD_WRITE_MARK``, :class:`UnreadWrite`,
  :func:`take_unread_writes`, :func:`forget_write_results`.

The transforms of the ``specialist`` section are the submodule of that name.
"""

from lib.statusline_cache.handle import Statusline
from lib.statusline_cache.paths import workspace_root_for
from lib.statusline_cache.session import PROVISIONAL
from lib.statusline_cache.shared import (
    NOTHING_TO_CLEAR,
    UNCHANGED,
    UNREAD_WRITE_MARK,
    UnreadWrite,
    WriteOutcome,
    forget_write_results,
    take_unread_writes,
)

__all__ = [
    "Statusline",
    "WriteOutcome",
    "UNCHANGED",
    "NOTHING_TO_CLEAR",
    "PROVISIONAL",
    "workspace_root_for",
    "UNREAD_WRITE_MARK",
    "UnreadWrite",
    "take_unread_writes",
    "forget_write_results",
]
