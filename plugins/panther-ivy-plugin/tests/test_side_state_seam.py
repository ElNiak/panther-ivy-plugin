"""Only lib/side_state touches either per-session root.

The allowlist below names the files still carrying the old idiom. Each
migration commit removes its file(s); the list must be empty when the
migration is done, and the test then fails on any new offender forever
after.
"""

import pathlib
import re

import pytest

pytestmark = pytest.mark.unit

HOOKS_DIR = pathlib.Path(__file__).parents[1] / "hooks" / "scripts"
SCRIPTS_DIR = pathlib.Path(__file__).parents[1] / "scripts"

_OWNER = "lib/side_state/"
_DEFINITION_SITES = frozenset({"lib/hook_utils/workspace.py"})  # defines resolve_log_dir

# Empty since Task 15 migrated the last four files. Both tests below still
# hold over an empty set, and their meanings diverge: the first now says
# "no file outside lib/side_state carries the idiom", which is the permanent
# guard; the second says "nothing is waiting", which is trivially true and
# stays as the tripwire against an entry being added back without a task.
_NOT_YET_MIGRATED: frozenset[str] = frozenset()

# Anchored with \b so a PRIVATE helper of the same name does not count as the
# shared one. record/askuserquestion.py once defined its own
# _resolve_log_dir(ctx) returning <protocol_dir>/.panther-ivy -- a different
# root, with no slot behind it. Unanchored, it matched, and the allowlist
# would have carried an entry that could never be retired. That helper is
# gone: the hook asks the side-state handle for the Session folder. The
# anchor stays for the next private helper of that name.
# `\b` does not match between "_" and "r" (both word characters), so the
# anchor excludes "_resolve_log_dir(" and still catches the real call.
_PATTERNS = {
    "gettempdir": re.compile(r"\bgettempdir\("),
    "claude-ivy": re.compile(r"claude-ivy"),
    "resolve_log_dir(": re.compile(r"\bresolve_log_dir\("),
    "resolve_sessions_dir(": re.compile(r"\bresolve_sessions_dir\("),
    "Slot(": re.compile(r"\bSlot\("),
}


def _offences(base: pathlib.Path) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in sorted(base.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = str(path.relative_to(base))
        if rel.startswith(_OWNER) or rel in _DEFINITION_SITES:
            continue
        text = path.read_text(encoding="utf-8")
        hits = [name for name, rx in _PATTERNS.items() if rx.search(text)]
        if hits:
            found[rel] = hits
    return found


def test_only_side_state_touches_the_roots():
    offences = _offences(HOOKS_DIR)
    unexpected = {k: v for k, v in offences.items() if k not in _NOT_YET_MIGRATED}
    assert unexpected == {}, f"new side-state idiom outside lib/side_state: {unexpected}"


def test_allowlist_names_only_files_that_still_offend():
    offences = _offences(HOOKS_DIR)
    stale = sorted(f for f in _NOT_YET_MIGRATED if f not in offences)
    assert stale == [], f"migrated; remove from _NOT_YET_MIGRATED: {stale}"


def test_scripts_dir_reads_the_ledger_through_side_state():
    """scripts/render-injections.py moves to path(INJECTIONS) in Task 14."""
    path = SCRIPTS_DIR / "render-injections.py"
    text = path.read_text(encoding="utf-8")
    if "resolve_log_dir(" in text:
        pytest.xfail("render-injections.py not yet migrated (Task 14)")
    assert "side_state" in text
