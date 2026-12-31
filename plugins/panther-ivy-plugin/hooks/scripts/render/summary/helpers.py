"""Helper utilities for the Session summary.

Imported by :mod:`render.summary.build`. Holds the file-discovery, lint,
claim-counting and tool-metric helpers, and the pieces that turn this
session's journal rows into per-workflow sections rendered from
``styles/summaries/*.md``, so the builder stays focused on assembling the
document and writing it.

The ``sys.path`` bootstrap below makes ``lib.*`` importable when this module
is imported standalone (e.g. from a test that does
``from render.summary.helpers import check_lint``). When imported through
``main.py`` the bootstrap is redundant but harmless.
"""

import collections
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib.git_env import GitFailed, run_git
from lib.hook_utils import called_agent_type, push_warning, session_root, short_name
from lib.side_state import HOOK_EVENTS, side_state, sessions_root
from lib.workflow_state import JournalParserMissingError, get_journal_entries
# The readers' view of every home (each protocol directory, then the plugin
# home); the same pair `find_active_flags()` is built on.
from lib.workflow_state.context import _find_protocol_testing_root, _homes

# The one non-code pattern (native blocks, string literals and comments) and the
# one header rule, both owned by the PostToolUse lint: a `#` inside a string
# literal is text, not a comment. Imported rather than copied so the two
# structural checks cannot drift apart again; the pattern stays private there
# because `lint/ivy.py` is its owner and this module is its only other reader.
from posttooluse.lint.ivy import _NON_CODE, has_lang_header

# Each claim kind, named once: the marker that counts it and the label the summary's
# claims line gives it. The line lists the kinds in this order.
CLAIM_KINDS: dict[str, tuple[re.Pattern[str], str]] = {
    "resolved": (re.compile(r"RESOLVED\("), "confirmed"),
    "iut_finding": (re.compile(r"IUT_FINDING\("), "IUT findings"),
    "guard_added": (re.compile(r"GUARD_ADDED\("), "guards added"),
    # A deferral is one `#` line naming the deferred work ticket and nothing else; the
    # reason lives in the ticket. Only that form counts.
    "deferred": (re.compile(r"# DEFERRED t-[0-9a-f]{12}\b"), "deferred"),
    "n_a": (re.compile(r"N/A\("), "N/A"),
    "known_deviation": (re.compile(r"KNOWN_DEVIATION\("), "known deviations"),
}


def _resolve_session_start_mtime(hook_input: dict | None = None) -> float | None:
    """Return the current session's SessionStart timestamp as a Unix epoch.

    Reads the first ``SessionStart`` event from the ``HOOK_EVENTS`` slot and
    converts its ISO-8601 ``timestamp`` field. The slot owns the path, so the
    basename is not spelled a second time here and the key is the writer's
    (``_safe``-normalised) one rather than a raw id this reader composed.

    Args:
        hook_input: The calling hook's parsed stdin payload, so the slot resolves
            *this* session. ``None`` falls back to the store's ambient chain,
            which two concurrent sessions in one workspace can share.

    Returns:
        The epoch seconds of the first ``SessionStart`` event, or ``None``
        when the session is unnamed, the events file is absent, or no
        ``SessionStart`` has been written yet. Callers should treat ``None``
        as "do not filter" and keep all files (fail-open).
    """
    events_path = side_state(hook_input).path(HOOK_EVENTS)
    if events_path is None or not events_path.is_file():
        return None
    events_file = str(events_path)
    try:
        with open(events_file) as f:
            for line in f:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("event_type") != "SessionStart":
                    continue
                ts = event.get("timestamp", "")
                if not ts:
                    continue
                try:
                    return datetime.fromisoformat(ts).timestamp()
                except ValueError:
                    return None
    except OSError:
        return None
    return None


def _is_under_protocol_testing(path: str) -> bool:
    """Return True if path is under a protocol-testing work tree.

    Walks ancestors of the given path looking for a ``.panther-ivy/``
    marker directory. Any ``.ivy`` file outside such a tree (e.g. scratch
    files at the repo root) is excluded from the lint pass.
    """
    p = Path(path).resolve()
    for ancestor in p.parents:
        if (ancestor / ".panther-ivy").is_dir():
            return True
    return False


#: The guard on one ``git`` call when the caller sets no budget for the two.
_GIT_GUARD_S = 2.0


class GitBudgetSpent(Exception):
    """The caller's budget for the ``git`` calls ran out before the file list was whole."""


def find_modified_ivy_files(
    hook_input: dict | None = None, *, budget_s: float | None = None
) -> list[str]:
    """Find .ivy files modified, staged, or newly created in this session.

    Modified (vs HEAD) and staged files are returned unconditionally so
    legitimate uncommitted git deltas always surface. Untracked files
    are additionally filtered by mtime against the current session's
    ``SessionStart`` timestamp, so pre-existing scratch files that
    predate the session do not pollute the session summary.

    The mtime filter is fail-open: when the session-start timestamp
    cannot be resolved (no hook-events.jsonl, unknown session id, malformed
    timestamp, or stat() error on the file), the untracked file is
    kept rather than silently dropped.

    Only files whose ancestor tree contains a ``.panther-ivy/`` marker
    directory are included. Scratch ``.ivy`` files at the repo root are
    excluded.

    Args:
        hook_input: The calling hook's parsed stdin payload, passed straight
            through to :func:`_resolve_session_start_mtime` so the mtime
            filter reads *this* session's events file.
        budget_s: How long the two ``git`` calls may take together, or
            ``None`` to guard each one on its own.

    Returns:
        Sorted absolute paths, under the workspace root, of the in-scope
        ``.ivy`` files. Empty when there is no workspace root to query.

    Raises:
        GitBudgetSpent: ``budget_s`` ran out before both calls finished.
            A list cut short is never returned as if it were whole.
    """
    files: set[str] = set()

    # Every hook runs with cwd = the PANTHER superproject, where the only
    # thing a .ivy edit moves is the panther_ivy gitlink. The git commands
    # must run in the submodule that actually holds protocol-testing/,
    # which is the workspace root the rest of the plugin resolves.
    root, _source = session_root()
    if root is None:
        return []

    deadline = None if budget_s is None else time.monotonic() + budget_s

    def guard() -> float:
        """The timeout for one more ``git`` call."""
        if deadline is None:
            return _GIT_GUARD_S
        left = deadline - time.monotonic()
        if left <= 0:
            raise GitBudgetSpent
        return left

    def listing(*args: str) -> list[str]:
        """The entries one ``git`` call lists, each as git holds it.

        ``-z`` ends each entry with a NUL and quotes no name. A name is bytes, not always
        UTF-8, so the others are kept as Python keeps them in a path.
        """
        result = run_git(str(root), *args, "-z", timeout=guard())
        return result.stdout.decode("utf-8", "surrogateescape").split("\0")

    try:
        # `git status` names what `git diff HEAD` and `git diff --cached` would. Those two
        # rewrite the index, whatever GIT_OPTIONAL_LOCKS says, and take its lock for it.
        # With no budget each call is guarded at 2 s. Under a budget it is
        # guarded at what is left of it, so the two calls together cannot
        # outlast the caller, and a call that runs out ends the listing.
        entries = iter(listing("status", "--porcelain", "--untracked-files=no"))
        for entry in entries:
            state, rel = entry[:2], entry[3:]
            if "R" in state or "C" in state:
                next(entries, None)  # the name the file had before
            if not rel.endswith(".ivy"):
                continue
            path = str(root / rel)
            if _is_under_protocol_testing(path):
                files.add(path)
    except subprocess.TimeoutExpired:
        if deadline is not None:
            raise GitBudgetSpent from None
    except (FileNotFoundError, GitFailed):
        pass

    session_start = _resolve_session_start_mtime(hook_input)
    try:
        for rel in listing("ls-files", "--others", "--exclude-standard"):
            if not rel.endswith(".ivy"):
                continue
            path = str(root / rel)
            if not _is_under_protocol_testing(path):
                continue
            if session_start is None:
                files.add(path)
                continue
            try:
                if os.path.getmtime(path) >= session_start:
                    files.add(path)
            except OSError:
                files.add(path)
    except subprocess.TimeoutExpired:
        if deadline is not None:
            raise GitBudgetSpent from None
    except (FileNotFoundError, GitFailed):
        pass

    return sorted(files)


def check_lint(content: str) -> list[str]:
    """Check .ivy file content for structural lint issues.

    The header rule and the non-code pattern are the PostToolUse lint's.

    Args:
        content: The ``.ivy`` file's text.

    Returns:
        One line per issue found, empty when the text is structurally sound.
    """
    issues: list[str] = []
    if not has_lang_header(content):
        issues.append("missing #lang header")

    # One left-to-right pass: stripping `#.*` first (as this did until
    # hook-review ticket 44) let a `#` inside a string eat its line's brace.
    stripped = _NON_CODE.sub("", content)
    opens = stripped.count("{")
    closes = stripped.count("}")
    if opens != closes:
        issues.append(f"unbalanced braces ({opens}/{closes})")

    return issues


def count_claims(content: str) -> dict[str, int]:
    """Count claim discussion markers in file content, one count per kind of ``CLAIM_KINDS``."""
    counts: dict[str, int] = {}
    for name, (pattern, _label) in CLAIM_KINDS.items():
        counts[name] = len(pattern.findall(content))
    return counts


def gather_tool_metrics(hook_input: dict | None = None) -> str:
    """Read observability JSONL and aggregate tool call metrics.

    Prefers the current session's ``hook-events.jsonl``, located by the
    ``HOOK_EVENTS`` slot rather than composed here, so concurrent Claude Code
    sessions sharing the same observability directory cannot pollute each
    other's session summaries. Falls back to the latest-mtime walk only when the
    slot cannot name a file or that file does not exist yet.

    The walk matches ``hook-events.jsonl`` exactly: ivy-lsp writes its own
    ``events.jsonl`` into the same session directories, in a format whose
    records this parser would silently count as zero tool calls.

    Args:
        hook_input: The calling hook's parsed stdin payload, so the slot resolves
            *this* session. ``None`` falls back to the store's ambient chain.

    Returns:
        A one-line ``Tool calls: …`` summary, or ``""`` when nothing was
        recorded.
    """
    events_dir = str(sessions_root())

    if not os.path.isdir(events_dir):
        return ""

    latest = None

    candidate = side_state(hook_input).path(HOOK_EVENTS)
    if candidate is not None and candidate.is_file():
        latest = str(candidate)

    if latest is None:
        for root, _dirs, filenames in os.walk(events_dir):
            for fname in filenames:
                if fname == "hook-events.jsonl":
                    path = os.path.join(root, fname)
                    if latest is None or os.path.getmtime(path) > os.path.getmtime(latest):
                        latest = path

    if not latest:
        return ""

    tool_counts: collections.Counter = collections.Counter()
    errors = 0
    try:
        with open(latest) as f:
            for line in f:
                try:
                    event = json.loads(line)
                    etype = event.get("event_type", "")
                    if etype == "PostToolUse":
                        tool = event.get("payload", {}).get("tool_name", "unknown")
                        tool_counts[tool] += 1
                    if etype == "PostToolUseFailure":
                        errors += 1
                except json.JSONDecodeError:
                    continue
    except OSError:
        return ""

    if not tool_counts:
        return ""

    top = ", ".join(f"{t}={c}" for t, c in tool_counts.most_common(5))
    return f"Tool calls: {sum(tool_counts.values())} ({top}). Errors: {errors}"


#: What a recorded ``Agent`` call is counted under when the call sent the type's
#: key and the row kept no value for it.
_TYPE_NOT_RECORDED = "type not recorded"

# Every row of an ``Agent`` call holds this text. A row without it is skipped
# before it is parsed, so a long record costs a scan and not a parse per row.
_AGENT_ROW_MARK = '"Agent"'


def _event_log_generations(hook_input: dict | None) -> list[Path]:
    """This session's own event log: its rotated generations, oldest first, then the live file.

    ``HOOK_EVENTS`` rotates, so the live file alone holds only the tail of a
    busy session. There is no fallback to the newest log in the record, as
    :func:`gather_tool_metrics` has: what is read here is reported as this
    session's, so another session's log must never stand in for it.
    """
    live = side_state(hook_input).path(HOOK_EVENTS)
    if live is None:
        return []
    backups = HOOK_EVENTS.rotate[1] if HOOK_EVENTS.rotate else 0
    older = [live.with_name(f"{live.name}.{i}") for i in range(backups, 0, -1)]
    return [*older, live]


def _dispatch_bucket(summary: dict) -> str:
    """The name one recorded ``Agent`` call is counted under."""
    keys = summary.get("keys")
    if (
        summary.get("subagent_type") is None
        and isinstance(keys, list)
        and "subagent_type" in keys
    ):
        return _TYPE_NOT_RECORDED
    return short_name(called_agent_type(summary))


def dispatched_agents(hook_input: dict | None = None) -> str:
    """Count the agents this session dispatched, by type, from its own event log.

    One PreToolUse row of the ``Agent`` tool is one dispatch, counted when the
    call was made: inside a workflow or not, a plugin agent or any other. A
    call the runtime then refused is counted too, because its row exists and
    nothing in the record says the agent never started. The row a call leaves
    when it returns is never counted: it keeps no type, and counting it would
    double every dispatch.

    A plugin agent is counted under its short name, so its prefixed and its
    bare spelling are one type. A call that named no type, or a blank one,
    starts the default agent, so it is counted with the calls that named
    ``general-purpose``; so is a row that holds neither a type nor its
    ``keys``. ``type not recorded`` counts the rows whose ``keys`` say that the
    call sent the type's key and that kept no value for it. A label the call
    passed is never shown.

    Args:
        hook_input: The calling hook's parsed stdin payload, so the slot
            resolves *this* session's log.

    Returns:
        ``"<total> (<type>=<n>, ...)"``, the most frequent type first and types
        tied on their count in the order of their first dispatch, or ``""``
        when no dispatch was recorded.
    """
    counts: collections.Counter = collections.Counter()
    for path in _event_log_generations(hook_input):
        try:
            with open(path) as f:
                for line in f:
                    if _AGENT_ROW_MARK not in line:
                        continue
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(event, dict) or event.get("event_type") != "PreToolUse":
                        continue
                    payload = event.get("payload")
                    if not isinstance(payload, dict) or payload.get("tool_name") != "Agent":
                        continue
                    summary = payload.get("tool_summary")
                    counts[_dispatch_bucket(summary if isinstance(summary, dict) else {})] += 1
        except OSError:
            # A generation that is not there, or cannot be read, costs its own
            # rows and no one else's.
            continue
    if not counts:
        return ""
    listed = ", ".join(f"{name}={n}" for name, n in counts.most_common())
    return f"{sum(counts.values())} ({listed})"


_IVY_TOOL_MARK = "panther-ivy-plugin_ivy-tools__"

# How far back each journal is read. `get_journal_entries` parses the whole
# file and then slices, so a wide window costs nothing; rotation keeps a
# journal near 200 rows.
_JOURNAL_WINDOW = 400


def session_used_ivy_tools(hook_input: dict | None) -> bool:
    """True when this session's own hook-events record shows an ivy-tools call.

    A second sign of activity beside the session-activity flag, for a session
    whose flag is not where this run looks or was never written. The
    ``HOOK_EVENTS`` record is session-scoped and kept as long as the flag is.
    Its rows name the tool but not its input, so a session whose only Ivy
    activity was editing ``.ivy`` files is invisible here and rests on the flag.
    """
    events_path = side_state(hook_input).path(HOOK_EVENTS)
    if events_path is None or not events_path.is_file():
        return False
    try:
        with open(events_path) as f:
            for line in f:
                if _IVY_TOOL_MARK in line:
                    return True
    except OSError:
        return False
    return False


def session_rows(session_id: str) -> list[tuple[str, dict]]:
    """Every journal row this session wrote, in every home, oldest first.

    Args:
        session_id: The bare session id. A row counts only when its envelope
            ``session_id`` is exactly this; a peer's row, and an unstamped row
            (read as "not mine", journaling-internals §4.3), never do. Nor does
            a row that is not a mapping, or whose payload is neither null nor one.

    Returns:
        ``(home label, row)`` pairs sorted by ``ts``. The label is the
        protocol directory's name, or ``plugin`` for the plugin home.
    """
    root, _ = _find_protocol_testing_root()
    if root is None:
        return []
    rows: list[tuple[str, dict]] = []
    for home in _homes(root):
        label = "plugin" if os.path.abspath(home) == os.path.abspath(root) else os.path.basename(home)
        try:
            entries = get_journal_entries(home, last_n=_JOURNAL_WINDOW)
        except JournalParserMissingError:
            # Not one home's fault: the install every home shares cannot read
            # any of them, so the crash guard names it instead.
            raise
        except Exception as exc:
            # One unreadable home must not cost the others' sections, so the
            # summary goes on without it -- and says so (Engine Landing 22, P3).
            push_warning(
                f"[ivy-summary] journal in {home} not read ({type(exc).__name__}: {exc}); "
                "its rows are left out of the summary"
            )
            continue
        rows.extend(
            (label, entry)
            for entry in entries
            if str(entry.get("session_id") or "") == session_id
        )
    rows.sort(key=lambda pair: str(pair[1].get("ts") or ""))
    return rows


def votes_closed_once(rows: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
    """Fold a ``gate_verdict`` that supersedes another into the row it supersedes.

    A critic's late reply closes its gate again with a second row for the same
    vote. The first row keeps its place and takes the later one's payload, so the
    run that asked for the vote shows its outcome once. The later row is gone from
    its own run, so it does not move the time that run ended.

    Args:
        rows: One session's rows, as :func:`session_rows` gives them.

    Returns:
        The rows without the folded ones. A verdict that names no earlier row
        among them is kept as it is.
    """
    kept: list[tuple[str, dict]] = []
    places: dict[str, int] = {}
    for home, row in rows:
        place = len(kept)
        if row.get("type") == "gate_verdict":
            payload = row.get("payload") or {}
            earlier = payload.get("supersedes")
            if isinstance(earlier, str):
                place = places.get(earlier, place)
            if isinstance(row.get("event_id"), str):
                places[row["event_id"]] = place
            if place < len(kept):
                first_home, first = kept[place]
                kept[place] = (first_home, {**first, "payload": payload})
                continue
        kept.append((home, row))
    return kept


def session_runs(rows: list[tuple[str, dict]]) -> list[tuple[str, str, list[dict]]]:
    """Split this session's rows into workflow runs, in run order.

    A run is a maximal stretch of consecutive rows with the same home and
    the same envelope ``workflow``. Rows with no workflow belong to none.

    Returns:
        ``(home, workflow, rows)`` triples.
    """
    runs: list[tuple[str, str, list[dict]]] = []
    for home, row in rows:
        workflow = str(row.get("workflow") or "")
        if not workflow:
            continue
        if runs and runs[-1][0] == home and runs[-1][1] == workflow:
            runs[-1][2].append(row)
        else:
            runs.append((home, workflow, [row]))
    return runs


def _stamp(ts: object) -> str:
    return str(ts or "")[:16].replace("T", " ")


def _ordered_unique(values: list[str]) -> list[str]:
    seen: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.append(value)
    return seen


def _status_counts(verify: list[dict]) -> str:
    tally = collections.Counter(str(p.get("status") or "?") for p in verify)
    return ", ".join(f"{n} {status}" for status, n in tally.most_common())


def _verify_summary(verify: list[dict]) -> str:
    """Count ``verify_result`` rows by status, per-action rows apart.

    A row carrying ``action`` (Engine Landing 22) is a per-action check: one
    action's preservation of the invariants, never the isolate. The summary
    folds outcomes, so per-action rows are never counted with whole-isolate ones
    (map #9's 33 ruling 2; controller Ruling 28): ``1 PASS; per-action: 1 FAIL,
    1 PASS``. A run with whole-isolate rows only reads as it always has.
    """
    whole = _status_counts([p for p in verify if not p.get("action")])
    per_action = _status_counts([p for p in verify if p.get("action")])
    return "; ".join(
        part for part in (whole, per_action and f"per-action: {per_action}") if part
    )


def _verify_scope(payload: dict) -> str:
    """What one ``verify_result`` row checked, as ``verify_failed`` names it.

    The isolate for a whole-isolate row; for a per-action row the isolate with
    its action, ``this (action hold_timer_expired)``, so a per-action FAIL is
    never shown as a bare isolate failure (controller Ruling 28).
    """
    isolate = str(payload.get("isolate") or "")
    action = payload.get("action")
    if not action:
        return isolate
    return f"{isolate} (action {action})" if isolate else f"action {action}"


def run_fields(home: str, workflow: str, rows: list[dict]) -> dict[str, str]:
    """The closed field set one workflow run renders from.

    Every value is a string; an empty string means "nothing to say", and a
    template line whose placeholders are all empty is dropped.
    """
    def payloads(event_type: str) -> list[dict]:
        return [r.get("payload") or {} for r in rows if r.get("type") == event_type]

    ended = [p for p in payloads("workflow_ended") if p]  # an empty one hides no outcome
    verify = payloads("verify_result")
    return {
        "workflow": workflow,
        "home": home,
        "started": _stamp(rows[0].get("ts")),
        "ended": _stamp(rows[-1].get("ts")),
        "outcome": str(ended[-1].get("outcome") or "") if ended else "still active",
        "phases": " → ".join(
            _ordered_unique([str(p.get("to") or "") for p in payloads("phase_transition")])
        ),
        "dispatches": ", ".join(
            _ordered_unique(
                [
                    str(p.get("agent") or "")
                    for p in payloads("progress")
                    if p.get("kind") == "agent_dispatch_start"
                ]
            )
        ),
        "verify_summary": _verify_summary(verify),
        "verify_failed": ", ".join(
            _ordered_unique([_verify_scope(p) for p in verify if p.get("status") == "FAIL"])
        ),
        "gate_verdicts": "; ".join(
            f"{p.get('gate')} {p.get('verdict')} ({p.get('vote')})" for p in payloads("gate_verdict")
        ),
        "iut_results": "; ".join(
            f"{p.get('iut')} {p.get('verdict')}" for p in payloads("iut_result")
        ),
        "errors": str(len(payloads("error")) or ""),
        "decisions": str(len(payloads("decision")) or ""),
    }


#: Every field a template may name: the per-run set above plus the
#: session-wide set `main.py` computes. `tests/test_summary_templates.py`
#: holds every template to it (ticket 06: a template may name only what the
#: hook computes).
RUN_FIELDS = frozenset(
    run_fields("h", "w", [{"ts": ""}]).keys()
)
SESSION_FIELDS = frozenset(
    {"ivy_files", "lint_issues", "claims", "agents", "tool_metrics"}
)

_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def render_template(template: str, fields: dict[str, str]) -> str:
    """Fill ``{field}`` placeholders, dropping a line whose fields are all empty.

    A line with no placeholder is kept as written. Substitution is by regex
    rather than ``str.format`` so a literal brace in the template text cannot
    raise.
    """
    out: list[str] = []
    for line in template.splitlines():
        names = _PLACEHOLDER.findall(line)
        if names and not any(fields.get(name) for name in names):
            continue
        out.append(_PLACEHOLDER.sub(lambda m: fields.get(m.group(1), ""), line))
    rendered = "\n".join(out).strip()
    # A section left with nothing but its heading says nothing; drop it.
    if not any(line.strip() and not line.lstrip().startswith("#") for line in out):
        return ""
    return rendered
