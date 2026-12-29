"""A statusline write result the hook never reads is said, at its first run.

Statusline Repair map, ticket 39, from ticket 30's rulings (user): every
``lib/statusline_cache`` write returns a :class:`WriteOutcome`, and ticket 12's
rule is that the hook's line says what that result says. Nothing checked it
per site. Now the library notes each result a verb of its handle returns, and the
emit layer reports one the hook never read:

- **What counts as read** (ruling 4): ``written``, ``reason`` or
  ``rebuild_clause``; a result that rebuilt a cache file must also have its
  ``rebuild_clause`` read.
- **Where it is said** (ruling 5): at the hook's one emit, as
  ``WARN: <sections> write result unread …`` on its line. A write made after
  the emit, or by a hook that never emits, rides the outcome record's end row
  as ``unread_writes`` (plan-time ruling P1, user), which ``/hook-outcomes``
  lists.
- **How the suite goes red** (ruling 6 and P2): this file's meta-tests, and
  the line tests' WARN stripper, which refuses to strip the check's mark.

The hooks below are real subprocesses through ``run_hook_main`` and
``emit_hook_output``, as ``test_run_hook_main.py`` drives its throwaway hooks.
"""

from __future__ import annotations

import gc
import importlib.util
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests._hook_run import run_hook_script
from tests._shared_helpers import hook_line
from tests._statusline_files import door, session_file

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
RENDERER = PLUGIN_ROOT / "scripts" / "render-hook-outcomes.py"
sys.path.insert(0, str(SCRIPTS))

import lib.statusline_cache as sc  # noqa: E402
from lib.statusline_cache.shared import NO_WORKSPACE_ROOT  # noqa: E402

SID = "39393939-3939-4939-8939-393939393939"
UNPARSEABLE = "not json"


@pytest.fixture
def ws(tmp_path: Path) -> Path:
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    return root


def _seed(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)


# ---------------------------------------------------------------------------
# The library: what it notes, and when a result counts as read.
# ---------------------------------------------------------------------------


class TestTheLibraryNotesWhatItReturns:

    def test_a_hooks_write_is_noted_once(self, ws: Path, monkeypatch):
        """Only the result the caller receives is noted, under the section it names."""
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(ws))
        sc.Statusline(SID).write({"mcp": {"status": "up"}})

        unread = sc.take_unread_writes()

        assert [(u.sections, u.rebuilt) for u in unread] == [("mcp", False)]

    def test_a_multi_section_write_names_every_section(self, ws: Path):
        door(ws, SID).write({"mcp": {"status": "up"}, "lsp": {"status": "ready"}})

        assert [u.sections for u in sc.take_unread_writes()] == ["mcp+lsp"]

    def test_a_write_that_did_not_land_is_noted_too(self, tmp_path: Path):
        """A claiming site must say ``not recorded (<reason>)``; dropping that is the same defect."""
        outcome = door(tmp_path / "no-root").write({"workflow": {"x": 1}})
        assert object.__getattribute__(outcome, "reason") == NO_WORKSPACE_ROOT

        assert [u.sections for u in sc.take_unread_writes()] == ["workflow"]

    def test_two_refused_writes_of_one_handle_leave_two_notes(self, tmp_path: Path):
        """Each refusal is a result of its own, so reading one does not read the other."""
        statusline = door(tmp_path / "no-root", SID)
        statusline.write({"mcp": {"status": "up"}})
        assert statusline.write({"lsp": {"status": "ready"}}).reason == NO_WORKSPACE_ROOT

        assert [u.sections for u in sc.take_unread_writes()] == ["mcp"]

    def test_a_discarded_result_is_still_noted(self, ws: Path):
        """The registry holds the result: a weak one would lose exactly this case."""
        door(ws, SID).write({"mcp": {"status": "up"}})
        gc.collect()

        assert len(sc.take_unread_writes()) == 1

    @pytest.mark.parametrize("field", ["written", "reason", "rebuild_clause"])
    def test_any_of_the_three_reads_counts(self, ws: Path, field: str):
        outcome = door(ws, SID).write({"mcp": {"status": "up"}})
        getattr(outcome, field)

        assert sc.take_unread_writes() == []

    @pytest.mark.parametrize("field", ["previous", "path", "rebuilt", "sections_lost"])
    def test_the_other_fields_do_not_count(self, ws: Path, field: str):
        outcome = door(ws, SID).write({"mcp": {"status": "up"}})
        getattr(outcome, field)

        assert len(sc.take_unread_writes()) == 1

    def test_a_rebuild_needs_its_clause_read(self, ws: Path):
        path = session_file(ws, SID)
        _seed(path, UNPARSEABLE)
        outcome = door(ws, SID).write({"mcp": {"status": "up"}})
        assert outcome.written

        unread = sc.take_unread_writes()

        assert [(u.sections, u.rebuilt, u.path) for u in unread] == [("mcp", True, path)]

    def test_a_rebuild_whose_clause_was_read_is_read(self, ws: Path):
        _seed(session_file(ws, SID), UNPARSEABLE)
        outcome = door(ws, SID).write({"mcp": {"status": "up"}})
        assert outcome.rebuild_clause

        assert sc.take_unread_writes() == []

    def test_a_taken_result_is_not_taken_twice(self, ws: Path):
        door(ws, SID).write({"mcp": {"status": "up"}})
        assert len(sc.take_unread_writes()) == 1

        assert sc.take_unread_writes() == []

    def test_forget_clears_the_registry(self, ws: Path):
        door(ws, SID).write({"mcp": {"status": "up"}})
        sc.forget_write_results()

        assert sc.take_unread_writes() == []

    @pytest.mark.parametrize(
        ("call", "sections"),
        [
            (lambda s: s.write({"claim": {"n": 1}}), "claim"),
            (lambda s: s.clear("claim"), "claim"),
            (lambda s: s.start_launch(), "?"),
        ],
        ids=["write", "clear", "start_launch"],
    )
    def test_each_verb_is_tracked(self, ws: Path, call, sections: str):
        """``start_launch`` takes no section, so its note cannot name one."""
        call(door(ws, SID))

        assert [u.sections for u in sc.take_unread_writes()] == [sections]

    def test_every_verb_that_gives_an_outcome_is_tracked(self):
        """A verb added later cannot land untracked."""
        verbs = {
            name: verb
            for name, verb in vars(sc.Statusline).items()
            if inspect.isfunction(verb)
            and not name.startswith("_")
            and "WriteOutcome" in str(inspect.signature(verb).return_annotation)
        }
        assert set(verbs) == {"write", "clear", "start_launch"}
        untracked = [
            name
            for name, verb in verbs.items()
            if not getattr(verb, "_tracks_write_outcome", False)
        ]
        assert untracked == []


# ---------------------------------------------------------------------------
# The meta-test: real hooks that drop, half-read or read their result.
# ---------------------------------------------------------------------------


def _hook(tmp_path: Path, body: str, name: str = "writer-hook.py") -> Path:
    script = tmp_path / name
    script.write_text("\n".join([
        "import sys",
        f"sys.path.insert(0, {str(SCRIPTS)!r})",
        "from lib.hook_utils import emit_hook_output, read_stdin, run_hook_main",
        "",
        body,
        "",
        'if __name__ == "__main__":',
        '    run_hook_main("PreToolUse", main)',
        "",
    ]))
    return script


def _run(tmp_path: Path, ws: Path, body: str) -> subprocess.CompletedProcess:
    script = _hook(tmp_path, body)
    return run_hook_script(
        script,
        {"session_id": SID, "hook_event_name": "PreToolUse"},
        env={**os.environ, "IVY_WORKSPACE_ROOT": str(ws)},
        inherit=False,
        cwd=tmp_path,
        timeout=30,
        raw=True,
    )


def _message(proc: subprocess.CompletedProcess) -> str:
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)["systemMessage"]


def _end_row(tmp_path: Path) -> dict:
    path = tmp_path / "observability" / "sessions" / SID / "hook-outcomes.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    ends = [row for row in rows if row.get("phase") == "end"]
    assert len(ends) == 1, rows
    return ends[0]


_WRITE = "from lib.statusline_cache import Statusline\n\n"


class TestAHookThatDropsItsResult:
    def test_a_dropped_result_is_named_on_the_line(self, tmp_path: Path, ws: Path):
        proc = _run(
            tmp_path,
            ws,
            _WRITE
            + "\n".join(
                [
                    "def main():",
                    "    Statusline(read_stdin()['session_id']).write({'mcp': {'status': 'up'}})",
                    "    emit_hook_output('PreToolUse', system_message='[ivy-probe] wrote')",
                ]
            ),
        )

        assert _message(proc) == (
            "WARN: mcp write result unread: the line does not say whether it landed"
            " | [ivy-probe] wrote"
        )
        assert "unread_writes" not in _end_row(tmp_path)

    def test_an_unread_rebuild_is_named_with_its_file(self, tmp_path: Path, ws: Path):
        path = session_file(ws, SID)
        _seed(path, UNPARSEABLE)
        proc = _run(
            tmp_path,
            ws,
            _WRITE
            + "\n".join(
                [
                    "def main():",
                    "    o = Statusline(read_stdin()['session_id']).write({'mcp': {'status': 'up'}})",
                    "    said = 'recorded mcp' if o.written else 'mcp not recorded'",
                    "    emit_hook_output('PreToolUse', system_message='[ivy-probe] ' + said)",
                ]
            ),
        )

        assert _message(proc) == (
            f"WARN: mcp write result unread: it rebuilt {path} and the line does not say so"
            " | [ivy-probe] recorded mcp"
        )

    def test_a_result_read_in_full_draws_nothing(self, tmp_path: Path, ws: Path):
        path = session_file(ws, SID)
        _seed(path, UNPARSEABLE)
        proc = _run(
            tmp_path,
            ws,
            _WRITE
            + "\n".join(
                [
                    "def main():",
                    "    o = Statusline(read_stdin()['session_id']).write({'mcp': {'status': 'up'}})",
                    "    said = ('recorded mcp' if o.written else 'mcp not recorded') + o.rebuild_clause",
                    "    emit_hook_output('PreToolUse', system_message='[ivy-probe] ' + said)",
                ]
            ),
        )

        assert _message(proc) == (
            f"[ivy-probe] recorded mcp; replaced unreadable cache at {path}, its contents lost"
        )
        assert "unread_writes" not in _end_row(tmp_path)


class TestAWriteTheLineCannotCarry:
    def test_a_write_after_the_emit_rides_the_end_row(self, tmp_path: Path, ws: Path):
        proc = _run(
            tmp_path,
            ws,
            _WRITE
            + "\n".join(
                [
                    "def main():",
                    "    emit_hook_output('PreToolUse', system_message='[ivy-probe] said first')",
                    "    Statusline(read_stdin()['session_id']).write({'mcp': {'status': 'up'}})",
                ]
            ),
        )

        assert _message(proc) == "[ivy-probe] said first"
        end = _end_row(tmp_path)
        assert end["outcome"] == "message"
        assert end["unread_writes"] == ["mcp"]

    def test_a_hook_that_never_emits_records_its_unread_write(self, tmp_path: Path, ws: Path):
        path = session_file(ws, SID)
        _seed(path, UNPARSEABLE)
        proc = _run(
            tmp_path,
            ws,
            _WRITE
            + "\n".join(
                [
                    "def main():",
                    "    Statusline(read_stdin()['session_id']).write({'mcp': {'status': 'up'}})",
                ]
            ),
        )

        assert proc.returncode == 0, proc.stderr
        end = _end_row(tmp_path)
        assert end["outcome"] == "silent"
        assert end["unread_writes"] == ["mcp rebuilt"]


class TestAHookThatNeverImportsTheLibrary:
    def test_the_emit_imports_nothing(self, tmp_path: Path, ws: Path):
        """Default 2: the emit layer consults ``sys.modules`` only."""
        proc = _run(tmp_path, ws, "\n".join([
            "def main():",
            "    emit_hook_output('PreToolUse', system_message='[ivy-probe] nothing written')",
            "    sys.stderr.write('loaded=' + str('lib.statusline_cache' in sys.modules))",
        ]))

        assert _message(proc) == "[ivy-probe] nothing written"
        assert "loaded=False" in proc.stderr


# ---------------------------------------------------------------------------
# The reader: /hook-outcomes lists a run that left a result unread (P1).
# ---------------------------------------------------------------------------


def _renderer():
    spec = importlib.util.spec_from_file_location("render_hook_outcomes_39", RENDERER)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _pair(inv: str, hook: str, outcome: str, **end) -> list[dict]:
    base = {"session_id": SID, "inv": inv, "event": "PreToolUse", "hook": hook, "argv": ""}
    return [
        {"ts": "2026-10-04T10:00:00.000Z", **base, "phase": "start"},
        {"ts": "2026-10-04T10:00:00.100Z", **base, "phase": "end", "outcome": outcome, "ms": 100, **end},
    ]


class TestTheReaderListsUnreadWrites:
    def test_a_run_with_unread_writes_is_listed(self):
        mod = _renderer()
        rows = _pair("aaaa0001", "mcp/health.py", "message", unread_writes=["mcp", "lsp rebuilt"])
        rows += _pair("aaaa0002", "mcp/indexing-ready.py", "context")

        text = mod.render(rows, SID, {})

        assert "Runs that left a write result unread:" in text
        listed = [line for line in text.splitlines() if "UNREAD WRITE" in line]
        assert len(listed) == 1, text
        assert "mcp/health.py" in listed[0]
        assert listed[0].endswith("MESSAGE UNREAD WRITE mcp, lsp rebuilt")

    def test_no_section_when_nothing_was_left_unread(self):
        mod = _renderer()

        text = mod.render(_pair("aaaa0003", "mcp/health.py", "message"), SID, {})

        assert "Runs that left a write result unread:" not in text


# ---------------------------------------------------------------------------
# The line tests' stripper: it drops the ledger's WARN, never the check's.
# ---------------------------------------------------------------------------


class TestTheStripperRefusesTheMark:
    LEDGER = "WARN: [ivy-hook] outcome record not written: x | [ivy-probe] line"
    UNREAD = (
        "WARN: [ivy-hook] outcome record not written: x; mcp write result unread: "
        "the line does not say whether it landed | [ivy-probe] line"
    )

    def test_the_ledger_warning_is_stripped(self):
        assert hook_line(self.LEDGER) == "[ivy-probe] line"

    def test_the_checks_warning_fails_the_test(self):
        with pytest.raises(AssertionError, match=sc.UNREAD_WRITE_MARK):
            hook_line(self.UNREAD)
