"""Check a returned subagent message against its declared return contract.

`journaling-contract.md` §6 makes three return shapes canonical: a JSON object
for the six workflow specialists (§6.1), a ``VERDICT_*`` line for the three gate
critics (§6.2), and prose for the blind read-back auditor (§6.3). Nothing read
them back. The orchestrator consumes the reply as prose, so an agent that omits
``next_dispatch_hint``, invents a ``gate_status``, or returns nothing at all is
indistinguishable from one that complied, and the divergence surfaces later as
the orchestrator failing to chain a dispatch.

This docstring used to say "two return shapes" and "every one of those nine
agent files repeats the shape verbatim". Both were false, on three counts:
there are **ten** agent files, not nine (`ivy-readback-auditor.md` is the tenth
and fits neither of the two); the critic template is **advisory** rather than
repeated verbatim, and only `g-plan-critic` carries an ``## Output Format``
section at all; and `ivy-experimenter-agent` cites ``outputs/`` artifacts where
the §6.1 exemplar shows spec paths. §6 now sanctions each divergence explicitly.

The auditor's check is the odd one out and deliberately so: §6.1 and §6.2 assert
what must be *present*, while §6.3 asserts what must be **absent** -- no verdict
token, no confidence score, no ``gate_status``. The auditor renders what a
predicate literally asserts and never sees the requirement it implements, so a
verdict from it would be a judgement made without the evidence the judgement
needs. Checking only for presence would let it drift into being a fourth critic
one habitual field at a time.

This module is the read-back. It reports; it does not block. Blocking is not
available at ``SubagentStop`` in any useful sense -- the agent has already run and
its work is already done -- so the achievable guarantee is that a violation is
*visible and journalled* rather than silently absorbed, which is the difference
between a contract and a suggestion.

Deliberately tolerant about framing and strict about content: agents wrap their
JSON in prose or a fence, and rejecting that would produce noise on compliant
replies. An empty message is not a violation either -- 184 of 503 archived
SubagentStop records carry no message at all, so treating absence as failure
would fire constantly on agents that never had a contract.
"""

from __future__ import annotations

import json
import re

_SPECIALIST_KEYS = {
    "claim",
    "evidence_paths",
    "gate_status",
    "next_dispatch_hint",
    "tool_invocations",
}
_GATE_STATUS = {"SOUND", "UNSOUND", "ABSTAIN", "NOT_APPLICABLE"}
_MAX_EVIDENCE_PATHS = 6
_MAX_WORDS = 800

# THE verdict pattern. `record/return-shape.py` imports this one rather than
# keeping its own copy -- it used to define an identical regex, and a duplicated
# constant is how the two halves of a contract drift apart.
#
# Accepts BOTH separators. `VERDICT_<value>` is canonical, pinned by
# `agents/g-fidelity-critic.md:43`, contract §6.2, `tests/test_gate_tally.py` and
# `tests/test_critic_rubric_verdict_tokens.py`. The colon form is tolerated
# because the strict version failed CLOSED and SILENTLY.
#
# Measured 2026-09-11 (ticket 09, finding 4): the ten rubrics then printed
# `VERDICT: <value>`, critics copied their own rubric, and THIS regex is the one
# that missed -- `validate_critic_return` reported a violation, so
# `record/return-shape.py` never reached its tally at all. Three of six live
# fan-outs wrote no `gate_verdict`. The worst shape needed only ONE dissenting
# critic of three: the other two were recorded, `is_complete()` never saw a
# third, and nothing was written or reported.
#
# Widening also strengthens `validate_auditor_return` below, which uses this
# pattern to assert the ABSENCE of a verdict: a colon-form verdict smuggled into
# a read-back is now caught too.
VERDICT_RE = re.compile(r"\bVERDICT(?:_|:\s*)(SOUND|UNSOUND|ABSTAIN)\b")
_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)

# §6.3's forbidden-field patterns. Both are deliberately narrow: this validator
# runs on free prose about logical predicates, where a loose pattern would fire
# on the subject matter. "confidence" alone is too loose -- a rendering may
# legitimately say a hypothesis holds with no confidence expressed either way --
# so the match requires the score-like framing that turns a word into a rating.
_CONFIDENCE_RE = re.compile(
    r"\bconfidence\b\s*[:=]|\bconfidence\s+(?:score|level)\b|"
    r"\b(?:high|medium|low)\s+confidence\b",
    re.IGNORECASE,
)
# The literal key, not the words "gate status": the failure being caught is a
# §6.1 field pasted in from habit, which arrives spelled as the key.
_GATE_STATUS_RE = re.compile(r"\bgate_status\b")


def extract_json_object(text: str) -> dict | None:
    """Pull the contract object out of a reply that may also contain prose.

    Args:
        text: The agent's final message.

    Returns:
        The parsed object, or None when the reply contains no parseable JSON
        object. A fenced block wins over a bare one; among bare candidates the
        last balanced ``{...}`` that parses wins, because agents that narrate
        first and answer last are the common case.
    """
    for match in _FENCE_RE.finditer(text):
        try:
            loaded = json.loads(match.group(1))
        except ValueError:
            continue
        if isinstance(loaded, dict):
            return loaded

    best = None
    for start in (index for index, char in enumerate(text) if char == "{"):
        depth = 0
        for index in range(start, len(text)):
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        loaded = json.loads(text[start : index + 1])
                    except ValueError:
                        pass
                    else:
                        if isinstance(loaded, dict):
                            best = loaded
                    break
    return best


def validate_specialist_return(text: str) -> list[str]:
    """Check a workflow specialist's reply against contract §6.1.

    Args:
        text: The agent's final message.

    Returns:
        Human-readable violations, empty when the reply conforms. An empty or
        whitespace-only message returns no violations -- see the module
        docstring on why absence is not failure here.
    """
    if not text or not text.strip():
        return []

    obj = extract_json_object(text)
    if obj is None:
        return ["reply contains no JSON object; contract §6.1 requires one"]

    violations = []
    missing = sorted(_SPECIALIST_KEYS - set(obj))
    if missing:
        violations.append(f"missing required key(s): {', '.join(missing)}")

    extra = sorted(set(obj) - _SPECIALIST_KEYS)
    if extra:
        violations.append(f"key(s) outside the contract: {', '.join(extra)}")

    status = obj.get("gate_status")
    if "gate_status" in obj and status not in _GATE_STATUS:
        violations.append(
            f"gate_status {status!r} is not one of {sorted(_GATE_STATUS)}"
        )

    paths = obj.get("evidence_paths")
    if "evidence_paths" in obj:
        if not isinstance(paths, list):
            violations.append(
                f"evidence_paths must be a list, got {type(paths).__name__}"
            )
        elif len(paths) > _MAX_EVIDENCE_PATHS:
            violations.append(
                f"evidence_paths has {len(paths)} entries, contract caps it at "
                f"{_MAX_EVIDENCE_PATHS}"
            )

    invocations = obj.get("tool_invocations")
    # bool is an int subclass, and True would silently pass an integer check.
    if "tool_invocations" in obj and (
        isinstance(invocations, bool) or not isinstance(invocations, int)
    ):
        violations.append(
            f"tool_invocations must be an integer, got "
            f"{type(invocations).__name__}"
        )

    hint = obj.get("next_dispatch_hint")
    if "next_dispatch_hint" in obj and hint is not None and not isinstance(hint, str):
        violations.append(
            f"next_dispatch_hint must be a string or null, got "
            f"{type(hint).__name__}"
        )

    words = len(text.split())
    if words > _MAX_WORDS:
        violations.append(f"reply is {words} words, contract caps it at {_MAX_WORDS}")

    return violations


def validate_critic_return(text: str) -> list[str]:
    """Check a gate critic's reply against contract §6.2.

    Only the per-batch ``VERDICT_*`` token is checked. ``g-knowledge-critic``
    additionally emits a per-candidate KEEP/DROP/DEFER list, which is its own
    addition to the shape rather than part of the shared contract, so its
    absence is not a violation of §6.2.

    Args:
        text: The critic's final message.

    Returns:
        Human-readable violations, empty when the reply conforms.
    """
    if not text or not text.strip():
        return []
    if not VERDICT_RE.search(text):
        return [
            "reply carries no VERDICT_SOUND / VERDICT_UNSOUND / VERDICT_ABSTAIN "
            "token; contract §6.2 requires one"
        ]
    return []


def validate_auditor_return(text: str) -> list[str]:
    """Check the blind read-back auditor's reply against contract §6.3.

    The only check that asserts **absence**. §6.1 and §6.2 ask whether the
    required parts are there; §6.3 asks whether forbidden ones crept in, because
    the auditor's failure mode is not omitting a field but *adding* one. It
    renders what a predicate literally asserts while never seeing the
    requirement that predicate implements, so any judgement it offers is made
    without the evidence a judgement needs -- and a `VERDICT_*` token would also
    be tallied by ``record/return-shape.py`` as if a fourth critic had voted.

    Args:
        text: The auditor's final message.

    Returns:
        Human-readable violations, empty when the reply conforms. An empty
        message is not a violation, matching the two siblings above.
    """
    if not text or not text.strip():
        return []

    violations = []
    if VERDICT_RE.search(text):
        violations.append(
            "reply carries a VERDICT_* token; contract §6.3 forbids one -- the "
            "auditor renders, it does not judge, and a verdict here would be "
            "tallied into a gate vote it takes no part in"
        )

    if _CONFIDENCE_RE.search(text):
        violations.append(
            "reply carries a confidence score; contract §6.3 forbids one -- "
            "confidence in a rendering made without sight of the requirement "
            "invites the reader to treat it as a judgement"
        )

    if _GATE_STATUS_RE.search(text):
        violations.append(
            "reply carries a gate_status field; contract §6.3 forbids one -- "
            "that key belongs to the §6.1 specialist shape"
        )

    return violations
