"""The reply header's writer and reader, pinned to each other on the plugin's side.

The vendored ``lib/outcome_contract.py`` holds both halves of the grammar, byte
for byte the engine's ``ivy_lsp/mcp/outcome.py`` (``tests/test_outcome_contract_parity.py``).
The engine pins the round trip in its own ``tests/test_reply_header.py``; this
module pins it again where the hooks read it, with the standard library alone,
as a hook runs: each repo reads the header with its own copy, so each pins the
round trip.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._reply import reply_text

HOOK_SCRIPTS = Path(__file__).resolve().parent.parent / "hooks" / "scripts"
if str(HOOK_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(HOOK_SCRIPTS))

import lib.outcome_contract as oc  # noqa: E402
from lib.hook_utils.rendered_result import parse_rendered_result  # noqa: E402

pytestmark = pytest.mark.unit

_BANNER = "> **Workspace**: bgp | **Files**: 3/40"
_POINTER = {
    "digest": "ab" * 32,
    "size": 7,
    "sub_kind": "tool_output",
    "protocol": "bgp",
}


def _every_value() -> dict:
    """A result carrying one of every kind of hook-read value."""
    return {
        "outcome": oc.make(
            "ivy_iut_test",
            oc.FAIL,
            reason="check_failed",
            detail="line one\nline two \\ end",
            evidence_=oc.evidence(
                "checks",
                evaluated=2,
                discharged=1,
                refuted=1,
                subjects=["t1", "t2"],
                unevaluated=["t3"],
                witness={oc.WITNESS_NO_OBLIGATIONS: ["t4"]},
            ),
            mode="fan_out",
            subject="t1",
            partial=True,
        ),
        "success": False,
        "duration_seconds": 1.5,
        "isolate": "iso",
        "target": "test",
        "file": "a.ivy",
        "protocol": "bgp",
        "test_name": "t1",
        "iut_name": "frr",
        "trusted": False,
        "axiom_count": 0,
        "verdict": "fail",
        "output_dir": "/runs/1",
        "experiment_summary": {"nested": True},
        "message": "first\nsecond",
        "check_results": {
            "failed": 1,
            "total": 2,
            "failed_checks": [{"isolate": "iso"}],
        },
        "act": "claim",
        "record_id": "t-0123456789ab",
        "at": "2026-10-29T08:00:00+00:00",
        "protocol_dir": "/p/bgp",
        "journal_protocol_dir": "/p/bgp",
        "ticket_id": "t-0123456789ab",
        "event_id": "ev0",
        "question_ticket_id": "t-ba9876543210",
        "journal_event_ids": ["ev1", "ev2"],
        "superseded_ids": ["d-0123456789ab"],
        "recovered_from": "c-0123456789ab",
        "completed_at": "2026-11-09T12:00:00+00:00",
        "recoverable": True,
        "preserved_output": dict(_POINTER),
    }


def test_every_hook_read_value_round_trips():
    """Every value a hook reads comes back as the writer was handed it."""
    header = oc.format_reply_header(
        _every_value(), banner=_BANNER, preserved_path="/s/preserved/tool_output/x"
    )

    parsed = oc.parse_reply_header(header)

    assert parsed is not None
    outcome = parsed["outcome"]
    assert (outcome["status"], outcome["reason"]) == ("FAIL", "check_failed")
    assert outcome["detail"] == "line one\nline two \\ end"
    assert outcome["evidence"]["subjects"] == ["t1", "t2"]
    assert outcome["evidence"]["unevaluated"] == ["t3"]
    assert outcome["evidence"]["witness"] == {oc.WITNESS_NO_OBLIGATIONS: ["t4"]}
    assert (outcome["mode"], outcome["subject"], outcome["partial"]) == (
        "fan_out",
        "t1",
        True,
    )
    assert parsed["banner"] == {"Workspace": "bgp", "Files": "3/40"}
    assert parsed["preserved_output"] == {
        **_POINTER,
        "path": "/s/preserved/tool_output/x",
    }
    expected = {
        key: value
        for key, value in _every_value().items()
        if key
        not in ("outcome", "preserved_output", "experiment_summary", "check_results")
    }
    for key, value in expected.items():
        assert parsed[key] == value, key
    assert parsed["experiment_summary"] == "/runs/1/experiment_summary.json"
    assert parsed["check_results"] == {
        "failed": 1,
        "total": 2,
        "failed_checks": [{"isolate": "iso"}],
    }


def test_the_reader_reads_the_leading_block_only():
    """A body line shaped like a header line never stands in for one."""
    text = reply_text(
        {"success": True}, "## Body\n**Outcome**: FAIL\n**Record id**: x\n"
    )

    parsed = oc.parse_reply_header(text)

    assert parsed is not None
    assert parsed["outcome"]["status"] == "PASS"
    assert "record_id" not in parsed


@pytest.mark.parametrize(
    "text",
    [
        "",
        "## Verification: PASS\n**Duration**: 0.38s\n",
        '{"success": true, "outcome": {"status": "PASS"}}',
        "**Error** -- Unknown error",
    ],
    ids=["empty", "markdown-without-header", "json-text", "error-line"],
)
def test_a_reply_with_no_header_reads_unknown(text):
    """A reply the hooks cannot read is no verdict: never PASS, never a failure."""
    assert oc.parse_reply_header(text) is None
    result = parse_rendered_result(text, tool="ivy_verify")
    assert result.status is None
    assert result.header is None
    assert result.outcome() == "unknown"


def test_a_recovered_reply_reads_as_the_runs_verdict_with_its_run_named():
    """A recovered answer reads as the earlier run's verdict, with its run named.

    Its verdict is read as any other reply's, and the two rows naming the run
    stay in the header, outside the verdict line's key/value digest.
    """
    text = reply_text(
        {
            "outcome": oc.make(
                "ivy_verify",
                oc.PASS,
                evidence_=oc.evidence(
                    "checks", evaluated=1, discharged=1, subjects=["iso"]
                ),
            ),
            "success": True,
            "recovered_from": "c-0123456789ab",
            "completed_at": "2026-11-09T12:00:00+00:00",
        },
        "## Verification: PASS\n",
    )

    result = parse_rendered_result(text, tool="ivy_verify")

    assert result.status == "PASS"
    assert result.header["recovered_from"] == "c-0123456789ab"
    assert result.header["completed_at"] == "2026-11-09T12:00:00+00:00"
    assert result.kv == {"Isolate": "iso"}


@pytest.mark.parametrize("recoverable", [True, False])
def test_a_lost_reply_reads_incomplete_and_keeps_whether_a_retry_recovers(
    recoverable,
):
    text = reply_text(
        {
            "outcome": oc.make(
                "ivy_coverage", oc.INCOMPLETE, reason="still_computing"
            ),
            "success": False,
            "message": "Connection to the Ivy engine was lost 30 s into ivy_coverage",
            "recoverable": recoverable,
        },
        tool="ivy_coverage",
    )

    result = parse_rendered_result(text, tool="ivy_coverage")

    assert (result.status, result.reason) == ("INCOMPLETE", "still_computing")
    assert result.header["recoverable"] is recoverable
    assert result.kv == {}
