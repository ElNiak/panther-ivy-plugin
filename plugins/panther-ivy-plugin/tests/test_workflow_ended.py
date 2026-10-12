"""The journal's terminal event is written by the clear itself.

Journal map ticket 01 (2026-09-18): ``workflow_ended`` is written INSIDE
``clear_active_workflow`` -- the one function every terminal act passes
through -- so no caller can end a workflow without recording why. Before it
existed the only recorded end of any workflow was the stale-clear, and that
was written as ``session_start {resumed_from, stale_cleared: true}``: a start
event carrying an end, which is how ``bgp`` sat wedged for four days with
nothing able to say it was over.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils.io import drain_warnings  # noqa: E402
from lib.workflow_state.active import (  # noqa: E402
    WORKFLOW_OUTCOMES,
    clear_active_workflow,
    get_active_workflow,
    set_active_workflow,
)
from lib.workflow_state.journal import get_journal_entries  # noqa: E402


@pytest.fixture
def proto(tmp_path) -> str:
    p = tmp_path / "protocol-testing" / "bgp"
    (p / ".panther-ivy").mkdir(parents=True)
    return str(p)


@pytest.fixture(autouse=True)
def _clear_warnings():
    drain_warnings()
    yield
    drain_warnings()


def _ended(proto: str) -> list[dict]:
    return [e for e in get_journal_entries(proto) if e.get("type") == "workflow_ended"]


def _flag(proto: str) -> Path:
    return Path(proto) / ".panther-ivy" / "active-workflow"


class TestClearRecordsTheEnd:
    def test_clear_with_an_outcome_records_then_unlinks(self, proto):
        set_active_workflow(proto, "refine", "compile")
        assert clear_active_workflow(proto, outcome="completed") is True
        assert not _flag(proto).exists()
        (event,) = _ended(proto)
        assert event["payload"] == {
            "outcome": "completed", "workflow": "refine", "last_phase": "compile",
        }
        assert event["workflow"] == "refine" and event["phase"] == "compile"
        assert drain_warnings() == []

    def test_clear_without_an_outcome_records_unspecified_and_warns(self, proto):
        """Ticket 01 ruling 4: warn-and-write, never refuse -- a refused clear
        would leave the zombie flag the event exists to end.
        """
        set_active_workflow(proto, "refine", "compile")
        assert clear_active_workflow(proto) is True
        assert not _flag(proto).exists()
        assert _ended(proto)[0]["payload"]["outcome"] == "unspecified"
        assert any("unspecified" in w for w in drain_warnings())

    def test_an_unknown_outcome_is_recorded_as_unspecified(self, proto):
        set_active_workflow(proto, "refine", "compile")
        clear_active_workflow(proto, outcome="wedged")
        assert _ended(proto)[0]["payload"]["outcome"] == "unspecified"
        assert any("unknown workflow outcome 'wedged'" in w for w in drain_warnings())

    def test_clear_with_no_active_workflow_records_nothing(self, proto):
        assert clear_active_workflow(proto, outcome="completed") is False
        assert _ended(proto) == []
        assert drain_warnings() == []

    def test_detail_rides_beside_the_outcome(self, proto):
        set_active_workflow(proto, "refine", "compile")
        clear_active_workflow(proto, outcome="abandoned", detail="user picked Abandon")
        assert _ended(proto)[0]["payload"]["detail"] == "user picked Abandon"

    def test_expired_carries_the_idle_time(self, proto):
        set_active_workflow(proto, "refine", "compile")
        flag = _flag(proto)
        data = yaml.safe_load(flag.read_text())
        data["last_activity"] = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
        flag.write_text(yaml.safe_dump(data))
        clear_active_workflow(proto, outcome="expired")
        idle = _ended(proto)[0]["payload"]["idle_for_s"]
        assert 5 * 3600 - 60 <= idle <= 5 * 3600 + 60

    def test_the_outcome_vocabulary_is_the_registered_one(self):
        assert WORKFLOW_OUTCOMES == {
            "completed", "abandoned", "expired", "superseded", "unspecified",
        }


class TestSetSupersedes:
    def test_set_of_a_different_workflow_ends_the_old_one_first(self, proto):
        set_active_workflow(proto, "refine", "compile")
        set_active_workflow(proto, "review", "coverage")
        (event,) = _ended(proto)
        assert event["payload"]["outcome"] == "superseded"
        assert event["payload"]["workflow"] == "refine"
        assert event["payload"]["last_phase"] == "compile"
        assert "review" in event["payload"]["detail"]
        assert get_active_workflow(proto)["workflow"] == "review"
        assert drain_warnings() == []

    def test_set_of_the_same_workflow_is_an_update_not_an_end(self, proto):
        set_active_workflow(proto, "refine", "compile")
        set_active_workflow(proto, "refine", "diagnose")
        assert _ended(proto) == []
        assert get_active_workflow(proto)["phase"] == "diagnose"

    def test_set_with_no_prior_flag_ends_nothing(self, proto):
        set_active_workflow(proto, "refine", "compile")
        assert _ended(proto) == []
