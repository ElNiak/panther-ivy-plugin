#!/usr/bin/env python3
"""SessionEnd hook: write this session's summary a last time and say where.

``record/turn-end.py`` keeps the same file current at each turn end, because
every SessionEnd hook shares one short budget and a cancelled exit cuts this
one mid-run. This run adds only a turn that never reached its end, such as an
interrupt followed by an exit. Both hooks build and write through
``render/summary/build.py``, which makes:

* one section per workflow the session ran, found from this session's own
  journal rows in every home (the flag says only that the session touched
  Ivy, so it cannot be the key), rendered from ``styles/summaries/<workflow>.md``;
* a session-wide section from ``styles/summaries/none.md`` (the ``.ivy`` files
  modified, lint, claim markers, the agents dispatched, tool metrics), always last;
* written to ``session-summary.md`` in the session's observability directory,
  with a T1 line naming it. Whether a SessionEnd line is displayed at all is
  unmeasured, so the file is the delivery; the model never sees it.

Activity is decided without trusting the session-activity flag alone. A
session counts as active when the flag is there, or it wrote journal rows, or
its hook-events record shows an ivy-tools call. Nothing removes the flag at
this event; the other two signs cover a session whose flag is not where this
run looks, or was never written.

Non-blocking -- always exits 0.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib.hook_utils import (
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id
from render.summary.build import record_summary, session_is_active


def main():
    data = read_stdin()
    # The payload's session, never the ambient chain (hook-review ticket 47):
    # `resolve_session_id` fell through a sessionless payload to a PEER's id,
    # read the peer's journal rows as activity and wrote the summary into the
    # peer's record slot. This guard also covers the three
    # `side_state(hook_input)` reads in `helpers.py`.
    session_id = payload_session_id(data)
    if session_id is None:
        emit_noop("SessionEnd", "the hook input names no session — no summary written")
        return

    if not session_is_active(session_id, data):
        emit_noop("SessionEnd", "no ivy activity this session")
        return

    write = record_summary(data, session_id)
    if write.outcome == "nothing":
        emit_noop("SessionEnd", "no workflow ran and no .ivy files or tool calls to report")
        return
    emit_hook_output("SessionEnd", system_message=f"[ivy-summary] {write.clause}")


if __name__ == "__main__":
    run_hook_main("SessionEnd", main)
