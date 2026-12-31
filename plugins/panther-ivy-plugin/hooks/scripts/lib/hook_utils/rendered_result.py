#!/usr/bin/env python3
"""Parser for ivy-lsp tool results as a PostToolUse hook actually receives them.

Every ivy-tools reply is markdown that opens with its **reply header**: the
fixed block that states the outcome, the context banner, where the whole
result is kept, and the values hooks read. ivy-lsp writes it with
``format_reply_header`` and sends no ``structuredContent`` on stdio, so Claude
Code delivers the markdown to the model and to the hooks alike (observed on
Claude Code 2.1.312: a hook receives the reply as a list of text blocks, which
:func:`lib.hook_utils.io.unwrap_tool_response` joins).

The header is read with ``parse_reply_header`` from the vendored contract,
``lib/outcome_contract.py``, which is byte-identical to the engine's
``ivy_lsp/mcp/outcome.py`` (``tests/test_outcome_contract_parity.py``): the
writer and the reader are one module, so the grammar cannot drift between the
repos. It returns the header's values under the result dict's own field names,
and :func:`_from_header` maps them onto a :class:`RenderedResult`.

A reply that does not open with a header reads as no verdict at all
(``"unknown"``), never as a failure: there is no JSON fallback.

Three things are read from the body, below the header, because the header does
not carry them:

* the closing line of a reply that left part of its result out --
  ``ivy_lsp/mcp/tools/__init__.py::_cut_and_close``, written by
  ``ivy_lsp/mcp/tools/whole_result.py::closing_line``: ``Cut at N of M
  characters. `` when the body cut fired (it cuts the body only, so the
  header is always whole), then where the whole result is;
* the ``### Error Summary`` section -- ``formatters/primitives.py::_section``;
* the ``## Verification:`` / ``## Compilation:`` heading, only to name the tool
  when the caller does not.

Stdlib only, by design: the plugin's hooks must work on a machine where
ivy-lsp is not importable. The one import from outside the standard library
is the vendored contract, itself stdlib-only.
``tests/test_rendered_result_roundtrip.py`` pins this parser to the server's
real output.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from lib.outcome_contract import (
    ERROR,
    FAIL,
    INCOMPLETE,
    PASS,
    VACUOUS,
    WITNESS_NO_OBLIGATIONS,
    nothing_to_prove_clause,
    parse_reply_header,
)

#: The closing line ``whole_result.closing_line`` ends a reply with when the
#: reply left part of its result out: the ``cut`` clause only when the body
#: cut fired, then exactly one of the three places the whole result is (a
#: Session-folder file, the preserved output the header names, or why it was
#: not kept). A reason can hold periods, so it runs to the line's end.
_CLOSING_LINE_RE = re.compile(
    r"\n\n---\n\*(?P<cut>Cut at \d+ of \d+ characters\. )?"
    r"The whole result(?:: `[^`\n]*` \(\d+ bytes, JSON\)"
    r"| is the preserved output named above"
    r"| was not kept: [^\n]*?)\.\*\s*$"
)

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

#: How many names one hook line prints; the rest are counted as ``+k more``.
#: Shared by the verdict line's nothing-to-prove clause
#: (``render/tool-result.py``) and the ``ivy_manifest`` digest's stale list
#: (:func:`_manifest_pairs`), so no hook line names more than this many.
NAMES_SHOWN_PER_LINE = 3

Outcome = Literal["passed", "failed", "vacuous", "incomplete", "error", "unknown"]

# One status, one token: the outcome contract's five statuses, each read from
# the header's `**Outcome**` line. The words are the contract's own constants
# (`lib/outcome_contract.py`); a status it gains needs a row here.
_STATUS_OUTCOMES: dict[str, Outcome] = {
    PASS: "passed",
    FAIL: "failed",
    VACUOUS: "vacuous",
    INCOMPLETE: "incomplete",
    ERROR: "error",
}


def _alternation(words: Iterable[str]) -> str:
    """``words`` as one regex alternation, each matched literally, longest
    first so that no word is cut short by a shorter one it begins with.
    """
    return "|".join(
        re.escape(word) for word in sorted(words, key=lambda w: (-len(w), w))
    )


# The heading names the tool when the caller does not; its status word is the
# formatter's and is not read, because the header states the status.
_HEADING_RE = re.compile(
    rf"^##\s+(?P<kind>{_alternation(_HEADING_KIND_TO_TOOL)}):", re.MULTILINE
)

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

#: The closed vocabulary :meth:`RenderedResult.outcome` returns. Published so
#: a consumer can assert it handles every member: a renderer or a gate that
#: branches on two of these mishandles the other four in silence, and
#: `record/workflow-error.py` indexes a dict with the result.
OUTCOME_TOKENS: frozenset[str] = frozenset(OUTCOME_LABELS)

# Statuses whose `detail` describes a failure. `record/workflow-error.py`
# journals an `error` event from `RenderedResult.error`, so a VACUOUS run --
# which did not fail -- must not carry one, while an INCOMPLETE run must:
# that hook recognises a timeout by matching this text.
_ERROR_BEARING_STATUSES = frozenset({"FAIL", "ERROR", "INCOMPLETE"})

#: The ERROR reasons of a call the tool refused: a parameter or a value it does not
#: take, a path that does not exist, an action Ivy does not export. The caller corrects
#: the call, and the same call fails again.
REFUSED_CALL_REASONS = frozenset({"invalid_argument", "file_not_found", "unknown_action"})


@dataclass(frozen=True)
class RenderedResult:
    """One parsed ivy-lsp tool result.

    Attributes:
        tool: The bare tool name the caller passed, else ``"ivy_verify"`` /
            ``"ivy_compile"`` when the body carries the matching ``##``
            heading or the header names failed checks, else ``None``.
        status: The contract's ``"PASS"``, ``"FAIL"``, ``"VACUOUS"``,
            ``"INCOMPLETE"`` or ``"ERROR"``, from the header's ``**Outcome**``
            line. ``None`` when the reply opens with no header.
        reason: The contract's closed-taxonomy word for *why* the status is
            what it is -- ``"timeout"``, ``"empty_scope"``, ... -- or None.
        detail: The contract's human-readable sentence for the status.
            Filled for every status, unlike ``error``, which is filled only
            for the three whose detail describes a failure: a VACUOUS run
            has a detail worth showing and no failure to journal.
        mode: The contract's ``outcome.mode`` -- ``"fan_out"``,
            ``"action"`` or ``"action_fan_out"`` -- or None for a
            whole-file or whole-isolate run. A per-action mode is never a
            whole-isolate word (:func:`scope_phrase`).
        kv: The header's hook-read values under their display labels
            (``Isolate``, ``Action``, ``Duration``, ``Target``, ``File``,
            ``Protocol``, ``Test``, ``IUT``, ``Trusted``, ``Axioms``). A
            per-action result's ``outcome.subject`` is its ``Action``, with
            the ``Isolate`` read from the detail's prefix when it can be.
        failed_isolates: The isolates of the header's ``**Failed checks**``
            line, in order, deduplicated.
        failed_count: The failed count of the same line.
        total_count: The total of the same line.
        error: The failure's message, for the three error-bearing statuses:
            the detail, else the header's ``**Message**``, else the body's
            error summary.
        error_summary: Body of the ``### Error Summary`` section.
        header: The reply header as the vendored reader returns it: every
            value under the result dict's own field name. ``None`` when the
            reply opens with no header.
        truncated: Whether the server cut the body: its closing line carries
            the ``Cut at N of M characters.`` clause. A closing line without
            it (rows or a list left out, the body whole) is not a cut.
        no_obligations: The units Ivy found nothing to prove in, in run
            order, from the header's ``**No obligations**`` line: isolates it
            entered and saw no property, invariant or assertion in, or,
            under ``mode: "action_fan_out"``, actions.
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
    header: dict | None = None
    truncated: bool = False
    no_obligations: tuple[str, ...] = ()

    def no_obligations_clause(self, limit: int | None = None) -> str | None:
        """The contract's sentence naming the units with nothing to prove.

        The engine ends a fold's ``detail`` with this sentence naming every
        unit; the hooks build it from the same witness, through the same
        function, so a cut copy can replace the full one by exact match.

        Args:
            limit: How many names to print, the rest counted as ``+k more``;
                None prints every name.

        Returns:
            ``N isolate(s) held nothing to prove: a, b`` -- ``action(s)``
            under ``mode: "action_fan_out"`` -- or None when the result names
            no such unit.
        """
        if not self.no_obligations:
            return None
        return nothing_to_prove_clause(
            self.no_obligations, self.no_obligations_unit, limit=limit
        )

    @property
    def no_obligations_unit(self) -> str:
        """What :attr:`no_obligations` names: ``"action"`` under the per-action
        fan-out, whose witness names actions, else ``"isolate"``."""
        return "action" if self.mode == ACTION_FAN_OUT_MODE else "isolate"

    def outcome(self) -> Outcome:
        """Classify the result. The one verdict rule every consumer shares.

        The status decides, because the server derived it from the evidence
        it actually had. A reply with no header has no status and reads
        ``"unknown"``: a hook that cannot read a reply has learned nothing
        about the model, so it must not report a failure.

        Four of the six tokens are *not* verdicts about the model, and
        collapsing them onto ``failed`` is what this vocabulary exists to
        stop: a timed-out run, a vacuous one whose requested isolate was
        never evaluated, and a tool that broke before it could look have each
        produced nothing to pass or fail.

        Returns:
            One member of :data:`OUTCOME_TOKENS`: ``"passed"``, ``"failed"``,
            ``"vacuous"``, ``"incomplete"`` and ``"error"`` for the contract
            statuses, and ``"unknown"`` when the result reports no verdict.
        """
        return _STATUS_OUTCOMES.get(self.status or "", "unknown")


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


def _witness_no_obligations(contract: object) -> tuple[str, ...]:
    """The units an outcome's witness says held nothing to prove.

    Args:
        contract: The result's ``outcome`` block, or anything else.

    Returns:
        ``evidence.witness[WITNESS_NO_OBLIGATIONS]`` as a tuple when it is a
        list of strings; ``()`` otherwise -- no witness, no such key, or a
        value of another shape.
    """
    evidence = contract.get("evidence") if isinstance(contract, dict) else None
    witness = evidence.get("witness") if isinstance(evidence, dict) else None
    names = witness.get(WITNESS_NO_OBLIGATIONS) if isinstance(witness, dict) else None
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        return ()
    return tuple(names)


def _count(value: object) -> int:
    """``value`` when it is an int (never a bool), else 0."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _length(value: object) -> int:
    """``len(value)`` when it is a list, else 0."""
    return len(value) if isinstance(value, list) else 0


def _manifest_pairs(data: dict, contract: object) -> dict[str, str]:
    """Count the ``ivy_manifest`` digest's pairs from the reply and its outcome.

    Reads defensively: a missing or malformed count reads as 0 and a missing
    or malformed list as empty, so no reply shape can raise here.

    Args:
        data: The ``ivy_manifest`` reply header's values. ``results`` and
            ``reports`` arrive as their lists' lengths, written even at 0, so
            their presence still says which mode answered.
        contract: The result's ``outcome`` block, or anything else.

    Returns:
        In digest order: ``Manifests`` when the reply carries
        ``total_manifests``; ``Not valid`` and ``Not checked`` when it carries
        ``results`` (validate); ``Measured``, ``Not measured`` and ``No
        metadata`` when it carries ``reports`` (staleness), plus ``Stale`` on
        a PASS. Empty when the reply carries none of the three keys.

    """
    evidence = contract.get("evidence") if isinstance(contract, dict) else None
    evidence = evidence if isinstance(evidence, dict) else {}
    witness = evidence.get("witness")
    witness = witness if isinstance(witness, dict) else {}
    pairs: dict[str, str] = {}
    if "total_manifests" in data:
        pairs["Manifests"] = str(_count(data["total_manifests"]))
    if "results" in data:
        pairs["Not valid"] = str(_count(evidence.get("refuted")))
        pairs["Not checked"] = str(_length(evidence.get("unevaluated")))
    if "reports" in data:
        pairs["Measured"] = str(_count(evidence.get("evaluated")))
        pairs["Not measured"] = str(_length(evidence.get("unevaluated")))
        pairs["No metadata"] = str(len(_witness_no_obligations(contract)))
        if isinstance(contract, dict) and contract.get("status") == "PASS":
            stale = witness.get("stale")
            names = (
                [n for n in stale if isinstance(n, str)]
                if isinstance(stale, list)
                else []
            )
            shown = "; ".join(names[:NAMES_SHOWN_PER_LINE]) or "none"
            if len(names) > NAMES_SHOWN_PER_LINE:
                shown += f"; +{len(names) - NAMES_SHOWN_PER_LINE} more"
            pairs["Stale"] = shown
    return pairs


def _from_header(
    header: dict,
    tool: str | None,
    *,
    error_summary: str | None,
    truncated: bool,
) -> RenderedResult:
    """Map a reply header's values onto a :class:`RenderedResult`.

    The ``outcome`` block is authoritative: the server built it from what the
    run actually evaluated, which is knowledge this side does not have, and
    the header always carries one.

    ``error`` is filled only for the statuses whose ``detail`` describes a
    failure, because ``record/workflow-error.py`` turns it into a journal
    entry.

    Args:
        header: The dict ``parse_reply_header`` returned.
        tool: The bare tool name, when known.
        error_summary: The body's ``### Error Summary`` section, or None.
        truncated: Whether the body's closing line says the body was cut.
    """
    check_results = header.get("check_results")
    if tool is None and isinstance(check_results, dict):
        tool = "ivy_verify"

    contract = header.get("outcome")
    contract = contract if isinstance(contract, dict) else {}
    status = contract.get("status") or None
    reason = contract.get("reason") or None
    detail = contract.get("detail") or None
    error: str | None = None
    if status in _ERROR_BEARING_STATUSES:
        error = detail or header.get("message") or error_summary or None

    kv: dict[str, str] = {}
    duration = header.get("duration_seconds")
    if isinstance(duration, (int, float)) and not isinstance(duration, bool):
        kv["Duration"] = f"{duration:.2f}s"
    # Each pair is one hook-read value of the header, under the label the
    # verdict line and the key/value digest (`render/tool-result.py`) print.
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
        if header.get(key):
            kv[label] = str(header[key])
    # ivy_assumptions' audit names whether the generated tester can be trusted
    # and how many axioms it read. Both are kept by presence, not truthiness:
    # an untrusted audit is the one that matters and must show `Trusted=False`,
    # and an audit of no axiom shows `Axioms=0`. No other tool returns either key.
    for key, label in (("trusted", "Trusted"), ("axiom_count", "Axioms")):
        if key in header:
            kv[label] = str(header[key])
    # ivy_manifest's digest counts the manifests: how many the reply names
    # (validate, info), how many validate found not valid and could not check,
    # and how many staleness measured, could not measure and found no metadata
    # in. Each pair is kept by the presence of the reply key its mode writes,
    # so every count prints at 0 and a reply with none of those keys adds
    # nothing. The counts come from the outcome's evidence, never from
    # `all_valid`: that key is true when nothing was checked, and an ERROR or
    # a VACUOUS reply carries it. `Stale=` is printed on a PASS only, because
    # VACUOUS and ERROR carry an empty `witness.stale` too, and there it would
    # say "none" about manifests nobody measured. Its names are joined by "; "
    # because the digest's own pair separator is ", ".
    if tool == "ivy_manifest":
        kv.update(_manifest_pairs(header, contract))
    # `ivy_verify` has no top-level `isolate`: the contract carries the
    # requested one at `outcome.subject`, set exactly on the paths where
    # `evidence` cannot say what the caller asked about -- a timeout, or an
    # isolate that was never evaluated. Those are precisely the non-verdict
    # lines that print the name, so without this a timed-out run rendered
    # "NO VERDICT: unknown". Kept after the loop so it wins over a top-level
    # value rather than being shadowed by one.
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
    mode = contract.get("mode")
    mode = str(mode) if mode else None
    subject = contract.get("subject")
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
        error_summary=error_summary,
        header=header,
        truncated=truncated,
        no_obligations=_witness_no_obligations(contract),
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
        any other result -- a whole-isolate or whole-file run, or an isolate
        fan-out. An isolate neither source names reads ``?``.
    """
    isolate = result.kv.get("Isolate") or requested_isolate or "?"
    if result.mode == ACTION_MODE:
        return f"action {result.kv.get('Action', '?')} of isolate {isolate}"
    if result.mode == ACTION_FAN_OUT_MODE:
        return f"the public actions of isolate {isolate}"
    return None


def reply_header(text: str) -> dict | None:
    """Read an unwrapped tool result's reply header, for a consumer that wants its values.

    The observability hook, the journal stamper and the G1 recorder read the
    header's values under the result dict's own field names (``outcome``,
    ``record_id``, ``success``, ...) rather than through a
    :class:`RenderedResult`. Sharing this one reader keeps every reader of
    ``tool_response`` on one path (``tests/test_posttooluse_response_unwrap.py``
    counts the alternatives).

    Args:
        text: The unwrapped tool result, as produced by
            :func:`lib.hook_utils.io.unwrap_tool_response`.

    Returns:
        The header's values, as the vendored ``parse_reply_header`` returns
        them, or ``None`` when the text does not open with a reply header.
    """
    return parse_reply_header(text)


def parse_rendered_result(text: str, tool: str | None = None) -> RenderedResult:
    """Parse one ivy-lsp tool result from its reply header.

    Args:
        text: The unwrapped tool result, as produced by
            :func:`lib.hook_utils.io.unwrap_tool_response`.
        tool: Bare tool name (``ivy_verify``, ``ivy_compile``, ...) when the
            caller has it from ``tool_name``; otherwise the body's heading
            names it, when there is one.

    Returns:
        A :class:`RenderedResult`. A non-string or empty input, or a text that
        does not open with a reply header, yields an all-default result whose
        outcome is ``"unknown"``. Never raises.
    """
    if not isinstance(text, str) or not text:
        return RenderedResult()
    header = parse_reply_header(text)
    if header is None:
        return RenderedResult()

    closing = _CLOSING_LINE_RE.search(text)
    truncated = closing is not None and closing.group("cut") is not None
    if closing is not None:
        # Strip the closing line before reading the body, whichever variant it
        # is, so it cannot leak into the last section's body (the summary is
        # usually what the cut lands in).
        text = text[: closing.start()]
    if tool is None:
        heading = _HEADING_RE.search(text)
        if heading is not None:
            tool = _HEADING_KIND_TO_TOOL[heading.group("kind")]
    return _from_header(
        header,
        tool,
        error_summary=_section_body(text, "Error Summary"),
        truncated=truncated,
    )
