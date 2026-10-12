"""Tests for the SessionStart precondition hook ``journaling/contract-check.py``.

Two properties, and the first is the reason ticket 25 routed the fix here.

**Exit 2 never blocked anything.** The hook's whole design rested on the
``inject-using-plugin.sh`` precedent — "SessionStart hooks do block" — and on
this runtime they do not: CLI 2.1.278 records a non-zero SessionStart hook as
``hook_non_blocking_error``, loads the plugin, and tells the model nothing. So
a broken journaling contract produced a stderr line nobody read and a session
that carried on. Every path now reports on the hook protocol and returns 0, and
these tests assert the envelope rather than the exit code, because the envelope
is the only thing that ever reached anyone.

**The header check was a substring search.** ``h not in body`` is satisfied by
the string appearing anywhere — inside a code fence, inside a sentence quoting
the header, inside this test file's own prose had it been the contract. A
contract stripped down to a paragraph that mentions its section names would
have passed. The check is now structural: a whole heading line, outside any
fenced block.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "journaling" / "contract-check.py"
INJECT = PLUGIN_ROOT / "hooks" / "scripts" / "journaling" / "contract-inject.py"
RULES_REL = ".claude/rules"
CONTRACT_REL = f"{RULES_REL}/journaling-contract.md"


def _load(path: Path, name: str):
    """Import a hyphenated hook script by path."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _module():
    return _load(SCRIPT, "ticket32_contract_check")


def _body(headers=None) -> str:
    """A minimal contract carrying every required heading, plus some prose."""
    mod = _module()
    lines = []
    for header in headers if headers is not None else mod.REQUIRED_HEADERS:
        lines.append(header)
        lines.append("")
        lines.append("Body text for this section.")
        lines.append("")
    return "\n".join(lines)


def _seed_root(tmp_path: Path, *, body: str | None = None, companions=True) -> Path:
    """Build a fake plugin root with a contract and (optionally) its companions."""
    root = tmp_path / "fake-plugin"
    rules = root / RULES_REL
    rules.mkdir(parents=True)
    if body is not None:
        (rules / "journaling-contract.md").write_text(body, encoding="utf-8")
    if companions:
        for name in _module().COMPANION_NAMES:
            (rules / name).write_text("# companion\n", encoding="utf-8")
    return root


def _run(run_hook, root: Path) -> dict:
    # A session id, as the runtime always sends: without one the outcome
    # record's "not written" WARN leads the line (hook-review ticket 44).
    return run_hook(
        SCRIPT,
        {"session_id": "contract-check-test"},
        env={"CLAUDE_PLUGIN_ROOT": str(root)},
    )


def _context(out: dict) -> str:
    return out["hookSpecificOutput"]["additionalContext"]


# --------------------------------------------------------------- the clean path


def test_the_live_plugin_tree_verifies(run_hook):
    """The contract this plugin actually ships must satisfy its own check."""
    out = _run(run_hook, PLUGIN_ROOT)
    assert "[ivy-contract] journaling contract verified" in out["systemMessage"]
    assert "2 companions present" in out["systemMessage"]
    assert "BROKEN" not in out["systemMessage"]


def test_a_synthetic_clean_root_verifies(run_hook, tmp_path):
    out = _run(run_hook, _seed_root(tmp_path, body=_body()))
    assert "journaling contract verified; 2 companions present" in out["systemMessage"]


# --------------------------------------------------------------- the broken paths
#
# ``run_hook`` asserts returncode == 0 itself, so every case below is also an
# exit-code assertion.


def test_a_missing_contract_is_reported_not_blocked(run_hook, tmp_path):
    out = _run(run_hook, _seed_root(tmp_path, body=None))
    assert out["systemMessage"].startswith(
        "[ivy-contract] BROKEN: journaling contract"
    )
    assert "missing" in out["systemMessage"]
    assert CONTRACT_REL in _context(out)


def test_an_unreadable_contract_is_reported(run_hook, tmp_path):
    if os.getuid() == 0:
        pytest.skip("root reads a 000-mode file; the permission cannot be staged")
    root = _seed_root(tmp_path, body=_body())
    contract = root / CONTRACT_REL
    contract.chmod(0o000)
    try:
        out = _run(run_hook, root)
    finally:
        contract.chmod(0o644)
    assert out["systemMessage"].startswith(
        "[ivy-contract] BROKEN: journaling contract"
    )
    assert "unreadable" in out["systemMessage"]


def test_a_missing_header_is_named(run_hook, tmp_path):
    mod = _module()
    kept = [h for h in mod.REQUIRED_HEADERS if not h.startswith("## 5.")]
    dropped = next(h for h in mod.REQUIRED_HEADERS if h.startswith("## 5."))
    out = _run(run_hook, _seed_root(tmp_path, body=_body(kept)))
    assert "is missing required section headers" in out["systemMessage"]
    assert dropped in out["systemMessage"]
    assert dropped in _context(out)


def test_a_header_only_inside_a_code_fence_does_not_satisfy_it(run_hook, tmp_path):
    """The substring check's exact failure: a heading quoted, not declared."""
    mod = _module()
    kept = [h for h in mod.REQUIRED_HEADERS if not h.startswith("## 5.")]
    fenced = next(h for h in mod.REQUIRED_HEADERS if h.startswith("## 5."))
    body = _body(kept) + f"\n```markdown\n{fenced}\n```\n"
    out = _run(run_hook, _seed_root(tmp_path, body=body))
    assert "is missing required section headers" in out["systemMessage"]
    assert fenced in out["systemMessage"]


def test_a_header_inside_a_sentence_does_not_satisfy_it(run_hook, tmp_path):
    mod = _module()
    kept = [h for h in mod.REQUIRED_HEADERS if not h.startswith("## 9.")]
    quoted = next(h for h in mod.REQUIRED_HEADERS if h.startswith("## 9."))
    body = _body(kept) + f"\nSee `{quoted}` for the failure modes.\n"
    out = _run(run_hook, _seed_root(tmp_path, body=body))
    assert "is missing required section headers" in out["systemMessage"]
    assert quoted in out["systemMessage"]


def test_a_heading_with_a_trailing_clause_still_satisfies_it(run_hook, tmp_path):
    """The live contract's own shape: ``## 5. Terminal-state HARD-GATE (every ops-skill)``.

    The match is whole-heading-line prefix, not equality, because three of the
    shipped headings carry a parenthetical. Equality would report the real
    contract as BROKEN on every session start, and the contract is not this
    ticket's file to edit.
    """
    mod = _module()
    body = _body([f"{h} (with a clause)" for h in mod.REQUIRED_HEADERS])
    out = _run(run_hook, _seed_root(tmp_path, body=body))
    assert "journaling contract verified" in out["systemMessage"]


def test_a_missing_companion_is_named(run_hook, tmp_path):
    mod = _module()
    root = _seed_root(tmp_path, body=_body())
    (root / RULES_REL / mod.COMPANION_NAMES[0]).unlink()
    out = _run(run_hook, root)
    assert out["systemMessage"].startswith(
        "[ivy-contract] BROKEN: journaling contract"
    )
    assert mod.COMPANION_NAMES[0] in out["systemMessage"]
    assert mod.COMPANION_NAMES[1] not in out["systemMessage"]


def test_every_broken_report_warns_that_journal_claims_are_unverified(
    run_hook, tmp_path
):
    """The consequence, stated where the reader is: dispatched specialists.

    ``contract-inject.py`` points every specialist at this file and tells it
    the Read is mandatory. When the file is broken the directive still fires,
    so the agent reports journal discipline it could not have followed.
    """
    out = _run(run_hook, _seed_root(tmp_path, body=None))
    assert "treat any journal claim they make as unverified" in _context(out)


def test_no_plugin_root_is_a_noop_not_a_break(run_hook):
    """Nothing is broken — the hook simply cannot locate anything."""
    out = run_hook(
        SCRIPT, {"session_id": "contract-check-test"}, env={"CLAUDE_PLUGIN_ROOT": ""}
    )
    assert out["systemMessage"].startswith("[ivy-noop]")
    assert "CLAUDE_PLUGIN_ROOT not set" in out["systemMessage"]


# --------------------------------------------------------------- nine-sections parity


def test_required_headers_is_a_title_plus_nine_sections():
    mod = _module()
    assert len(mod.REQUIRED_HEADERS) == 10
    assert mod.REQUIRED_HEADERS[0].startswith("# ")
    assert all(h.startswith("## ") for h in mod.REQUIRED_HEADERS[1:])


def test_the_injected_directive_says_nine_sections():
    """Asserted on the rendered directive, not on the source.

    The literal is split across two string fragments in ``contract-inject.py``
    (``"The contract has nine "`` + ``"sections ..."``), so a source grep for
    ``nine sections`` finds nothing while the model is told exactly that. The
    delivered text is what has to agree with ``REQUIRED_HEADERS``.
    """
    directive = _load(INJECT, "ticket32_contract_inject").specialist_directive()
    assert "nine sections" in directive
    assert len(_module().REQUIRED_HEADERS) - 1 == 9


def test_the_internals_companion_says_nine_sections():
    text = (PLUGIN_ROOT / RULES_REL / "journaling-internals.md").read_text()
    assert "nine sections" in text


def test_the_two_companions_are_the_ones_the_contract_delegates_to():
    mod = _module()
    assert mod.COMPANION_NAMES == (
        "journaling-writers.md",
        "journaling-internals.md",
    )
    contract = (PLUGIN_ROOT / CONTRACT_REL).read_text()
    for name in mod.COMPANION_NAMES:
        assert name in contract


# --------------------------------------------------------------- the retired precedent


def test_the_docstring_no_longer_claims_sessionstart_blocks():
    """Ticket 25: the premise the whole hook rested on was false on this runtime.

    The hook's own docstring was the load-bearing copy of that premise, and a
    future reader repairing this file would have re-derived the old design
    from it. So the measured fact is asserted to be present, and the retired
    precedent is asserted not to be cited as live support.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    assert "hook_non_blocking_error" in text
    assert "retired" in text
    # The precedent may still be QUOTED -- the plugin's convention is to keep
    # a refuted belief visible beside its refutation -- but the claims it used
    # to support must be gone.
    assert "The plugin will not load" not in text
    assert "On any failure: stderr message + exit 2" not in text


def test_no_path_returns_a_non_zero_exit(run_hook, tmp_path):
    """``run_hook`` asserts exit 0; this states the property it is asserting."""
    for root in (
        _seed_root(tmp_path / "a", body=None),
        _seed_root(tmp_path / "b", body="nothing resembling a contract"),
        _seed_root(tmp_path / "c", body=_body(), companions=False),
        _seed_root(tmp_path / "d", body=_body()),
    ):
        out = _run(run_hook, root)
        assert json.dumps(out)
