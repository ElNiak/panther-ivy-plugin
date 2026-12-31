"""The tool catalog describes the progress poll and a recovered answer as the engine has them.

``ivy_status(mode="progress")`` lists the calls and jobs the engine runs, and a
repeat call of a covered tool may be answered from an earlier or concurrent run
of the same call. The catalog is what the model reads before it polls or retries,
so its ``ivy_status`` entry names the mode, ``call_id``, each record's fields and
the closed phase set, and its reply-header and lost-in-flight text name the rows
a recovered or lost answer carries. The phase set and the covered tools are read
from the engine's source as data, and the lost-in-flight message is composed by
the engine's own ``lost_message`` with the retention its config module defaults
to, so the catalog cannot drift from them unseen. The line a reply prints when the
deep index ended early is composed by the engine too.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from tests import _parity
from tests._reply import engine_retention_default, lost_message

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
CATALOG = PLUGIN_ROOT / "skills" / "ivy-toolkit" / "references" / "tool-catalog.md"
ERROR_REFERENCE = PLUGIN_ROOT / "skills" / "ivy-toolkit" / "references" / "error-reference.md"
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"


def _catalog() -> str:
    return CATALOG.read_text(encoding="utf-8")


def _flat(text: str) -> str:
    """The text with every run of whitespace read as one space."""
    return " ".join(text.split())


def _status_section() -> str:
    text = _catalog()
    start = text.index("### ivy_status\n")
    return text[start : text.index("\n---\n", start)]


def _row(section: str, label: str) -> str:
    rows = [line for line in section.splitlines() if line.startswith(f"| {label} |")]
    assert len(rows) == 1, f"expected one {label!r} row, found {len(rows)}"
    return rows[0]


def _paragraph(opening: str) -> str:
    """The intro paragraph that opens with ``opening``."""
    text = _catalog()
    start = text.index(opening)
    return text[start : text.index("\n\n", start)]


def _engine_value(relative: str, name: str) -> object:
    """A literal the engine assigns to ``name`` in ``relative``, read without importing it."""
    return _parity.engine_literal(relative, name)


def _engine_phases() -> tuple[str, ...]:
    return _engine_value("ivy_lsp/infra/progress.py", "PHASES")


def _engine_recovering_tools() -> set[str]:
    metadata = _engine_value("ivy_lsp/mcp/tools/__init__.py", "_TOOL_METADATA")
    return {name for name, meta in metadata.items() if meta.get("recovers")}


def _catalog_lost_message(*, recoverable: bool, retention: float) -> str:
    """The lost-in-flight message as the catalog quotes it, ``<N>`` and ``<tool>`` kept."""
    return lost_message(
        "<tool>", recoverable=recoverable, retention=retention, elapsed_s="<N>"
    )


def _between(text: str, opening: str, closing: str) -> str:
    """The text after ``opening`` up to the first ``closing`` after it."""
    start = text.index(opening) + len(opening)
    return text[start : text.index(closing, start)]


def _progress_row() -> str:
    """The ``Returns (progress)`` row, its escaped pipes read as pipes."""
    return _row(_status_section(), "Returns (progress)").replace("\\|", "|")


# ------------------------------------------------------------------ ivy_status


def test_the_parameters_row_names_the_progress_mode_and_call_id():
    row = _row(_status_section(), "Parameters")
    assert "mode (str: capabilities/health/progress" in row
    assert "call_id (str, None" in row
    assert 'mode="progress" only' in row


def test_the_progress_row_names_every_field_of_a_record():
    """The record's ``{ … }`` list names exactly the record view's fields."""
    record = _between(_progress_row(), "A record is {", "}")
    assert set(re.findall(r"`([a-z_]+)`", record)) == {
        "where",
        "id",
        "kind",
        "name",
        "phase",
        "detail",
        "started_at",
        "elapsed_s",
        "budget_s",
        "budget_remaining_s",
        "extra",
    }


def test_the_progress_row_names_every_field_of_the_answer():
    """The answer's ``{ … }`` list names its backticked keys exactly."""
    answer = _between(_progress_row(), "| Returns (progress) | {", "}")
    assert set(re.findall(r"`([a-z_]+)`", answer)) == {
        "records",
        "host",
        "retention_s",
        "warnings",
    }


_NOTES_HEADER = "| Where | Id | Name | Args | Phase | Detail | Elapsed | Budget left | Notes |"

# The Notes cell's texts, in the formatter's fixed order.
_NOTES_TEXTS = (
    "`recovered from <recovered_from>`",
    "`for <caller_call_id>`",
    "`not sent: <delegation_reason>`",
    "`cache hit`",
    "`superseded`",
    "`deadline passed`",
    "`queued <queued_s, one decimal> s`",
)


def test_the_progress_row_gives_the_tables_header_with_its_notes_column():
    assert f"`{_NOTES_HEADER}`" in _progress_row()


def test_the_progress_row_gives_each_notes_text_in_its_fixed_order():
    """Each text is named once, in the order the cell joins them, then the empty cell."""
    notes = _between(_progress_row(), "The Notes cell lists", "when none applies.")
    at = [notes.index(text) for text in _NOTES_TEXTS]
    assert at == sorted(at), notes
    assert "joined by `; `" in notes
    assert notes.rstrip().endswith("`—`"), notes


def test_the_progress_row_says_a_run_clock_job_reads_its_wait_once_it_has_run():
    assert "Every run-clock job reads `queued N s` once it has run" in _progress_row()


@pytest.mark.parametrize(
    "key",
    [
        "args",
        "caller_call_id",
        "caller_session",
        "recovered_from",
        "delegation",
        "delegation_reason",
        "port",
        "route",
        "host_session_id",
        "cache_hit",
        "staging",
        "submission_order",
        "superseded",
        "deadline_passed",
        "queued_s",
    ],
)
def test_the_progress_row_names_every_extra_key_the_engine_writes(key):
    extra = _between(_progress_row(), "`extra` holds what else", "The Notes cell lists")
    assert f"`{key}`" in extra, key


def test_the_progress_row_says_args_is_cut():
    assert "`args`, its first eight arguments, long values cut" in _progress_row()


def test_the_progress_row_names_the_engines_phase_set_in_its_order():
    row = _row(_status_section(), "Returns (progress)")
    assert " | ".join(f"`{phase}`" for phase in _engine_phases()) in row.replace(
        "\\|", "|"
    )


def test_the_progress_row_says_an_unread_host_is_stated():
    row = _row(_status_section(), "Returns (progress)")
    assert "`host`" in row
    assert "`error`" in row
    assert "`warnings`" in row


def test_the_concurrency_row_says_no_slot_and_local_only():
    row = _row(_status_section(), "Concurrency")
    assert "local_only" in row
    assert "takes no concurrency slot" in row


def test_when_to_use_names_the_progress_mode():
    section = _status_section()
    when = section[section.index("**When to use:**") :]
    assert '`mode="progress"`' in when


# ------------------------------------------------------- recovery and the header


def test_the_reply_header_paragraph_names_every_value_the_contract_writes():
    """Each ``REPLY_HEADER_VALUES`` row of the vendored contract is named there."""
    if str(HOOK_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(HOOK_SCRIPTS))
    from lib.outcome_contract import REPLY_HEADER_VALUES

    paragraph = _paragraph("**The reply header.**")
    missing = [key for key, _, _ in REPLY_HEADER_VALUES if f"`{key}`" not in paragraph]
    assert not missing, f"the reply-header paragraph does not name {missing}"


@pytest.mark.parametrize(
    ("key", "label"),
    [
        ("recovered_from", "Recovered from"),
        ("completed_at", "Completed at"),
        ("recoverable", "Recoverable"),
    ],
)
def test_the_reply_header_paragraph_names_the_new_rows_with_their_labels(key, label):
    paragraph = _paragraph("**The reply header.**")
    assert f"`{key}` (`**{label}**`" in paragraph


def test_the_recovery_paragraph_names_exactly_the_engines_covered_tools():
    paragraph = _flat(_paragraph("**A repeat call answered from an earlier run.**"))
    opening = "The covered tools are the 14 read-only ones: "
    assert opening in paragraph
    start = paragraph.index(opening) + len(opening)
    sentence = paragraph[start : paragraph.index(".", start)]
    named = re.findall(r"`(ivy_[a-z_]+)`", sentence)
    assert len(named) == len(set(named)), f"a tool is named twice: {named}"
    assert set(named) == _engine_recovering_tools()


def test_the_recovery_paragraph_names_what_voids_a_kept_answer():
    paragraph = _flat(_paragraph("**A repeat call answered from an earlier run.**"))
    for cause in (
        "`.ivy` file",
        "`*_requirements.yaml`",
        "rebuild",
        "`stats`",
        "deep-index run",
    ):
        assert cause in paragraph, cause


def test_the_recovery_paragraph_says_a_repeat_network_read_fetches_nothing():
    """A repeat network read is answered from the earlier fetch."""
    paragraph = _flat(_paragraph("**A repeat call answered from an earlier run.**"))
    assert "`check_online=True`" in paragraph
    assert "is answered from the earlier fetch and fetches nothing" in paragraph


def test_the_recovery_paragraph_says_protocol_never_splits_a_check():
    paragraph = _flat(_paragraph("**A repeat call answered from an earlier run.**"))
    assert (
        "so `use_cache`, `compact`, `protocol`, `timeout` and the output caps never "
        "tell two checks apart" in paragraph
    )
    assert (
        "A recovered `ivy_verify` answer writes no `verify_result` row for this "
        "call, in any home." in paragraph
    )


def test_the_recovery_paragraph_says_whose_journal_rows_a_recovered_verify_keeps():
    """A recovered verify keeps its run's journal fields only for the run's caller."""
    paragraph = _flat(_paragraph("**A repeat call answered from an earlier run.**"))
    assert (
        "It keeps the earlier run's `journal_event_ids`, `journal_protocol_dir` and "
        "`verify_result not journalled:` warnings only when the retrying call's "
        "session and `protocol` equal the run's; otherwise, including when either "
        "session is unknown, it carries none." in paragraph
    )


def test_the_recovery_paragraph_says_a_retention_of_0_turns_recovery_off():
    paragraph = _flat(_paragraph("**A repeat call answered from an earlier run.**"))
    message = _catalog_lost_message(recoverable=False, retention=0)
    assert (
        "A `progress_retention` of 0 turns recovery off: nothing is kept or "
        "recovered, `recoverable` reads `false` for every tool, and a reply lost "
        f"in flight has no retry clause, its message exactly `{message}`"
        in paragraph
    )


def test_the_recovery_paragraph_names_the_run_and_never_a_lost_reply():
    """A recovered answer is defined by the run it came from, never as a lost reply."""
    paragraph = _flat(_paragraph("**A repeat call answered from an earlier run.**"))
    assert "an earlier or concurrent run of the same call" in paragraph
    assert "reply was lost" not in paragraph
    assert "your reply" not in paragraph


def test_the_lost_in_flight_text_quotes_the_engines_message():
    """The covered tool's message, composed by the engine's ``lost_message``."""
    banner = _flat(_paragraph("**Workspace context (the `> ` banner).**"))
    message = _catalog_lost_message(
        recoverable=True, retention=engine_retention_default()
    )
    assert f"`{_flat(message)}`" in banner
    assert "`recoverable`" in banner


def test_the_lost_in_flight_text_says_recoverable_is_true_only_above_a_retention_of_0():
    banner = _flat(_paragraph("**Workspace context (the `> ` banner).**"))
    assert "`true` for a covered tool while `progress_retention` is above 0" in banner


# ------------------------------------------------------- the deep index window


def test_the_deep_index_paragraph_quotes_the_line_of_an_early_end_and_no_entry_repeats_it():
    """The line is the engine's own, composed for the counts N and M."""
    primitives = _parity.import_engine("ivy_lsp.mcp.tools.formatters.primitives")
    (line,) = primitives.ended_early_lines({"deep_index_ended_early": {"reread": "N", "of": "M"}})
    assert f"`{line}`" in _paragraph("**Deep index window.**")
    assert _catalog().count(line.split(":")[0]) == 1


def test_a_pool_that_breaks_does_not_end_the_deep_index():
    """Only an exception or a stop ends it before every file is read."""
    window = _paragraph("**Deep index window.**")
    assert "(its end, an exception, or a stop)" in window
    assert "A process pool that the system refuses, or that breaks, does not end it" in window
    assert "reads the files without a result one by one" in window
    assert "than it set out to read (an exception or a stop)" in window


# ------------------------------------------------- the error reference's § 9


def _sidecar_failure_pattern() -> str:
    """The ``**Pattern:**`` line of ``error-reference.md`` § 9, Sidecar Delegation Failure."""
    text = ERROR_REFERENCE.read_text(encoding="utf-8")
    start = text.index("## 9. Sidecar Delegation Failure\n")
    end = text.find("\n## ", start + 1)
    section = text[start : end if end != -1 else len(text)]
    lines = [line for line in section.splitlines() if line.startswith("**Pattern:**")]
    assert len(lines) == 1, lines
    return lines[0]


def test_the_sidecar_failure_pattern_names_a_call_not_sent_and_a_call_lost():
    """A call not sent runs locally; one sent and then lost is INCOMPLETE and never re-run."""
    pattern = _sidecar_failure_pattern()
    assert "not sent" in pattern
    assert "falls through to a local run" in pattern
    assert "sent and then lost" in pattern
    assert "INCOMPLETE `still_computing`" in pattern
    assert "`recoverable`" in pattern
    assert "is not re-run" in pattern
    assert "ended before the reply, as it does at once when the sidecar's process ends" in pattern


def test_a_call_whose_engine_ended_reads_aborted_except_an_experiment():
    pattern = _sidecar_failure_pattern()
    ended = pattern[pattern.index("When the connection ended and nothing serves the sidecar's port any more") :]
    assert "INCOMPLETE `aborted` without `recoverable`" in ended
    assert "`ivy_iut_test` keeps `still_computing` with `**Recoverable**: false`" in ended


def test_a_lost_experiment_is_looked_for_in_the_folder_its_message_names():
    text = ERROR_REFERENCE.read_text(encoding="utf-8")
    pattern = _sidecar_failure_pattern()
    assert "names the experiment's folder, `outputs/ivy-iut-<id>` below the PANTHER root" in pattern
    assert "asks the experiment to stop, and PANTHER then removes its containers and its network by itself" in pattern
    assert "after any other end, such as a crash or a `kill -9`, nothing asks the experiment to stop" in pattern
    assert "For `ivy_iut_test`, look first in the folder that the message names" in text


def test_a_call_whose_sidecar_ends_is_answered_at_once():
    text = ERROR_REFERENCE.read_text(encoding="utf-8")
    assert "So is a call whose sidecar process ends, and that one is answered at once." in text
    assert "lost on the way" not in text
