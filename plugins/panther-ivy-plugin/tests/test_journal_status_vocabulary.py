"""The `verify_result` status vocabulary, and what `NOT_RUN` still means.

Per spec open decision 1, historical `NOT_RUN` entries are NOT migrated. The
measured reason: across every live journal and every rotated archive under
`protocol-testing/`, there are zero `verify_result` events at all carrying
`NOT_RUN` -- so a migration would rewrite an append-only journal to fix
nothing. The word stays valid for a second, still-current role: it is the
PROJECT.md `last_verify` sentinel for "no verification is recorded", written
by `render-project-md.py` and present in five PROJECT.md files on disk today.
"""

from __future__ import annotations

import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts" / "lib"))

from lib.project_md_state import VALID_VERIFY_STATUS  # noqa: E402
from lib.workflow_state.context import _EVENT_PAYLOAD_SCHEMA  # noqa: E402


def test_contract_statuses_are_accepted() -> None:
    """ivy-lsp emits these four since the outcome contract landed.

    Without them `render-project-md.py` clamps the event to `NOT_RUN` and
    drops its timestamp and isolate, so PROJECT.md would assert "no verify
    ran" while a real one had.
    """
    assert {"PASS", "FAIL", "VACUOUS", "INCOMPLETE"} <= VALID_VERIFY_STATUS


def test_legacy_not_run_is_still_readable() -> None:
    """Regression pin, green before the change and required to stay green.

    Dropping `NOT_RUN` would make `load_project_md` raise on the five
    PROJECT.md files that carry it as the idle sentinel today.
    """
    assert "NOT_RUN" in VALID_VERIFY_STATUS


def test_verify_result_payload_documents_reason() -> None:
    """`reason` distinguishes a FAIL that refuted a check from one that did not.

    `render-project-md.py::_collect_open_counterexamples` opens a tracked
    counterexample for every FAIL. A model that failed to load is a FAIL with
    no counterexample anywhere, so the reader needs the contract's word for
    why, and the closed payload has to document the key or every event
    carrying it is flagged undocumented on both write paths.
    """
    optional = _EVENT_PAYLOAD_SCHEMA["verify_result"]["optional"]
    assert "reason" in optional, optional
