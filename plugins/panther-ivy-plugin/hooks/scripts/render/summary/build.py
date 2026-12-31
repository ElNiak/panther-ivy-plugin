"""Build the Session summary and write it to the session's record.

The SessionEnd hook (``render/summary/main.py``) and the turn-end hook
(``record/turn-end.py``) both call :func:`record_summary`, so the two write
the same document by the same route.

The document has one section per workflow the session ran, found from this
session's own journal rows in every home and rendered from
``styles/summaries/<workflow>.md``, then a session-wide section from
``styles/summaries/none.md`` (the ``.ivy`` files modified, lint, claim
markers, the agents dispatched, tool metrics), always last. A run whose
workflow has no template there is left out, and a warning on the hook's line
names the workflow, its home and the template it looked for. It is written
whole to ``session-summary.md`` in the session's observability directory.
The model never sees it.

The ``sys.path`` bootstrap below makes ``lib.*`` importable when this module
is imported standalone. When imported through a hook's entry point the
bootstrap is redundant but harmless.
"""

import os
import sys
from pathlib import Path
from typing import Literal, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib.hook_utils import is_session_active, push_warning, session_root
from lib.side_state import SESSION_SUMMARY, side_state
from lib.style_utils import load_style_file, resolve_plugin_root
from render.summary.helpers import (
    CLAIM_KINDS,
    GitBudgetSpent,
    check_lint,
    count_claims,
    dispatched_agents,
    find_modified_ivy_files,
    gather_tool_metrics,
    render_template,
    run_fields,
    session_rows,
    session_runs,
    session_used_ivy_tools,
    votes_closed_once,
)


def session_fields(ivy_files: list[str], hook_input: dict) -> dict[str, str]:
    """The session-wide fields ``none.md`` renders from.

    Args:
        ivy_files: In-scope ``.ivy`` paths modified this session, absolute.
        hook_input: The calling hook's payload, for the session's event log,
            which the agents and the tool metrics are read from.

    Returns:
        ``ivy_files``, ``lint_issues``, ``claims``, ``agents`` and
        ``tool_metrics`` as strings; empty when there is nothing to say.
    """
    root, _source = session_root()
    lint: list[str] = []
    claims = {k: 0 for k in CLAIM_KINDS}
    for path in ivy_files:
        try:
            content = Path(path).read_text()
        except OSError:
            continue
        issues = check_lint(content)
        if issues:
            shown = os.path.relpath(path, root) if root else path
            # The summary is UTF-8 text; a name that is not is shown with its bytes spelled out.
            shown = shown.encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")
            lint.append(f"  - {shown}: {', '.join(issues)}")
        for key, n in count_claims(content).items():
            claims[key] += n
    return {
        "ivy_files": str(len(ivy_files) or ""),
        "lint_issues": ("\n" + "\n".join(lint)) if lint else "",
        "claims": ", ".join(
            f"{claims[k]} {label}"
            for k, (_pattern, label) in CLAIM_KINDS.items()
            if claims[k]
        ),
        "agents": dispatched_agents(hook_input),
        "tool_metrics": gather_tool_metrics(hook_input),
    }


def build_summary(
    session_id: str, hook_input: dict, *, git_budget_s: float | None = None
) -> tuple[str, int]:
    """Render the whole summary.

    Args:
        session_id: The session whose journal rows become the sections.
        hook_input: The calling hook's payload, for the session's own slots.
        git_budget_s: How long the ``git`` calls that list the modified files
            may take together; ``None`` sets no shared budget.

    Returns:
        The markdown document and the number of workflow sections in it; the
        document is ``""`` when there is nothing to report at all.

    Raises:
        GitBudgetSpent: ``git_budget_s`` ran out before the file list was whole.
    """
    plugin_root = resolve_plugin_root()
    sections: list[str] = []
    left_out: set[tuple[str, str]] = set()
    for home, workflow, rows in session_runs(votes_closed_once(session_rows(session_id))):
        relative = f"summaries/{workflow}.md"
        template = load_style_file(plugin_root, relative)
        if not template:
            # A run is never rendered under a stand-in heading: it is left out,
            # and the line says which workflow, in which home, had no template.
            if (workflow, home) not in left_out:
                left_out.add((workflow, home))
                push_warning(
                    f"[ivy-summary] workflow {workflow!r} in {home} has no summary "
                    f"template at {Path(plugin_root) / 'styles' / relative}; "
                    "its run is left out of the summary"
                )
            continue
        sections.append(render_template(template, run_fields(home, workflow, rows)))
    general = load_style_file(plugin_root, "summaries/none.md") or ""
    ivy_files = find_modified_ivy_files(hook_input, budget_s=git_budget_s)
    fields = session_fields(ivy_files, hook_input)
    sections = [section for section in sections if section]
    tail = render_template(general, fields)
    if not sections and not tail:
        return "", 0
    parts = [f"# Session summary\n\nSession `{session_id}`.", *sections]
    if tail:
        parts.append(tail)
    return "\n\n".join(parts) + "\n", len(sections)


def session_is_active(session_id: str, hook_input: dict) -> bool:
    """True when the session touched Ivy, by any of three signs.

    Args:
        session_id: The payload's session id.
        hook_input: The calling hook's payload, for the hook-events slot.

    Returns:
        True when the session-activity flag is set, or the session wrote
        journal rows in some home, or its hook-events record shows an
        ivy-tools call.
    """
    return (
        is_session_active()
        or bool(session_rows(session_id))
        or session_used_ivy_tools(hook_input)
    )


class SummaryWrite(NamedTuple):
    """What one attempt to write the Session summary did.

    Attributes:
        outcome: ``recorded`` when the store applied the write; ``failed``
            when it did not, or when the build was cut short; ``nothing``
            when there was nothing to report and so nothing to write.
        path: The file the store names for the summary, or None when it
            names none.
        runs: The number of workflow sections in the document.
        clause: The words that report the outcome on a hook's line.
    """

    outcome: Literal["recorded", "failed", "nothing"]
    path: Path | None
    runs: int
    clause: str


def record_summary(
    hook_input: dict, session_id: str, *, git_budget_s: float | None = None
) -> SummaryWrite:
    """Build this session's summary and write it whole to its record.

    Args:
        hook_input: The calling hook's own stdin payload. The store acts for
            the session it names, and for no one when it names none.
        session_id: The payload's session id.
        git_budget_s: How long the build's ``git`` calls may take together;
            ``None`` sets no shared budget. A build that runs out writes
            nothing, so the file of an earlier write stays as it is.

    Returns:
        The outcome, the file, the section count and the clause for the line.
        The clause says ``recorded`` only when the store applied the write.
    """
    store = side_state(hook_input)
    target = store.path(SESSION_SUMMARY)
    where = target or "no record location"
    try:
        summary, runs = build_summary(session_id, hook_input, git_budget_s=git_budget_s)
    except GitBudgetSpent:
        return SummaryWrite(
            "failed",
            target,
            0,
            f"session summary NOT written to {where} "
            f"(git did not list the modified files within {git_budget_s:g} s)",
        )
    if not summary:
        return SummaryWrite(
            "nothing", target, 0, "session summary: nothing to report, not written"
        )
    # Written whole, under the slot's lock and atomically, by the store; a
    # failure comes back as a not-applied change with the store's own warning.
    if target is None or not store.update(SESSION_SUMMARY, lambda _previous: summary).applied:
        return SummaryWrite("failed", target, runs, f"session summary NOT written to {where}")
    return SummaryWrite(
        "recorded",
        target,
        runs,
        f"recorded session summary ({runs} workflow section(s)) to {target}",
    )
