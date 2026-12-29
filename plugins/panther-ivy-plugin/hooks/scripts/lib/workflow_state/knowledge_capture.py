"""G6 candidate extraction, hashing, dedup, and per-candidate vote aggregation.

Pure library — no I/O side effects. Called from ``record/turn-end.py``, which
counts the batch at each turn end, from where the last voted one ended
(:func:`next_batch_start`), and records it as ``gate_dispatched{g6}``,
and from skills/ivy/SKILL.md Phase 1.5's G6 branch, which rebuilds the same
batch from that record's ``since_ts``/``turn_end_ts`` (hook-review ticket 33).
"""

from __future__ import annotations

import hashlib
import re

# The shared journal-timestamp reader, imported the way gate_handlers does:
# aware, `Z`-tolerant, and None -- never a raise -- for a non-timestamp.
from lib.workflow_state.owed_gates import _parse as _parse_ts
from lib.workflow_state.schema import readable_rows

_SUMMARY_MAX = 200

#: The agent whose three votes make G6's verdict.
_G6_CRITIC = "g-knowledge-critic"


def _canonical_summary(text: str) -> str:
    """Lowercase + whitespace-collapse for stable candidate_id hashing."""
    return re.sub(r"\s+", " ", text.lower()).strip()


def _extract_one(entry: dict) -> dict | None:
    """Return a candidate dict for ``entry``, or None if not candidate-eligible."""
    etype = entry.get("type")
    payload = entry["payload"]
    if not payload:  # nothing to learn from
        return None

    if etype == "progress" and payload.get("kind") == "fix_attempt":
        summary = (
            payload.get("text")
            or f"fix_attempt key={payload.get('key')} attempt={payload.get('attempt')}"
        )
        evidence = [str(payload["key"])] if payload.get("key") else []
    elif etype == "progress" and payload.get("kind") == "candidate_learning":
        # What a Knowledge Gate recorded. A `decision` row is never a
        # candidate: it points at a determination, and its gist is not a
        # learning.
        summary = payload.get("summary", "")
        evidence = []
    elif etype == "error":
        # A finding is what a tool that worked reported: a key/value tool about
        # the spec (a gate check that did not pass, an error diagnostic), or
        # an IUT run that did not test the implementation. A refused argument
        # carries the marker too: only the call was wrong. It is not a failure
        # to learn from. The marker decides it, never the tool or the pattern.
        if payload.get("finding") is True:
            return None
        # Nor is a malformed reply of G6's own critic: it is written during the
        # vote, so after the batch it judged and inside the next window.
        if payload.get("pattern") == "return_shape_violation" and payload.get("agent") == _G6_CRITIC:
            return None
        summary = payload.get("pattern", "")
        # Evidence requires BOTH `file` and `line` per the journaling-contract.md `error` schema.
        # If only one is set, the source event is malformed and we conservatively drop evidence
        # rather than emit a partial cite that would mislead downstream G6 critics.
        file_, line_ = payload.get("file"), payload.get("line")
        evidence = [f"{file_}:{line_}"] if file_ and line_ is not None else []
    elif (
        etype == "gate_verdict"
        and payload.get("verdict") == "unsound"
        # G6's own verdict judges the knowledge batch; it is not a learning.
        # The window opens where the voted batch ended, before the verdict, so
        # an unsound g6 verdict ("nothing worth capturing") would otherwise be
        # the next batch's one fresh candidate and re-arm G6 at every turn
        # end after it (hook-review ticket 33).
        and payload.get("gate") != "g6"
    ):
        patterns = payload.get("patterns") or ""
        if isinstance(patterns, list):
            patterns = ",".join(str(pattern) for pattern in patterns)
        summary = f"{payload.get('gate', '')} unsound: {patterns}"
        evidence = []
    else:
        return None

    return {
        "source_event_type": etype,
        "source_event_ts": entry["ts"],
        # A damaged row can hold another type there: its value is offered as text.
        "summary": str(summary or "")[:_SUMMARY_MAX],
        "evidence_paths": evidence,
    }


def next_batch_start(journal: list[dict]) -> str:
    """Where the next G6 batch starts: where the last batch put to a vote ended.

    A batch ends at its record's ``turn_end_ts`` and is voted on later, so a row
    written in between was in no batch yet. A verdict that ``supersedes`` another
    closes the same vote again with a late reply and starts nothing.

    Args:
        journal: List of journal event dicts, oldest first. A row that is not
            a mapping, or whose payload is not one, is passed over.

    Returns:
        The latest end among the voted batches, as the ``since_ts`` of
        :func:`extract_candidates`: the ``turn_end_ts`` of the record a verdict
        names, or the verdict's own ``ts`` when it names no record or one with no
        readable end. A verdict that names a record *journal* does not hold bounds
        nothing. When rotation moved the record out, every row still there was
        appended after it. An id written wrong by hand, or that of another gate's
        row, is treated the same way, and rows already voted on can then be
        offered again. Empty when nothing bounds the batch.
    """
    records: dict[str | None, object] = {None: None}
    verdicts = []
    for entry in readable_rows(journal):
        payload = entry["payload"]
        if payload.get("gate") != "g6":
            continue
        if entry.get("type") == "gate_dispatched" and isinstance(entry.get("event_id"), str):
            records[entry["event_id"]] = payload.get("turn_end_ts")
        elif entry.get("type") == "gate_verdict" and not payload.get("supersedes"):
            answered = payload.get("dispatch_event_id")
            verdicts.append((entry.get("ts"), answered if isinstance(answered, str) else None))
    ends = [
        records[answered] if _parse_ts(records[answered]) else voted_at
        for voted_at, answered in verdicts
        if answered in records
    ]
    return max((end for end in ends if _parse_ts(end)), key=_parse_ts, default="")


def extract_candidates(
    journal: list[dict],
    since_ts: str,
    until_ts: str,
) -> list[dict]:
    """Extract G6 candidate records from journal events in [since_ts, until_ts].

    Bounds and row timestamps are compared as instants, never as strings:
    string order gets ``Z`` against ``+00:00``, differing fraction widths and
    other offsets wrong (hook-review ticket 44).

    Args:
        journal: List of journal event dicts, each with ``ts``, ``type``,
            and ``payload``. A row that is not a mapping, or whose
            payload is not one, is passed over.
        since_ts: ISO timestamp lower bound (inclusive); empty means the
            window start.
        until_ts: ISO timestamp upper bound (inclusive).

    Returns:
        List of candidate dicts with keys ``source_event_type``,
        ``source_event_ts``, ``summary``, and ``evidence_paths``. Empty when
        a bound is not a timestamp (``until_ts`` is required): nothing can be
        placed in such a window. A row whose ``ts`` is not a timestamp cannot
        be placed either and is skipped, the direction ``owed_gates`` takes.
        An unsound ``gate_verdict`` that supersedes another unsound one of
        *journal* is the same vote closed again, not a second candidate.
    """
    since = _parse_ts(since_ts) if since_ts else None
    until = _parse_ts(until_ts)
    if until is None or (since_ts and since is None):
        return []
    rows = readable_rows(journal)
    unsound = {
        entry.get("event_id")
        for entry in rows
        if entry.get("type") == "gate_verdict"
        and entry["payload"].get("verdict") == "unsound"
        and isinstance(entry.get("event_id"), str)
    }
    out = []
    for entry in rows:
        ts = _parse_ts(entry.get("ts"))
        if ts is None or ts > until or (since is not None and ts < since):
            continue
        cand = _extract_one(entry)
        if cand is None:
            continue
        # The row it names may stand before this window: it belongs to an earlier one.
        earlier = entry["payload"].get("supersedes")
        if isinstance(earlier, str) and earlier in unsound:
            continue
        out.append(cand)
    return out


def compute_candidate_id(candidate: dict) -> str:
    """Stable 12-char SHA-256 prefix over (type, canonical_summary, sorted(evidence)).

    ``source_event_ts`` is intentionally NOT included so near-identical candidates
    from different sessions hash identically and dedup correctly.

    Args:
        candidate: Candidate dict with ``source_event_type``, ``summary``,
            and ``evidence_paths`` keys.

    Returns:
        12-character lowercase hex string.
    """
    canonical = _canonical_summary(candidate.get("summary", ""))
    evidence = sorted(candidate.get("evidence_paths", []))
    ev_part = "|".join(evidence)
    body = f"{candidate.get('source_event_type', '')}|{canonical}|{ev_part}"
    # A damaged row's text can hold a lone surrogate, which UTF-8 cannot carry.
    return hashlib.sha256(body.encode("utf-8", "replace")).hexdigest()[:12]


def apply_dedup(candidates: list[dict], journal: list[dict]) -> list[dict]:
    """Drop candidates already captured in a prior ``knowledge_captured`` event.

    Args:
        candidates: List of candidate dicts produced by ``extract_candidates``.
        journal: Full journal event list to scan for prior
            ``knowledge_captured`` entries. A row that is not a mapping, or
            whose payload is not one, is passed over.

    Returns:
        Subset of ``candidates`` whose computed IDs have not been captured before.
    """
    # A list, not a set: the id a damaged row holds may not be hashable.
    seen = [
        entry["payload"].get("candidate_id")
        for entry in readable_rows(journal)
        if entry.get("type") == "knowledge_captured"
    ]
    return [c for c in candidates if compute_candidate_id(c) not in seen]


def aggregate_per_candidate_votes(
    votes_by_candidate: dict[str, list[str]],
) -> dict[str, str]:
    """Aggregate three KEEP/DROP/DEFER votes per candidate into a single verdict.

    Rules:
        - >=2 KEEP  -> KEEP
        - >=2 DROP  -> DROP
        - >=2 DEFER -> DEFER
        - 1-1-1 split -> DEFER (per design F-C5: asymmetric-vote convention).

    Args:
        votes_by_candidate: Mapping from candidate_id (str) to a list of
            exactly 3 vote strings, each one of ``KEEP``, ``DROP``, or ``DEFER``.

    Returns:
        Mapping from candidate_id to the aggregated verdict string.

    Raises:
        ValueError: If any candidate's vote list does not contain exactly 3 entries.
    """
    out = {}
    for cand_id, votes in votes_by_candidate.items():
        if len(votes) != 3:
            raise ValueError(
                f"candidate {cand_id} has {len(votes)} votes; expected exactly 3"
            )
        counts = {v: votes.count(v) for v in ("KEEP", "DROP", "DEFER")}
        winners = [v for v, c in counts.items() if c >= 2]
        out[cand_id] = winners[0] if winners else "DEFER"
    return out
