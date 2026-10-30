"""A statusline write result the hook never reads is said, at its first run.

Statusline Repair map, ticket 39, from ticket 30's rulings (user): every
``lib/statusline_cache`` write returns a :class:`WriteOutcome`, and ticket 12's
rule is that the hook's line says what that result says. Nothing checked it
per site. Now the library notes each result its public writers return, and the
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
  the line tests' WARN strippers, which refuse to strip the check's mark.

The hooks below are real subprocesses through ``run_hook_main`` and
``emit_hook_output``, as ``test_run_hook_main.py`` drives its throwaway hooks.
"""

from __future__ import annotations

import functools
import gc
import importlib.util
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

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
    def test_a_wrapped_write_is_noted_once(self, ws: Path, monkeypatch):
        """``_from_hook`` calls another public writer, which copies its result with
        ``replace``: only the result the caller receives is noted.
        """
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(ws))
        sc.update_session_section_from_hook(SID, "mcp", {"status": "up"})

        unread = sc.take_unread_writes()

        assert [(u.sections, u.rebuilt) for u in unread] == [("mcp", False)]

    def test_a_writer_built_on_another_leaves_one_note(self, ws: Path):
        """Only the outermost writer's result is noted. Today's wrappers return the
        inner result itself or copy it with ``replace`` (which reads it), so this
        pins the rule for one that builds a fresh result from the inner's path.
        """
        from lib.statusline_cache.shared import _tracks_write_outcome

        @_tracks_write_outcome
        def outer(section: str) -> sc.WriteOutcome:
            inner = sc.update_session_section(str(ws), SID, section, {"status": "up"})
            return sc.WriteOutcome(path=inner.path, written=True)

        assert outer("mcp").written

        assert sc.take_unread_writes() == []

    def test_a_multi_section_write_names_every_section(self, ws: Path):
        sc.update_session_sections(str(ws), SID, {"mcp": {"status": "up"}, "lsp": {"status": "ready"}})

        assert [u.sections for u in sc.take_unread_writes()] == ["mcp+lsp"]

    def test_a_call_its_signature_rejects_names_its_sections_as_unknown(self):
        """The note reads ``?`` when the writer's declared signature does not fit the call.

        A writer is called before its sections are named, so only a writer whose
        declared signature differs from what it accepts can reach this.
        """
        from lib.statusline_cache.shared import _tracks_write_outcome

        def declared(section: str) -> sc.WriteOutcome: ...

        @functools.wraps(declared)
        def writer(*args, **kwargs) -> sc.WriteOutcome:
            return sc.WriteOutcome(path=None, written=False)

        _tracks_write_outcome(writer)("mcp", "lsp")

        assert [u.sections for u in sc.take_unread_writes()] == ["?"]

    def test_any_other_error_naming_the_sections_reaches_the_caller(self):
        """Only the signature's rejection reads ``?``; a defect is not hidden as one."""
        from lib.statusline_cache.shared import _tracks_write_outcome

        class Unprintable:
            def __str__(self) -> str:
                raise ValueError("no name")

        @_tracks_write_outcome
        def writer(section: object) -> sc.WriteOutcome:
            return sc.WriteOutcome(path=None, written=False)

        with pytest.raises(ValueError, match="no name"):
            writer(Unprintable())

    def test_a_write_that_did_not_land_is_noted_too(self, tmp_path: Path):
        """A claiming site must say ``not recorded (<reason>)``; dropping that is the same defect."""
        outcome = sc.update_section(str(tmp_path / "no-root"), "workspace", {"x": 1})
        assert object.__getattribute__(outcome, "reason") == NO_WORKSPACE_ROOT

        assert [u.sections for u in sc.take_unread_writes()] == ["workspace"]

    def test_a_discarded_result_is_still_noted(self, ws: Path):
        """The registry holds the result: a weak one would lose exactly this case."""
        sc.update_session_section(str(ws), SID, "mcp", {"status": "up"})
        gc.collect()

        assert len(sc.take_unread_writes()) == 1

    @pytest.mark.parametrize("field", ["written", "reason", "rebuild_clause"])
    def test_any_of_the_three_reads_counts(self, ws: Path, field: str):
        outcome = sc.update_session_section(str(ws), SID, "mcp", {"status": "up"})
        getattr(outcome, field)

        assert sc.take_unread_writes() == []

    @pytest.mark.parametrize("field", ["previous", "path", "rebuilt", "sections_lost"])
    def test_the_other_fields_do_not_count(self, ws: Path, field: str):
        outcome = sc.update_session_section(str(ws), SID, "mcp", {"status": "up"})
        getattr(outcome, field)

        assert len(sc.take_unread_writes()) == 1

    def test_a_rebuild_needs_its_clause_read(self, ws: Path):
        path = sc.session_path_for(str(ws), SID)
        _seed(path, UNPARSEABLE)
        outcome = sc.update_session_section(str(ws), SID, "mcp", {"status": "up"})
        assert outcome.written

        unread = sc.take_unread_writes()

        assert [(u.sections, u.rebuilt, u.path) for u in unread] == [("mcp", True, path)]

    def test_a_rebuild_whose_clause_was_read_is_read(self, ws: Path):
        _seed(sc.session_path_for(str(ws), SID), UNPARSEABLE)
        outcome = sc.update_session_section(str(ws), SID, "mcp", {"status": "up"})
        assert outcome.rebuild_clause

        assert sc.take_unread_writes() == []

    def test_a_taken_result_is_not_taken_twice(self, ws: Path):
        sc.update_session_section(str(ws), SID, "mcp", {"status": "up"})
        assert len(sc.take_unread_writes()) == 1

        assert sc.take_unread_writes() == []

    def test_forget_clears_the_registry(self, ws: Path):
        sc.update_session_section(str(ws), SID, "mcp", {"status": "up"})
        sc.forget_write_results()

        assert sc.take_unread_writes() == []

    def test_every_public_writer_is_tracked(self):
        """A writer added later (48's session-section clear, say) cannot land untracked."""
        writers = [
            name
            for name in sc.__all__
            if inspect.isfunction(getattr(sc, name))
            and "WriteOutcome" in str(inspect.signature(getattr(sc, name)).return_annotation)
        ]
        assert len(writers) >= 11, writers
        untracked = [name for name in writers if not getattr(getattr(sc, name), "_tracks_write_outcome", False)]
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
    env = os.environ.copy()
    env["IVY_WORKSPACE_ROOT"] = str(ws)
    return subprocess.run(
        [sys.executable, str(script)],
        input=json.dumps({"session_id": SID, "hook_event_name": "PreToolUse"}),
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(tmp_path),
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


_WRITE = (
    "from lib.statusline_cache import update_session_section_from_hook as write\n"
    "\n"
)


class TestAHookThatDropsItsResult:
    def test_a_dropped_result_is_named_on_the_line(self, tmp_path: Path, ws: Path):
        proc = _run(tmp_path, ws, _WRITE + "\n".join([
            "def main():",
            "    write(read_stdin()['session_id'], 'mcp', {'status': 'up'})",
            "    emit_hook_output('PreToolUse', system_message='[ivy-probe] wrote')",
        ]))

        assert _message(proc) == (
            "WARN: mcp write result unread: the line does not say whether it landed"
            " | [ivy-probe] wrote"
        )
        assert "unread_writes" not in _end_row(tmp_path)

    def test_an_unread_rebuild_is_named_with_its_file(self, tmp_path: Path, ws: Path):
        path = sc.session_path_for(str(ws), SID)
        _seed(path, UNPARSEABLE)
        proc = _run(tmp_path, ws, _WRITE + "\n".join([
            "def main():",
            "    o = write(read_stdin()['session_id'], 'mcp', {'status': 'up'})",
            "    said = 'recorded mcp' if o.written else 'mcp not recorded'",
            "    emit_hook_output('PreToolUse', system_message='[ivy-probe] ' + said)",
        ]))

        assert _message(proc) == (
            f"WARN: mcp write result unread: it rebuilt {path} and the line does not say so"
            " | [ivy-probe] recorded mcp"
        )

    def test_a_result_read_in_full_draws_nothing(self, tmp_path: Path, ws: Path):
        path = sc.session_path_for(str(ws), SID)
        _seed(path, UNPARSEABLE)
        proc = _run(tmp_path, ws, _WRITE + "\n".join([
            "def main():",
            "    o = write(read_stdin()['session_id'], 'mcp', {'status': 'up'})",
            "    said = ('recorded mcp' if o.written else 'mcp not recorded') + o.rebuild_clause",
            "    emit_hook_output('PreToolUse', system_message='[ivy-probe] ' + said)",
        ]))

        assert _message(proc) == (
            f"[ivy-probe] recorded mcp; replaced unreadable cache at {path}, its contents lost"
        )
        assert "unread_writes" not in _end_row(tmp_path)


class TestAWriteTheLineCannotCarry:
    def test_a_write_after_the_emit_rides_the_end_row(self, tmp_path: Path, ws: Path):
        proc = _run(tmp_path, ws, _WRITE + "\n".join([
            "def main():",
            "    emit_hook_output('PreToolUse', system_message='[ivy-probe] said first')",
            "    write(read_stdin()['session_id'], 'mcp', {'status': 'up'})",
        ]))

        assert _message(proc) == "[ivy-probe] said first"
        end = _end_row(tmp_path)
        assert end["outcome"] == "message"
        assert end["unread_writes"] == ["mcp"]

    def test_a_hook_that_never_emits_records_its_unread_write(self, tmp_path: Path, ws: Path):
        path = sc.session_path_for(str(ws), SID)
        _seed(path, UNPARSEABLE)
        proc = _run(tmp_path, ws, _WRITE + "\n".join([
            "def main():",
            "    write(read_stdin()['session_id'], 'mcp', {'status': 'up'})",
        ]))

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
# The line tests' strippers (P2): they drop the ledger's WARN, never the check's.
# ---------------------------------------------------------------------------


def _test_module(stem: str):
    """Load a sibling test module by path: the suite's import mode keeps tests/ off sys.path."""
    spec = importlib.util.spec_from_file_location(f"_ticket39_{stem}", Path(__file__).with_name(f"{stem}.py"))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestTheStrippersRefuseTheMark:
    LEDGER = "WARN: [ivy-hook] outcome record not written: x | [ivy-probe] line"
    UNREAD = (
        "WARN: [ivy-hook] outcome record not written: x; mcp write result unread: "
        "the line does not say whether it landed | [ivy-probe] line"
    )

    @pytest.fixture(
        params=[
            ("test_statusline_write_outcome_hooks", "_body", lambda m: m),
            ("test_health_records_its_own_session", "_line", lambda m: {"systemMessage": m}),
            ("test_indexing_wait_final_verdict", "_strip", lambda m: m),
        ],
        ids=["_body", "_line", "_strip"],
    )
    def stripper(self, request):
        module, name, wrap = request.param
        helper = getattr(_test_module(module), name)
        return lambda message: helper(wrap(message))

    def test_the_ledger_warning_is_stripped(self, stripper):
        assert stripper(self.LEDGER) == "[ivy-probe] line"

    def test_the_checks_warning_fails_the_test(self, stripper):
        with pytest.raises(AssertionError, match=sc.UNREAD_WRITE_MARK):
            stripper(self.UNREAD)

