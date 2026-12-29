"""Tests for the PostToolUse:Write|Edit hook ``posttooluse/lint/python-format.py``.

The hook runs ``ruff check --fix --output-format json`` on edited Python
files and surfaces a status line indicating how many issues were auto-fixed.
Coverage areas:

  * Non-Python file → ``[ivy-noop] non-Python file or empty path``.
  * File outside ``CLAUDE_PLUGIN_ROOT`` (default scope) →
    ``[ivy-noop] file outside plugin scope``.
  * Ruff missing → graceful ``[ivy-noop] ruff binary not on PATH``.
  * Ruff fixes a known F811 redundant import → ``[ivy-ruff] N issue(s)
    auto-fixed`` and the file is rewritten in place.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "posttooluse/lint/python-format.py"

# The runtime always sends one; a payload without it draws the outcome record's
# "not written" WARN ahead of the line these cases pin (hook-review ticket 44).
SESSION_ID = "python-format-test"

HOOKS_JSON = PLUGIN_ROOT / "hooks" / "hooks.json"

_HOOK_SCRIPTS_DIR = str(PLUGIN_ROOT / "hooks" / "scripts")
if _HOOK_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)

#: Interpreter start-up, the hook library's imports and the outcome record's two
#: rows, all of which run inside the registration before and after ruff does.
_STARTUP_MARGIN_S = 3


def _load_module():
    spec = importlib.util.spec_from_file_location("python_format_hook", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _registration_timeout() -> int:
    """The ``timeout`` hooks.json gives this hook: the runtime SIGTERMs it there."""
    manifest = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
    for groups in manifest["hooks"].values():
        for group in groups:
            for hook in group["hooks"]:
                if "posttooluse/lint/python-format.py" in hook["command"]:
                    return int(hook["timeout"])
    raise AssertionError("python-format.py is not registered in hooks.json")


def _fake_ruff(tmp_path: Path, *, no_fix_stdout: str, fix_stdout: str, rewrite: str = "") -> Path:
    """Put an executable ``ruff`` on a scratch PATH that logs every spawn.

    ``--no-fix`` answers with ``no_fix_stdout`` (the pre-pass the hook ran until
    ticket 30); any other call answers with ``fix_stdout`` and, when ``rewrite``
    is given, overwrites the file it was handed with it, as a real fix would.
    """
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "ruff-calls.log"
    script = bindir / "ruff"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> "{log}"\n'
        'for last in "$@"; do :; done\n'
        'case " $* " in\n'
        f"  *\" --no-fix \"*) printf '%s\\n' '{no_fix_stdout}' ;;\n"
        f"  *) printf '%s\\n' '{fix_stdout}'\n"
        + (f"     printf '%s' '{rewrite}' > \"$last\"\n" if rewrite else "")
        + "     ;;\n"
        "esac\n"
        "exit 0\n"
    )
    script.chmod(0o755)
    return log


def _env_with_fake_ruff(tmp_path: Path) -> dict:
    return {
        "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
        "IVY_RUFF_HOOK_GLOBAL": "1",
    }


class TestNonPythonFile:
    def test_md_file_emits_noop(self, run_hook, tmp_path: Path):
        md = tmp_path / "notes.md"
        md.write_text("# notes\n")
        out = run_hook(
            SCRIPT, {"session_id": SESSION_ID, "tool_input": {"file_path": str(md)}}
        )
        assert out.get("systemMessage", "").startswith("[ivy-noop]")
        assert "non-Python" in out["systemMessage"] or "outside plugin scope" in out["systemMessage"]

    def test_empty_file_path_emits_noop(self, run_hook):
        out = run_hook(
            SCRIPT, {"session_id": SESSION_ID, "tool_input": {"file_path": ""}}
        )
        assert out.get("systemMessage", "").startswith("[ivy-noop]")


class TestOutsidePluginScope:
    def test_python_file_outside_plugin_root_emits_noop(self, run_hook, tmp_path: Path):
        py = tmp_path / "outside.py"
        py.write_text("import os\n")
        out = run_hook(
            SCRIPT, {"session_id": SESSION_ID, "tool_input": {"file_path": str(py)}}
        )
        assert out.get("systemMessage", "").startswith("[ivy-noop]")
        assert "outside plugin scope" in out["systemMessage"]

    def test_global_override_disables_scope_check(self, run_hook, tmp_path: Path):
        """``IVY_RUFF_HOOK_GLOBAL=1`` should bypass the prefix check."""
        py = tmp_path / "outside.py"
        py.write_text("import os\n")
        out = run_hook(
            SCRIPT,
            {"session_id": SESSION_ID, "tool_input": {"file_path": str(py)}},
            env={"IVY_RUFF_HOOK_GLOBAL": "1"},
        )
        # With the override, scope no longer blocks. Subsequent paths
        # depend on whether ruff is installed; either path is acceptable.
        sm = out.get("systemMessage", "")
        if sm.startswith("[ivy-noop]"):
            # Either ruff missing, or it applied no fix. Both no-fix lines say
            # "no ruff fixes"; only rc=0 may say "clean" (hook-review ticket 30:
            # under a config that selects only unfixable rules the hook used to
            # call a file with findings remaining "clean").
            assert (
                "ruff binary not on PATH" in sm
                or "no ruff fixes" in sm
                or "no longer exists" in sm
            )
        else:
            assert sm.startswith("[ivy-ruff]")


class TestNonexistentFile:
    def test_missing_file_emits_noop(self, run_hook):
        # File path inside plugin root that does not exist.
        ghost = PLUGIN_ROOT / "hooks" / "scripts" / "ghost-script-12345.py"
        out = run_hook(
            SCRIPT, {"session_id": SESSION_ID, "tool_input": {"file_path": str(ghost)}}
        )
        assert out.get("systemMessage", "").startswith("[ivy-noop]")
        assert "no longer exists" in out["systemMessage"]


@pytest.mark.skipif(
    shutil.which("ruff") is None,
    reason="ruff not on PATH; end-to-end auto-fix path cannot be exercised",
)
class TestAutoFixCount:
    """Exercise the ruff JSON parsing path with a known auto-fixable issue.

    The hook runs ``ruff check --fix --output-format json`` and counts
    findings whose ``fix`` field is non-null. A duplicate ``import os``
    triggers ``F811`` (redefined-while-unused) which ruff auto-fixes by
    removing the second import. The test confirms (a) the system message
    surfaces the fixed count, and (b) the file is rewritten in place.
    """

    def test_duplicate_import_is_auto_fixed(self, run_hook, tmp_path: Path):
        # The plugin's pyproject.toml at the repo root selects D rules
        # (pydocstyle) which fire D100 on test fixtures but are not
        # auto-fixable; that would shadow the F defaults we want to
        # exercise. Drop a ``ruff.toml`` in ``tmp_path`` to scope this
        # test to the F (pyflakes) rule family — ruff walks up from the
        # file's directory and uses the first config it finds.
        (tmp_path / "ruff.toml").write_text('[lint]\nselect = ["F"]\n')
        py = tmp_path / "fixable.py"
        # Two ``import os`` lines + a use of ``os`` so F811 fires (redefined-
        # while-unused) on the second import without F401 also firing on the
        # first (which would remove both lines and leave zero imports).
        py.write_text("import os\nimport os\nprint(os.path.exists('/'))\n")
        out = run_hook(
            SCRIPT,
            {"session_id": SESSION_ID, "tool_input": {"file_path": str(py)}},
            env={"IVY_RUFF_HOOK_GLOBAL": "1"},
        )
        sm = out.get("systemMessage", "")
        assert sm.startswith("[ivy-ruff]"), f"unexpected system message: {sm!r}"
        assert "auto-fixed" in sm
        # The file should retain exactly one ``import os`` line.
        rewritten = py.read_text()
        assert rewritten.count("import os") == 1, (
            f"ruff did not remove the duplicate import; file is now: {rewritten!r}"
        )


_PRE_PASS_ONE_FIXABLE = '[{"code": "UP006", "fix": {"applicability": "safe"}}]'


class TestRuffFitsTheRegistration:
    """Site 1 (hook-review ticket 30): every ruff spawn is budgeted inside the registration.

    The runtime SIGTERMs this hook at its ``hooks.json`` timeout, and nothing a
    killed hook prints reaches anyone. Two sequential spawns at 10 s each could
    run 20 s, past that timeout -- observed once -- on the one hook
    that rewrites a user's file.
    """

    @staticmethod
    def _run_main(monkeypatch, tmp_path: Path, spawn) -> None:
        """Run the hook's ``main`` on a Python file, ``spawn`` run for each ruff."""
        from lib.hook_utils import io as hook_io

        _fake_ruff(tmp_path, no_fix_stdout="", fix_stdout="")
        for name, value in _env_with_fake_ruff(tmp_path).items():
            monkeypatch.setenv(name, value)
        module = _load_module()
        target = tmp_path / "target.py"
        target.write_text("import os\n")
        payload = {"session_id": SESSION_ID, "tool_input": {"file_path": str(target)}}
        monkeypatch.setattr(module.subprocess, "run", spawn)
        monkeypatch.setattr(module, "read_stdin", lambda: payload)
        hook_io._reset_emit_state()

        module.main()

    def test_the_worst_case_ruff_time_fits_inside_the_registration(
        self, tmp_path, monkeypatch, capsys
    ):
        spawns: list[tuple[str, int]] = []

        def _spawn(cmd, **kwargs):
            spawns.append((" ".join(cmd), kwargs["timeout"]))
            fixed = "Found 1 error (1 fixed, 0 remaining)."
            answer = _PRE_PASS_ONE_FIXABLE if "--no-fix" in cmd else fixed
            return subprocess.CompletedProcess(cmd, 0, stdout=answer, stderr="")

        self._run_main(monkeypatch, tmp_path, _spawn)

        envelope = json.loads(capsys.readouterr().out)
        assert "1 issue auto-fixed" in envelope["systemMessage"]
        ruff_s = sum(timeout for _cmd, timeout in spawns)
        budget = ruff_s + _STARTUP_MARGIN_S
        assert budget <= _registration_timeout(), (
            f"{len(spawns)} ruff spawn(s), {ruff_s} s in all, "
            f"+ {_STARTUP_MARGIN_S} s start-up = {budget} s overruns the "
            f"{_registration_timeout()} s registration: {spawns}"
        )

    def test_a_ruff_timeout_still_emits_a_line(self, tmp_path, monkeypatch, capsys):
        """The budget exists so this line can be printed before the runtime kills the hook."""
        timeouts: list[int] = []

        def _timeout(cmd, **kwargs):
            timeouts.append(kwargs["timeout"])
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

        self._run_main(monkeypatch, tmp_path, _timeout)

        envelope = json.loads(capsys.readouterr().out)
        assert "[ivy-ruff]" in envelope["systemMessage"]
        assert f"timed out after {timeouts[0]}s" in envelope["systemMessage"]


class TestTheFixCountIsRuffsOwn:
    """Site 2: "N issues auto-fixed" reports what ruff applied, not a pre-pass estimate.

    The pre-pass counted findings whose ``fix`` was non-null -- unsafe fixes
    ``--fix`` does not apply included, and the findings a fix creates (an
    import a rewrite left unused) excluded. Measured on ruff 0.15.6 with rules
    F and UP: the estimate said 2 where ruff fixed 3.
    """

    def test_the_count_is_the_one_ruff_reports_applying(self, run_hook, tmp_path):
        _fake_ruff(
            tmp_path,
            no_fix_stdout=_PRE_PASS_ONE_FIXABLE,
            fix_stdout="Found 3 errors (2 fixed, 1 remaining).",
            rewrite="x = 1\n",
        )
        target = tmp_path / "target.py"
        target.write_text("import os\n")

        out = run_hook(
            SCRIPT,
            {"session_id": SESSION_ID, "tool_input": {"file_path": str(target)}},
            env=_env_with_fake_ruff(tmp_path),
        )

        assert out["systemMessage"].startswith("[ivy-ruff] 2 issues auto-fixed"), out

    def test_a_rewrite_ruff_did_not_count_is_still_reported(self, run_hook, tmp_path):
        """The file changing on disk is the evidence; a summary line is only ruff's account."""
        _fake_ruff(
            tmp_path,
            no_fix_stdout=_PRE_PASS_ONE_FIXABLE,
            fix_stdout="",
            rewrite="x = 1\n",
        )
        target = tmp_path / "target.py"
        target.write_text("import os\n")

        out = run_hook(
            SCRIPT,
            {"session_id": SESSION_ID, "tool_input": {"file_path": str(target)}},
            env=_env_with_fake_ruff(tmp_path),
        )

        assert out["systemMessage"].startswith("[ivy-ruff]"), out
        assert "rewrote target.py" in out["systemMessage"]


class TestTheScopeFallbackCatchesEveryResolveError:
    """Site 3: ``Path.resolve()`` raises ``RuntimeError`` on a symlink loop before 3.13.

    The fallback caught ``OSError`` only, so a plugin root that loops crashed the
    hook instead of falling back to the string comparison it documents.
    """

    def test_a_looping_plugin_root_falls_back_instead_of_crashing(self, run_hook, tmp_path):
        loop = tmp_path / "loop"
        loop.symlink_to(loop)
        target = tmp_path / "target.py"
        target.write_text("import os\n")

        out = run_hook(
            SCRIPT,
            {"session_id": SESSION_ID, "tool_input": {"file_path": str(target)}},
            env={"CLAUDE_PLUGIN_ROOT": str(loop)},
        )

        assert out["systemMessage"].startswith("[ivy-noop]"), out
        assert "outside plugin scope" in out["systemMessage"]
