#!/usr/bin/env python3
"""Parser for ivy-lsp tool results as a PostToolUse hook actually receives them.

Two shapes arrive, and both reduce to the same :class:`RenderedResult`:

* **The result dict as JSON text** -- the shape on the wire. ivy-lsp renders
  every result to markdown with ``formatters/*`` but also attaches the raw
  dict as ``structuredContent`` (``ivy_lsp/mcp/tools/__init__.py:627-634``),
  and Claude Code (2.1.260 through 2.1.263, observed 2026-09-07) prefers
  that field: the model and the hooks get ``JSON.stringify(dict)`` and the
  text blocks are dropped. :func:`_from_structured` reads the dict's
  ``outcome`` block -- the contract vendored as ``lib/outcome_contract.py``,
  which the server derives from what it actually evaluated -- and falls back
  to the old ``success`` derivation only for a server that sends none.
* **The rendered markdown** -- what the formatters produce, and what a
  server without ``structuredContent`` would deliver. Every markdown branch
  below mirrors one formatter primitive or call site:

* ``## Verification: PASS|FAIL|VACUOUS|INCOMPLETE|ERROR`` /
  ``## Compilation: SUCCESS|FAIL`` --
  ``formatters/verification.py::_format_ivy_verify`` / ``_format_ivy_compile``.
  ``NOT_RUN`` is the word the verify formatter wrote for a timed-out run
  before the contract; it still parses, for payloads captured back then.
* ``**Key**: value`` -- ``formatters/primitives.py::_kv``.
* ``### Failed Checks (n/total)`` then ``**<isolate>** / <ctx>:`` --
  ``_format_ivy_verify``'s ``check_results`` branch.
* ``### Error Summary`` -- ``formatters/primitives.py::_section``.
* ``**Error** -- msg`` (no heading) -- ``formatters/__init__.py::format_error``.
* a ```` ```json ```` fence -- ``formatters/__init__.py::_format_generic``,
  the only path back to a structured dict.
* the ``*Truncated at N chars...*`` trailer --
  ``ivy_lsp/mcp/tools/__init__.py::_truncate_if_needed``.

Stdlib only, by design: the plugin's hooks must work on a machine where
ivy-lsp is not importable. ``tests/test_rendered_result_roundtrip.py`` is
what pins these patterns to the server's real output.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal


# `_kv` writes at column 0. The blockquote banner packs several pairs onto one
# line, so anchoring here deliberately keeps it out of `kv`.
_KV_RE = re.compile(r"^\*\*(?P<key>[^*]+)\*\*:\s*(?P<value>.*)$", re.MULTILINE)

_FAILED_CHECKS_RE = re.compile(
    r"^###\s+Failed Checks\s*\((?P<failed>\d+)/(?P<total>\d+)\)\s*$", re.MULTILINE
)

_ISOLATE_RE = re.compile(r"^\*\*(?P<isolate>.+?)\*\*\s+/\s+.*:$")

_ERROR_RE = re.compile(r"^\*\*Error\*\*\s+--\s+(?P<message>.*)$", re.MULTILINE)

_JSON_FENCE_RE = re.compile(r"^```json\n(?P<body>.*?)\n```$", re.MULTILINE | re.DOTALL)

_TRUNCATION_RE = re.compile(r"\n\n---\n\*Truncated at \d+ chars\..*?\*\s*$", re.DOTALL)

_HEADING_KIND_TO_TOOL = {"Verification": "ivy_verify", "Compilation": "ivy_compile"}

#: The outcome contract's two per-action modes (map #9's 33 rulings 2 and 5).
#: ``action``: one action's check, ``subject`` the action. ``action_fan_out``:
#: every public action of an isolate, folded, ``subject`` the isolate. Neither
#: is ever a whole-isolate verdict (Engine Landing 67 R9).
ACTION_MODE = "action"
ACTION_FAN_OUT_MODE = "action_fan_out"

#: The prefix the contract's ``label_action_scoped`` puts on every per-action
#: detail -- ``action X of isolate I: ...``, ``action X of isolate I preserves
#: ...``, or the bare ``action X of isolate I`` -- and the only place the
#: isolate survives, since ``subject`` holds the action. Names are confined to
#: ``[a-zA-Z0-9_.]`` by the engine's validator.
_ACTION_PREFIX_RE = re.compile(
    r"^action (?P<action>[A-Za-z0-9_.]+) of isolate (?P<isolate>[A-Za-z0-9_.]+)"
    r"(?=: | preserves |$)"
)

#: Said in place of the engine's caveat when a per-action PASS arrives without
#: its detail: the verdict line must never let a per-action PASS read as the
#: isolate's (Engine Landing 67 R9).
PER_ACTION_CAVEAT = (
    "a per-action check is not an isolate verdict: initialization and "
    "properties were not checked."
)

Outcome = Literal["passed", "failed", "vacuous", "incomplete", "error", "unknown"]

# One status, one token. `_format_ivy_compile` writes SUCCESS where
# `_format_ivy_verify` writes PASS and both mean the same thing; the four
# below them are the outcome contract's (`lib/outcome_contract.py`). Legacy
# `NOT_RUN` keeps landing on `unknown`, which is where it landed before.
_STATUS_OUTCOMES: dict[str, Outcome] = {
    "PASS": "passed",
    "SUCCESS": "passed",
    "FAIL": "failed",
    "VACUOUS": "vacuous",
    "INCOMPLETE": "incomplete",
    "ERROR": "error",
    "NOT_RUN": "unknown",
}


def _alternation(words: Iterable[str]) -> str:
    """``words`` as one regex alternation, each matched literally, longest
    first so that no word is cut short by a shorter one it begins with.
    """
    return "|".join(
        re.escape(word) for word in sorted(words, key=lambda w: (-len(w), w))
    )


# `NOT_RUN` is legacy. The server says `INCOMPLETE` since the outcome contract
# landed, but payloads captured before it still have to parse.
# Both alternations are built from the two tables above, so a heading kind or
# a status added to its table parses with no second edit here.
_HEADING_RE = re.compile(
    rf"^##\s+(?P<kind>{_alternation(_HEADING_KIND_TO_TOOL)}):\s*"
    rf"(?P<status>{_alternation(_STATUS_OUTCOMES)})\s*$",
    re.MULTILINE,
)

#: The closed vocabulary :meth:`RenderedResult.outcome` returns. Published so
#: a consumer can assert it handles every member: a renderer or a gate that
#: branches on two of these mishandles the other four in silence, and
#: `record/workflow-error.py` indexes a dict with the result.
OUTCOME_TOKENS: frozenset[str] = frozenset(_STATUS_OUTCOMES.values())

#: One display word per token, for the hooks that show an outcome to a reader:
#: `record/workflow-error.py`'s G4 status hint and `render/tool-result.py`'s
#: verdict line. Single-sourced deliberately -- a second hand-maintained copy
#: of these six is how the hint dict came to raise KeyError on the first
#: timed-out verify, and re-spelling them per consumer is the same drift the
#: contract exists to end.
OUTCOME_LABELS: dict[Outcome, str] = {
    "passed": "PASS",
    "failed": "FAIL",
    "vacuous": "VACUOUS",
    "incomplete": "INCOMPLETE",
    "error": "ERROR",
    "unknown": "UNKNOWN",
}

# Statuses whose `detail` describes a failure. `record/workflow-error.py`
# journals an `error` event from `RenderedResult.error`, so a VACUOUS run --
# which did not fail -- must not carry one, while an INCOMPLETE run must:
# that hook recognises a timeout by matching this text.
_ERROR_BEARING_STATUSES = frozenset({"FAIL", "ERROR", "INCOMPLETE"})


@dataclass(frozen=True)
class RenderedResult:
    """One parsed ivy-lsp markdown tool result.

    Attributes:
        tool: ``"ivy_verify"`` / ``"ivy_compile"`` when the text carries the
            matching ``##`` heading, else ``None``. ``None`` is the normal
            case for an error render and for any tool without a dedicated
            heading.
        status: The contract's ``"PASS"``, ``"FAIL"``, ``"VACUOUS"``,
            ``"INCOMPLETE"`` or ``"ERROR"`` -- from the result dict's
            ``outcome`` block on the JSON path, or from the ``##`` heading
            on the markdown one -- plus ``"SUCCESS"``, which is the word
            ``ivy_compile``'s formatter writes for a pass. ``None`` when the
            result carries no verdict at all. Legacy ``"NOT_RUN"`` still
            parses: it is what the markdown formatter wrote for a timed-out
            run before ``INCOMPLETE`` replaced it.
        reason: The contract's closed-taxonomy word for *why* the status is
            what it is -- ``"timeout"``, ``"empty_scope"``, ... None on the
            markdown path, whose heading carries the status alone.
        detail: The contract's human-readable sentence for the status.
            Filled for every status, unlike ``error``, which is filled only
            for the three whose detail describes a failure: a VACUOUS run
            has a detail worth showing and no failure to journal.
        mode: The contract's ``outcome.mode`` -- ``"fan_out"``,
            ``"action"`` or ``"action_fan_out"`` -- or None for a
            whole-file or whole-isolate run, and always None on the markdown
            path. A per-action mode is never a whole-isolate word
            (:func:`scope_phrase`).
        kv: Every column-0 ``**Key**: value`` line, keyed without the
            asterisks, value stripped of surrounding backticks. On the JSON
            path a per-action result's ``outcome.subject`` is its ``Action``,
            with the ``Isolate`` read from the detail's prefix when it can be.
        failed_isolates: Isolates named under ``### Failed Checks``, in
            document order, deduplicated.
        failed_count: The ``n`` of ``### Failed Checks (n/total)``.
        total_count: The ``total`` of the same heading.
        error: Message of a ``**Error** -- msg`` render (first line only).
        error_summary: Body of the ``### Error Summary`` section.
        fenced_json: First ```` ```json ```` fence that parses to a dict.
        truncated: Whether the server's truncation trailer was present.
    """

    tool: str | None = None
    status: str | None = None
    reason: str | None = None
    detail: str | None = None
    mode: str | None = None
    kv: dict[str, str] = field(default_factory=dict)
    failed_isolates: tuple[str, ...] = ()
    failed_count: int | None = None
    total_count: int | None = None
    error: str | None = None
    error_summary: str | None = None
    fenced_json: dict | None = None
    truncated: bool = False

    def outcome(self) -> Outcome:
        """Classify the result. The one verdict rule every consumer shares.

        The status decides, when there is one, because the server derived it
        from the evidence it actually had. Only when the result carries no
        status does the error message decide -- an error envelope, one
        carrying a ``message`` with no per-tool shape, still renders through
        ``format_error`` and has no heading to read.

        Four of the six tokens are *not* verdicts about the model, and
        collapsing them onto ``failed`` is what this vocabulary exists to
        stop: a timed-out run, a vacuous one whose requested isolate was
        never evaluated, and a tool that broke before it could look have each
        produced nothing to pass or fail.

        Returns:
            One member of :data:`OUTCOME_TOKENS`: ``"passed"`` for
            ``PASS``/``SUCCESS``, ``"failed"`` for ``FAIL`` or for an error
            render with no status, ``"vacuous"``, ``"incomplete"`` and
            ``"error"`` for the contract statuses of the same name, and
            ``"unknown"`` when the result reports no verdict at all.
        """
        mapped = _STATUS_OUTCOMES.get(self.status or "")
        if mapped is not None:
            return mapped
        if self.error is not None:
            return "failed"
        return "unknown"


def _strip_backticks(value: str) -> str:
    """Remove one pair of surrounding backticks from a kv value."""
    value = value.strip()
    if len(value) >= 2 and value.startswith("`") and value.endswith("`"):
        return value[1:-1]
    return value


def _section_body(text: str, title: str) -> str | None:
    """Return the lines under ``### <title>`` up to the next heading."""
    marker = re.compile(rf"^###\s+{re.escape(title)}\s*$", re.MULTILINE)
    match = marker.search(text)
    if match is None:
        return None
    body: list[str] = []
    for line in text[match.end() :].splitlines():
        if line.startswith("###") or line.startswith("## "):
            break
        body.append(line)
    return "\n".join(body).strip() or None


def _failed_isolates(text: str, start: int) -> tuple[str, ...]:
    """Collect isolate names from the Failed Checks section starting at ``start``."""
    isolates: list[str] = []
    for line in text[start:].splitlines():
        if line.startswith("###") or line.startswith("## "):
            break
        match = _ISOLATE_RE.match(line)
        if match is not None:
            isolate = match.group("isolate")
            if isolate not in isolates:
                isolates.append(isolate)
    return tuple(isolates)


def _first_json_object(text: str) -> dict | None:
    """Return the first ```` ```json ```` fence that parses to a dict."""
    for match in _JSON_FENCE_RE.finditer(text):
        try:
            parsed = json.loads(match.group("body"))
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _structured_object(text: str) -> dict | None:
    """Return the result dict when ``text`` is one JSON object, else None."""
    stripped = text.strip()
    if not stripped.startswith("{"):
        return None
    try:
        parsed = json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _single_checked_subject(contract: object) -> str | None:
    """The one isolate an outcome's ``checks`` evidence says was evaluated.

    Args:
        contract: The result's ``outcome`` block, or anything else.

    Returns:
        The name when ``evidence.kind`` is ``checks`` and ``evidence.subjects``
        holds exactly one non-empty string; None otherwise -- several isolates,
        none, or evidence of another kind.
    """
    evidence = contract.get("evidence") if isinstance(contract, dict) else None
    if not isinstance(evidence, dict) or evidence.get("kind") != "checks":
        return None
    subjects = evidence.get("subjects")
    if not isinstance(subjects, list) or len(subjects) != 1:
        return None
    name = subjects[0]
    return name if isinstance(name, str) and name else None


def _from_structured(data: dict, tool: str | None) -> RenderedResult:
    """Read a result dict, preferring the outcome the server computed.

    The ``outcome`` block is authoritative when present: the server built it
    from what the run actually evaluated, which is knowledge this side does
    not have. Only a server that predates the contract sends none, and for
    that case the old derivation stands -- ``_format_result`` routes a falsy
    ``success`` to ``format_error`` (whose message is ``message``, else
    ``error``, else ``Unknown error``) and everything else to the per-tool
    heading, PASS/SUCCESS on a truthy ``success``. That derivation is why a
    timed-out run reported as a failure: ``success`` is false for a run that
    never happened, and ``timed_out`` was read nowhere in this repo.

    ``error`` is filled only for the statuses whose ``detail`` describes a
    failure, because ``record/workflow-error.py`` turns it into a journal
    entry. The dict also carries what the markdown lost on the error route:
    ``error_summary`` and the ``check_results`` groups.

    Args:
        data: The parsed ``structuredContent`` dict.
        tool: Bare tool name from the hook's ``tool_name``, when the caller
            knows it; inferred from ``check_results`` otherwise.
    """
    check_results = data.get("check_results")
    if tool is None and isinstance(check_results, dict):
        tool = "ivy_verify"

    status: str | None = None
    reason: str | None = None
    detail: str | None = None
    error: str | None = None
    contract = data.get("outcome")
    contract_status = contract.get("status") if isinstance(contract, dict) else None
    if contract_status:
        # The server derived this once, from the evidence it had. Do not
        # re-derive it here: a local `success -> FAIL` rule is exactly what
        # made a timed-out run report as a failure on the only path Claude
        # Code reads.
        status = contract_status
        reason = contract.get("reason") or None
        detail = contract.get("detail") or None
        if contract_status in _ERROR_BEARING_STATUSES:
            error = (
                detail
                or data.get("message")
                or data.get("error")
                or data.get("error_summary")
                or None
            )
    elif "success" in data:
        if data["success"]:
            status = "SUCCESS" if tool == "ivy_compile" else "PASS"
        else:
            status = "FAIL"
            error = (
                data.get("message")
                or data.get("error")
                or data.get("error_summary")
                or "Unknown error"
            )

    kv: dict[str, str] = {}
    duration = data.get("duration_seconds")
    if isinstance(duration, (int, float)) and not isinstance(duration, bool):
        kv["Duration"] = f"{duration:.2f}s"
    # Each pair mirrors one `_kv` line a formatter writes at column 0, so the
    # JSON path yields the same digest the markdown path did. Without `file`
    # and `protocol` a real ivy_diagnostics or ivy_quality result rendered no
    # key/value pairs at all on the wire and `render/tool-result.py` no-opped,
    # while the same result still digested fine as markdown (measured
    # 2026-09-07). `**Found**` has no pair here on purpose: it is prose the
    # formatter computes from the counts, not a field of the dict.
    for key, label in (
        ("isolate", "Isolate"),
        ("target", "Target"),
        ("file", "File"),
        ("protocol", "Protocol"),
        # ivy_iut_test names what ran and what it ran against; without these
        # its verdict line could only say "unknown".
        ("test_name", "Test"),
        ("iut_name", "IUT"),
    ):
        if data.get(key):
            kv[label] = str(data[key])
    # `ivy_verify` has no top-level `isolate`: the contract carries the
    # requested one at `outcome.subject`, set exactly on the paths where
    # `evidence` cannot say what the caller asked about -- a timeout, or an
    # isolate that was never evaluated. Those are precisely the non-verdict
    # lines that print the name, so without this a timed-out run rendered
    # "NO VERDICT: unknown". Kept after the loop so it wins over a legacy
    # top-level key rather than being shadowed by one.
    #
    # Except under `mode: "action"`, whose subject is the ACTION (Engine Landing
    # 67 R9): rendering it as "Isolate" made a per-action PASS read as the
    # isolate's. The isolate survives only in the detail's prefix, and is taken
    # from there when the prefix names this same action.
    #
    # With no `subject` on a completed PASS or FAIL, the contract has left it
    # off on purpose: the requested isolate is then provably among
    # `evidence.subjects`, and repeating it would put one fact in two places.
    # So the isolate is the evidence's, when it names exactly one -- otherwise
    # a run that named and checked one isolate read as `*`, the journal's
    # "no single isolate". Never the call's `isolate=`: the label says what was
    # evaluated, not what was asked for. Only `checks` evidence names isolates;
    # a load failure's lists the files the loader complained about.
    mode = contract.get("mode") if isinstance(contract, dict) else None
    mode = str(mode) if mode else None
    subject = contract.get("subject") if isinstance(contract, dict) else None
    if subject and mode == ACTION_MODE:
        kv["Action"] = str(subject)
        prefix = _ACTION_PREFIX_RE.match(detail or "")
        if prefix is not None and prefix.group("action") == str(subject):
            kv["Isolate"] = prefix.group("isolate")
    elif subject:
        kv["Isolate"] = str(subject)
    else:
        evaluated_isolate = _single_checked_subject(contract)
        if evaluated_isolate:
            kv["Isolate"] = evaluated_isolate

    failed_isolates: tuple[str, ...] = ()
    failed_count: int | None = None
    total_count: int | None = None
    if isinstance(check_results, dict) and check_results.get("failed", 0) > 0:
        failed_count = int(check_results["failed"])
        total_count = int(check_results.get("total", 0))
        seen: list[str] = []
        for group in check_results.get("failed_checks", []):
            isolate = group.get("isolate") if isinstance(group, dict) else None
            if isolate and isolate not in seen:
                seen.append(isolate)
        failed_isolates = tuple(seen)

    error_summary = data.get("error_summary")
    return RenderedResult(
        tool=tool,
        status=status,
        reason=reason,
        detail=detail,
        mode=mode,
        kv=kv,
        failed_isolates=failed_isolates,
        failed_count=failed_count,
        total_count=total_count,
        error=error,
        error_summary=str(error_summary) if error_summary else None,
        fenced_json=data,
        truncated=False,
    )


def scope_phrase(result: RenderedResult, requested_isolate: str | None = None) -> str | None:
    """Name what a per-action result checked, action and isolate both.

    The one phrase the verdict line (``render/tool-result.py``) and the G4
    directive (``record/workflow-error.py``) share, so a per-action result
    reads the same on both and never as an isolate verdict (Engine Landing 67
    R9; map #9's 33 ruling 2).

    Args:
        result: A parsed ``ivy_verify`` result.
        requested_isolate: The call's ``isolate=`` argument, used when the
            detail's prefix could not be read.

    Returns:
        ``"action X of isolate I"`` for ``mode: "action"``, ``"the public
        actions of isolate I"`` for ``mode: "action_fan_out"``, or None for
        any other result -- a whole-isolate or whole-file run, an isolate
        fan-out, or the markdown path, which carries no mode. An isolate
        neither source names reads ``?``.
    """
    isolate = result.kv.get("Isolate") or requested_isolate or "?"
    if result.mode == ACTION_MODE:
        return f"action {result.kv.get('Action', '?')} of isolate {isolate}"
    if result.mode == ACTION_FAN_OUT_MODE:
        return f"the public actions of isolate {isolate}"
    return None


def structured_object(text: str) -> dict | None:
    """Decode an unwrapped tool result into the server's result dict, if it is one.

    The public face of :func:`_structured_object`, for a consumer that wants
    the dict itself rather than a :class:`RenderedResult` -- the observability
    hook records ``outcome`` and ``_context`` whole. Sharing the decoder keeps
    every reader of ``tool_response`` on one path (``tests/
    test_posttooluse_response_unwrap.py`` counts the alternatives).

    Args:
        text: The unwrapped tool result, as produced by
            :func:`lib.hook_utils.io.unwrap_tool_response`.

    Returns:
        The decoded dict, or ``None`` when the text is not a JSON object
        (rendered markdown, an error string, an empty response).
    """
    return _structured_object(text)


def parse_rendered_result(text: str, tool: str | None = None) -> RenderedResult:
    """Parse one ivy-lsp tool result, JSON dict or rendered markdown.

    Args:
        text: The unwrapped tool result, as produced by
            :func:`lib.hook_utils.io.unwrap_tool_response`.
        tool: Bare tool name (``ivy_verify``, ``ivy_compile``, ...) when the
            caller has it from ``tool_name``. Only the JSON path needs it,
            to pick the compile vocabulary; the markdown path reads the
            heading.

    Returns:
        A :class:`RenderedResult`. Fields the text does not carry stay at
        their defaults; a non-string or empty input yields an all-default
        result. Never raises.
    """
    if not isinstance(text, str) or not text:
        return RenderedResult()

    structured = _structured_object(text)
    if structured is not None:
        return _from_structured(structured, tool)

    truncated = _TRUNCATION_RE.search(text) is not None
    if truncated:
        # Strip the trailer before parsing so it cannot leak into the last
        # section's body (the summary is usually what the cut lands in).
        text = _TRUNCATION_RE.sub("", text)

    # The heading, not the caller's hint, names the tool on the markdown path:
    # only a verify/compile render carries one, and it is the render's own
    # claim about itself.
    heading_tool: str | None = None
    status: str | None = None
    # Not anchored to line 1: `format_tool_result` may prepend a `>` workspace
    # banner. First occurrence wins.
    heading = _HEADING_RE.search(text)
    if heading is not None:
        heading_tool = _HEADING_KIND_TO_TOOL[heading.group("kind")]
        status = heading.group("status")

    kv = {
        match.group("key").strip(): _strip_backticks(match.group("value"))
        for match in _KV_RE.finditer(text)
    }

    failed_isolates: tuple[str, ...] = ()
    failed_count: int | None = None
    total_count: int | None = None
    checks = _FAILED_CHECKS_RE.search(text)
    if checks is not None:
        failed_count = int(checks.group("failed"))
        total_count = int(checks.group("total"))
        failed_isolates = _failed_isolates(text, checks.end())

    error_match = _ERROR_RE.search(text)
    error = error_match.group("message").strip() if error_match is not None else None

    return RenderedResult(
        tool=heading_tool,
        status=status,
        kv=kv,
        failed_isolates=failed_isolates,
        failed_count=failed_count,
        total_count=total_count,
        error=error or None,
        error_summary=_section_body(text, "Error Summary"),
        fenced_json=_first_json_object(text),
        truncated=truncated,
    )
