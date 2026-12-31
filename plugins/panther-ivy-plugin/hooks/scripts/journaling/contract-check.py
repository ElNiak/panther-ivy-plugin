#!/usr/bin/env python3
"""SessionStart hook: report whether the journaling contract is present and structurally intact.

**This hook used to exit 2 to block the plugin from loading, and that never
happened.** The design rested on a precedent -- "SessionStart hooks do block,
see ``inject-using-plugin.sh``" -- that does not hold on this runtime: CLI
2.1.278 records a non-zero SessionStart hook as ``hook_non_blocking_error``,
loads the plugin anyway, and tells the model nothing. The precedent is retired
(hook-review map #11, ticket 25). So the stderr writes reached no one, the exit
code changed nothing, and a session whose journaling contract was missing
looked exactly like a session whose contract was fine.

Every path now reports on the hook protocol and returns 0. The envelope is the
only channel that ever worked, so it is the one carrying the finding:
``systemMessage`` names the cause for the user, ``additionalContext`` gives the
model the contract path, the missing headers, the missing companions, and what
the absence means for this session's dispatches.

Failure modes reported:
  - Contract file missing.
  - Contract file unreadable (permission, IO error).
  - Contract file present but stripped of a mandatory section heading.
  - One of the two companion files the contract delegates to absent or
    unreadable.

**Headings are matched structurally, not as substrings.** ``header not in
body`` was satisfied by the text appearing anywhere at all -- inside a fenced
code block, inside a sentence quoting the heading -- so a contract reduced to a
paragraph that merely mentions its section names passed. A required entry is
now satisfied only by a real heading line outside any fence. The match is
whole-line *prefix* rather than equality because three of the shipped headings
carry a trailing clause (``## 5. Terminal-state HARD-GATE (every ops-skill)``);
equality would report the live contract as BROKEN on every session start.
"""

import os
import sys

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import emit_hook_output, emit_noop, run_hook_main


CONTRACT_REL_PATH = ".claude/rules/journaling-contract.md"

#: The two files the contract delegates its bulk to, looked for beside it.
#: Named by ``contract-inject.py``'s directive, so a specialist told to read
#: the writers companion must be able to find it.
COMPANION_NAMES = (
    "journaling-writers.md",
    "journaling-internals.md",
)

REQUIRED_HEADERS = (
    "# Journaling Contract",
    "## 1. Surface taxonomy",
    "## 2. Per-turn lifecycle",
    "## 3. Event payload schemas",
    "## 4. Idempotency, plan-mode, and concurrency",
    "## 5. Terminal-state HARD-GATE",
    "## 6. Subagent return shapes",
    "## 7. Hook output prefixes",
    "## 8. User-facing terminal-state message format",
    "## 9. Failure modes",
)

#: What a broken contract costs this session, stated where the model reads it.
#: ``contract-inject.py`` fires on every specialist dispatch regardless, so an
#: agent will report journal discipline it had no way to follow.
_UNVERIFIED_SENTENCE = (
    "Specialist agents dispatched this session receive a journaling directive "
    "that points at this file; treat any journal claim they make as unverified "
    "until it is repaired."
)


def _heading_lines(body: str) -> list[str]:
    """Every markdown heading line in ``body`` that is not inside a code fence.

    Args:
        body: The contract's full text.

    Returns:
        Each heading line, stripped, in document order.
    """
    headings: list[str] = []
    fence = ""
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith("```") or line.startswith("~~~"):
            marker = line[:3]
            if not fence:
                fence = marker
            elif marker == fence:
                fence = ""
            continue
        if fence:
            continue
        if line.startswith("#"):
            headings.append(line)
    return headings


def _missing_headers(body: str) -> list[str]:
    """Which required headings ``body`` does not declare.

    A required entry is satisfied by a heading line equal to it, or by one
    that extends it with a trailing clause after a space -- never by the text
    appearing inside a fence, inside a sentence, or anywhere else.

    Args:
        body: The contract's full text.

    Returns:
        The unsatisfied entries, in ``REQUIRED_HEADERS`` order.
    """
    headings = _heading_lines(body)
    return [
        required
        for required in REQUIRED_HEADERS
        if not any(
            heading == required or heading.startswith(required + " ")
            for heading in headings
        )
    ]


def _missing_companions(contract_path: str) -> list[str]:
    """Which of the contract's companions are absent or unreadable beside it.

    Args:
        contract_path: Absolute path to the contract file.

    Returns:
        The companion file names that could not be opened for reading.
    """
    directory = os.path.dirname(contract_path)
    missing: list[str] = []
    for name in COMPANION_NAMES:
        try:
            with open(os.path.join(directory, name), "r", encoding="utf-8") as fh:
                fh.read(1)
        except OSError:
            missing.append(name)
    return missing


def _report_broken(
    cause: str,
    contract_path: str,
    missing_headers: list[str],
    missing_companions: list[str],
) -> int:
    """Emit the one BROKEN envelope every failure path shares.

    Args:
        cause: The clause completing ``"journaling contract "`` in the user's
            line -- e.g. ``"is missing"``.
        contract_path: Absolute path the check looked at.
        missing_headers: Unsatisfied required headings, possibly empty.
        missing_companions: Absent or unreadable companions, possibly empty.

    Returns:
        Always 0: exit codes do not block on this runtime, and a hook that
        reports is strictly better than one that fails silently.
    """
    emit_hook_output(
        "SessionStart",
        system_message="[ivy-contract] BROKEN: journaling contract " + cause,
        additional_context="\n".join(
            [
                f"Journaling contract: {contract_path}",
                "Missing required section headers: "
                + (", ".join(missing_headers) if missing_headers else "none"),
                "Missing or unreadable companions: "
                + (", ".join(missing_companions) if missing_companions else "none"),
                _UNVERIFIED_SENTENCE,
            ]
        ),
    )
    return 0


def main() -> int:
    """Check the contract and its companions, and report whatever is wrong.

    Returns:
        Always 0.
    """
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT", "").strip()
    if not plugin_root:
        emit_noop("SessionStart", "CLAUDE_PLUGIN_ROOT not set")
        return 0

    contract_path = os.path.join(plugin_root, CONTRACT_REL_PATH)
    missing_companions = _missing_companions(contract_path)

    if not os.path.isfile(contract_path):
        return _report_broken(
            f"is missing at {contract_path}",
            contract_path,
            list(REQUIRED_HEADERS),
            missing_companions,
        )

    try:
        with open(contract_path, "r", encoding="utf-8") as fh:
            body = fh.read()
    except OSError as exc:
        return _report_broken(
            f"is unreadable at {contract_path}: {exc.strerror or exc}",
            contract_path,
            list(REQUIRED_HEADERS),
            missing_companions,
        )

    missing_headers = _missing_headers(body)
    if missing_headers:
        return _report_broken(
            "is missing required section headers: " + ", ".join(missing_headers),
            contract_path,
            missing_headers,
            missing_companions,
        )

    if missing_companions:
        return _report_broken(
            "is missing companion file(s): " + ", ".join(missing_companions),
            contract_path,
            [],
            missing_companions,
        )

    emit_hook_output(
        "SessionStart",
        system_message=(
            "[ivy-contract] journaling contract verified; "
            f"{len(COMPANION_NAMES)} companions present"
        ),
    )
    return 0


if __name__ == "__main__":
    run_hook_main("SessionStart", main)
