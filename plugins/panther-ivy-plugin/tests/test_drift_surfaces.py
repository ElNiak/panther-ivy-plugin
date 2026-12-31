"""Ticket 11 Landing 2: the `.ivy`-edit notice and the verdict-bearing pre-call advisory.

The two surfaces R2 named beside the SessionStart card Landing 1 shipped. Both **warn and never
block** (R3), both speak the one vocabulary (R8: ``fresh | stale_minor | stale_major | absent``),
and both read it from ``lib/freshness.py`` rather than re-deriving it -- the three freshness rules
that module mirrors are *not* interchangeable, and collapsing them was already a real bug once.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
EDIT_NOTICE = PLUGIN_ROOT / "hooks" / "scripts" / "posttooluse" / "drift" / "ivy-edit.py"
ADVISORY = PLUGIN_ROOT / "hooks" / "scripts" / "pretooluse" / "drift-advisory.py"

_HOOK_SCRIPTS_DIR = str(PLUGIN_ROOT / "hooks" / "scripts")
if _HOOK_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)

from lib.freshness import INDEX_FORMAT_VERSION  # noqa: E402
from lib.side_state import DRIFT_ANNOUNCED, side_state  # noqa: E402


def _load(path: Path, name: str):
    """Import a hyphenated hook script by path, as the sibling suites do."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _seed_fingerprint(
    protocol_dir: Path,
    *,
    entry: Path,
    includes: dict[str, float],
    key_tail: str = "\x00",
) -> None:
    r"""Write one fingerprint record the way the engine's append-only ledger does.

    ``key_tail`` follows the entry path in the key. The default is the legacy
    two-part whole-file key; ``"\x00c\x00hit\x000"`` is the engine's four-part
    key for action ``hit`` of isolate ``c`` (Engine Landing 67 R5).
    """
    index_dir = protocol_dir / ".ivy-index"
    index_dir.mkdir(parents=True, exist_ok=True)
    stat = entry.stat()
    record = {
        "key": f"{entry}{key_tail}",
        "ts": "2026-09-11T00:00:00+00:00",
        "tool": "ivy_compile",
        "status": "SUCCESS",
        "file_mtime": stat.st_mtime,
        "content_sha": hashlib.sha256(entry.read_bytes()).hexdigest(),
        "include_mtimes": {str(entry): stat.st_mtime, **includes},
        "closure_complete": True,
    }
    (index_dir / "result_fingerprints.jsonl").write_text(json.dumps(record) + "\n")


class TestProtocolDirFromAnEditedPath:
    """The notice grades the protocol the EDITED file belongs to, not the active one."""

    def test_it_finds_the_protocol_directory(self, tmp_path):
        mod = _load(EDIT_NOTICE, "drift_edit_a")
        target = tmp_path / "protocol-testing" / "bgp" / "bgp_stack" / "conn.ivy"
        target.parent.mkdir(parents=True)
        target.write_text("#lang ivy1.7\n")
        assert mod.protocol_dir_for(target) == (tmp_path / "protocol-testing" / "bgp").resolve()

    def test_a_file_outside_protocol_testing_is_not_protocol_drift(self, tmp_path):
        """The plugin's own `.ivy` test fixtures live outside it; editing one is not drift."""
        mod = _load(EDIT_NOTICE, "drift_edit_b")
        target = tmp_path / "tests" / "fixtures" / "sample.ivy"
        target.parent.mkdir(parents=True)
        target.write_text("#lang ivy1.7\n")
        assert mod.protocol_dir_for(target) is None

    def test_the_deepest_protocol_testing_wins(self, tmp_path):
        """A worktree path can contain the word twice; the nearest one is the real parent."""
        mod = _load(EDIT_NOTICE, "drift_edit_c")
        target = (
            tmp_path / "protocol-testing" / "outer" / "protocol-testing" / "bgp" / "x.ivy"
        )
        target.parent.mkdir(parents=True)
        target.write_text("#lang ivy1.7\n")
        resolved = mod.protocol_dir_for(target)
        assert resolved is not None and resolved.name == "bgp"


class TestTheEditNoticeReadsTheLedger:
    """What the notice says for each state of the fingerprint ledger."""

    def _protocol(self, tmp_path) -> tuple[Path, Path]:
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        entry = protocol_dir / "bgp_connection.ivy"
        entry.write_text("#lang ivy1.7\n")
        return protocol_dir, entry

    def test_nothing_recorded_means_nothing_to_invalidate(self, tmp_path):
        """No fingerprint is `absent`, not stale -- inventing a warning here would train the
        reader to ignore the surface before it has ever said anything true.
        """
        mod = _load(EDIT_NOTICE, "drift_edit_none")
        protocol_dir, _ = self._protocol(tmp_path)
        fresh = mod.result_freshness(protocol_dir)
        assert fresh.verdict == mod.ABSENT
        assert fresh.is_stale is False

    def test_an_incomplete_closure_is_undecidable_not_fresh(self, tmp_path):
        """An entry whose closure the engine could not fully walk has files no edit can
        invalidate, so calling it fresh would certify something never checked.
        """
        mod = _load(EDIT_NOTICE, "drift_edit_partial")
        protocol_dir, entry = self._protocol(tmp_path)
        _seed_fingerprint(protocol_dir, entry=entry, includes={})
        ledger = protocol_dir / ".ivy-index" / "result_fingerprints.jsonl"
        record = json.loads(ledger.read_text())
        record["closure_complete"] = False
        ledger.write_text(json.dumps(record) + "\n")

        fresh = mod.result_freshness(protocol_dir)
        assert fresh.verdict == mod.ABSENT
        assert "closure was incomplete" in fresh.detail

    def test_a_verdict_about_current_bytes_is_not_stale(self, tmp_path):
        mod = _load(EDIT_NOTICE, "drift_edit_d")
        protocol_dir, entry = self._protocol(tmp_path)
        _seed_fingerprint(protocol_dir, entry=entry, includes={})
        fresh = mod.result_freshness(protocol_dir)
        assert fresh.is_stale is False

    def test_editing_the_verified_file_is_always_major(self, tmp_path):
        """R9, the rule the ratio cannot express.

        One changed file in a large closure grades ``stale_minor`` by ratio, but when that one
        file IS the verified entry its verdict was proved about bytes that no longer exist.
        """
        mod = _load(EDIT_NOTICE, "drift_edit_e")
        protocol_dir, entry = self._protocol(tmp_path)
        padding = {str(protocol_dir / f"pad{n}.ivy"): 1.0 for n in range(60)}
        for path in padding:
            Path(path).write_text("#lang ivy1.7\n")
        _seed_fingerprint(protocol_dir, entry=entry, includes=padding)

        entry.write_text("#lang ivy1.7\naction changed = {}\n")
        fresh = mod.result_freshness(protocol_dir)

        assert fresh.verdict == "stale_major"
        assert "the verified file itself changed" in fresh.detail

    @pytest.mark.parametrize(
        ("key_tail", "named"),
        [
            ("\x00c\x00hit\x000", "action hit of isolate c in bgp_connection.ivy"),
            ("\x00*fan_out\x00\x000", "the isolate fan-out in bgp_connection.ivy"),
            (
                "\x00c\x00*action_fan_out\x000",
                "the public-action fan-out of isolate c in bgp_connection.ivy",
            ),
            ("\x00", "bgp_connection.ivy"),
        ],
        ids=["action", "fan-out", "action-fan-out", "legacy-whole-file"],
    )
    def test_the_notice_names_the_recorded_results_scope(
        self, tmp_path, run_hook, key_tail, named
    ):
        """Controller Ruling 26: the edit notice is an R6 ledger reader too.

        Engine Landing 67 R6: the latest record is shown whatever its scope,
        labelled "action A of isolate I" when it is action-scoped, and a
        fan-out's merge slot is named as the fan-out -- never shown with its
        ``*`` name, on either channel.
        """
        protocol_dir, entry = self._protocol(tmp_path)
        _seed_fingerprint(protocol_dir, entry=entry, includes={}, key_tail=key_tail)
        entry.write_text("#lang ivy1.7\naction changed = {}\n")

        envelope = run_hook(
            EDIT_NOTICE,
            {
                "session_id": "sess-drift-edit-scope",
                "hook_event_name": "PostToolUse",
                "tool_name": "Edit",
                "tool_input": {"file_path": str(entry)},
            },
            cwd=tmp_path,
        )

        context = _context(envelope)
        assert f"last recorded result on {named} at stale_major" in context
        assert f"last result on {named} is now stale_major" in envelope["systemMessage"]
        assert "*" not in context
        assert "*" not in envelope["systemMessage"]


@pytest.fixture(autouse=True)
def _starting_workspace(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every hook run here starts in ``bgp``: the sessions never chose a group.

    The group counts only where a root's ``.ivyworkspace`` defines it, which
    ``_seed_workspace`` writes.
    """
    monkeypatch.setenv("IVY_STARTING_WORKSPACE", "bgp")


def _seed_workspace(
    tmp_path: Path, protocol: str = "bgp", key_tail: str = "\x00"
) -> tuple[Path, Path, Path]:
    """Build the workspace the advisory grades, with one fresh recorded result.

    ``key_tail`` is the recorded result's scope, as `_seed_fingerprint` takes it.

    ``_protocol_dir()`` needs two things it cannot invent: a workspace root
    (``IVY_WORKSPACE_ROOT``, which the caller passes to ``run_hook``) and the
    session's selected group. Every session here never chose, so it takes the
    starting workspace: ``_starting_workspace`` sets it, and this root's
    ``.ivyworkspace`` defines the group. No ``.ivy-index/manifest.json``
    is written, so ``index_freshness`` grades ``absent`` and stays silent --
    which leaves the result verdict as the only thing under test.

    Returns:
        ``(workspace_root, protocol_dir, entry)``. The seeded fingerprint is
        fresh: a caller makes it stale by editing ``entry`` (always
        ``stale_major``, R9) or by moving one include's mtime (``stale_minor``
        at 1 of 21, under the 0.10 ratio).
    """
    workspace = tmp_path / "workspace"
    protocol_dir = workspace / "protocol-testing" / protocol
    protocol_dir.mkdir(parents=True)
    (workspace / ".ivyworkspace").write_text(
        json.dumps({"workspace_groups": {protocol: [protocol]}}), encoding="utf-8"
    )
    entry = protocol_dir / "bgp_connection.ivy"
    entry.write_text("#lang ivy1.7\n")
    includes: dict[str, float] = {}
    for n in range(20):
        member = protocol_dir / f"inc{n}.ivy"
        member.write_text("#lang ivy1.7\n")
        includes[str(member)] = member.stat().st_mtime
    _seed_fingerprint(protocol_dir, entry=entry, includes=includes, key_tail=key_tail)
    return workspace, protocol_dir, entry


def _context(envelope: dict) -> str:
    """The advisory's ``additionalContext``, or "" when it announced nothing."""
    return envelope.get("hookSpecificOutput", {}).get("additionalContext", "")


class TestTheAdvisoryThroughStdin:
    """The hook driven the way the runtime drives it: JSON on stdin, envelope out.

    ``TestTheAdvisoryDedup`` below tests ``worth_announcing`` as a function,
    which is where the D4 rules live -- but nothing executed ``main()`` until
    this class, so the move of the announced-map onto the ``DRIFT_ANNOUNCED``
    slot and the decision now taken inside ``update``'s fn were covered by no
    test at all. These three drive the real interface end to end: the
    subprocess writes the slot, and the assertions read it back through
    ``side_state`` rather than through a path this file would have to know.
    """

    def test_a_stale_verdict_is_announced_once_then_deduped(
        self, tmp_path, run_hook
    ):
        workspace, _, entry = _seed_workspace(tmp_path)
        entry.write_text("#lang ivy1.7\naction changed = {}\n")
        payload = {
            "session_id": "sess-drift-1",
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_compile",
        }
        env = {"IVY_WORKSPACE_ROOT": str(workspace)}

        first = run_hook(ADVISORY, payload, env=env, cwd=tmp_path)
        assert "[IVY-DRIFT]" in _context(first)
        assert "bgp_connection.ivy" in _context(first)
        assert "stale_major" in _context(first)
        assert "[ivy-drift]" in first["systemMessage"]

        announced = side_state({"session_id": "sess-drift-1"}).read(DRIFT_ANNOUNCED)
        assert announced == {"result:bgp:bgp_connection.ivy": "stale_major"}

        second = run_hook(ADVISORY, payload, env=env, cwd=tmp_path)
        assert _context(second) == ""
        assert second["systemMessage"].startswith("[ivy-noop]")

    def test_a_worsening_is_re_announced(self, tmp_path, run_hook):
        """The half of D4 that matters, asserted on the envelope rather than the map.

        Going quiet on `stale_minor` -> `stale_major` would drop the warning at
        the moment it carries most, and the dedup that suppresses a repeat is
        the same code path that must not suppress this.
        """
        workspace, protocol_dir, entry = _seed_workspace(tmp_path)
        touched = protocol_dir / "inc0.ivy"
        moved = touched.stat().st_mtime + 100
        os.utime(touched, (moved, moved))
        payload = {"session_id": "sess-drift-2"}
        env = {"IVY_WORKSPACE_ROOT": str(workspace)}

        minor = run_hook(ADVISORY, payload, env=env, cwd=tmp_path)
        assert "stale_minor" in _context(minor)

        entry.write_text("#lang ivy1.7\naction changed = {}\n")
        major = run_hook(ADVISORY, payload, env=env, cwd=tmp_path)
        assert "[IVY-DRIFT]" in _context(major)
        assert "stale_major" in _context(major)
        assert side_state(payload).read(DRIFT_ANNOUNCED) == {
            "result:bgp:bgp_connection.ivy": "stale_major"
        }

    @pytest.mark.parametrize(
        ("key_tail", "named"),
        [
            ("\x00c\x00hit\x000", "action hit of isolate c in bgp_connection.ivy"),
            ("\x00*fan_out\x00\x000", "the isolate fan-out in bgp_connection.ivy"),
            (
                "\x00c\x00*action_fan_out\x000",
                "the public-action fan-out of isolate c in bgp_connection.ivy",
            ),
        ],
        ids=["action", "fan-out", "action-fan-out"],
    )
    def test_the_advisory_names_the_recorded_results_scope(
        self, tmp_path, run_hook, key_tail, named
    ):
        """R6: a per-action result is labelled as one; a merge slot as a fan-out.

        The dedupe subject stays the file: drift is about the bytes of the
        file's closure, which do not depend on the scope that was checked.
        """
        workspace, _, entry = _seed_workspace(tmp_path, key_tail=key_tail)
        entry.write_text("#lang ivy1.7\naction changed = {}\n")
        payload = {"session_id": "sess-drift-scope"}
        env = {"IVY_WORKSPACE_ROOT": str(workspace)}

        envelope = run_hook(ADVISORY, payload, env=env, cwd=tmp_path)

        assert f"The last recorded result on {named} is stale_major" in _context(envelope)
        assert "*" not in _context(envelope)
        assert side_state(payload).read(DRIFT_ANNOUNCED) == {
            "result:bgp:bgp_connection.ivy": "stale_major"
        }

    def test_an_unknown_session_announces_without_persisting(
        self, tmp_path, run_hook
    ):
        """No session id means no dedup is possible, so it says the thing anyway.

        A repeated advisory costs a line; a swallowed one costs a stale verdict
        cited as evidence. The warning is the audible half: the store declines
        the write and says so rather than failing silently.
        """
        workspace, _, entry = _seed_workspace(tmp_path)
        entry.write_text("#lang ivy1.7\naction changed = {}\n")
        env = {
            "IVY_WORKSPACE_ROOT": str(workspace),
            "IVY_SESSION_ID": "",
            "CLAUDE_SESSION_ID": "",
            "CLAUDE_CODE_SESSION_ID": "",
        }

        envelope = run_hook(ADVISORY, {}, env=env, cwd=tmp_path)

        assert "[IVY-DRIFT]" in _context(envelope)
        assert "[ivy-side-state]" in envelope["systemMessage"]
        assert "session unknown" in envelope["systemMessage"]
        assert list(tmp_path.rglob("drift-advisory*")) == []


class TestTheAdvisoryDedup:
    """D4: per session, per subject, re-announcing only on a worsening."""

    def _mod(self):
        return _load(ADVISORY, "drift_advisory")

    def test_a_first_sighting_is_announced(self):
        mod = self._mod()
        assert mod.worth_announcing("index:bgp", "stale_minor", {}) is True

    def test_the_same_verdict_again_stays_quiet(self):
        mod = self._mod()
        announced = {"index:bgp": "stale_minor"}
        assert mod.worth_announcing("index:bgp", "stale_minor", announced) is False

    def test_a_worsening_speaks_again(self):
        """The half that matters: going quiet here loses the warning when it counts most."""
        mod = self._mod()
        announced = {"index:bgp": "stale_minor"}
        assert mod.worth_announcing("index:bgp", "stale_major", announced) is True

    def test_an_improvement_stays_quiet(self):
        mod = self._mod()
        announced = {"index:bgp": "stale_major"}
        assert mod.worth_announcing("index:bgp", "stale_minor", announced) is False

    @pytest.mark.parametrize("previous", ["fresh", "absent"])
    def test_a_stale_verdict_is_worse_than_fresh_and_than_no_verdict(self, previous):
        mod = self._mod()
        for verdict in ("stale_minor", "stale_major"):
            assert mod.worth_announcing("index:bgp", verdict, {"index:bgp": previous}) is True

    def test_fresh_and_absent_are_never_announced(self):
        """`absent` means there is no verdict to be stale -- not a deterioration."""
        mod = self._mod()
        assert mod.worth_announcing("index:bgp", "fresh", {}) is False
        assert mod.worth_announcing("index:bgp", "absent", {}) is False

    def test_one_subject_cannot_silence_another(self):
        """Why `Freshness` carries a `subject` at all.

        Keying on the verdict word alone would let a stale_major on bgp suppress a genuine
        stale_major on quic, which is the cross-talk this field exists to prevent.
        """
        mod = self._mod()
        announced = {"index:bgp": "stale_major"}
        assert mod.worth_announcing("index:quic", "stale_major", announced) is True
        assert mod.worth_announcing("result:bgp:conn.ivy", "stale_major", announced) is True


class TestTheAdvisorysIndexSentence:
    """It says what is wrong with the results: a moved tree, or other folders."""

    @pytest.mark.parametrize(
        ("edited", "consequence"),
        [
            (True, "Results computed against it describe a tree that has moved."),
            (False, "Results computed against it count other folders than the workspace does now."),
        ],
    )
    def test_it_names_what_changed(self, tmp_path, run_hook, edited, consequence):
        workspace, protocol_dir, entry = _seed_workspace(tmp_path)
        marker = {"version": 3, "workspace_groups": {"bgp": ["bgp"]}}
        (workspace / ".ivyworkspace").write_text(json.dumps(marker), encoding="utf-8")
        files = {
            path.name: {
                "mtime": path.stat().st_mtime,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
            for path in protocol_dir.glob("*.ivy")
        }
        if edited:
            files[entry.name] = {"mtime": 1.0, "sha256": "0" * 64}
        manifest = {
            "version": INDEX_FORMAT_VERSION,
            "protocol": "bgp",
            "exclude_paths": ["protocol-testing/bgp/old"],
            "files": files,
        }
        path = protocol_dir / ".ivy-index" / "manifest.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")

        out = run_hook(
            ADVISORY,
            {"session_id": f"sess-drift-index-{edited}", "tool_input": {}},
            env={"IVY_WORKSPACE_ROOT": str(workspace)},
            cwd=tmp_path,
        )

        assert _context(out) == (
            f"[IVY-DRIFT] Index for bgp is stale_major -- {int(edited)} of 21 indexed "
            "files have changed (it was built with other excluded folders (no longer "
            f"excluded: protocol-testing/bgp/old)). {consequence}"
        )


IVY_COMPILE = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_compile"


def _stale_protocol(workspace: Path, protocol: str) -> Path:
    """Add ``protocol-testing/<protocol>/`` to ``workspace`` with one stale_major result."""
    protocol_dir = workspace / "protocol-testing" / protocol
    protocol_dir.mkdir(parents=True)
    entry = protocol_dir / f"{protocol}_conn.ivy"
    entry.write_text("#lang ivy1.7\n")
    _seed_fingerprint(protocol_dir, entry=entry, includes={})
    entry.write_text("#lang ivy1.7\naction changed = {}\n")
    return entry


class TestTheAdvisoryGradesTheFileItIsAbout:
    """Site 7 (hook-review ticket 30): the subject is the call's own file, not the active group.

    The advisory graded ``protocol-testing/<active_group>/`` whatever the call
    named, so an ``ivy_compile`` on a quic file while the workspace said bgp
    reported bgp's freshness -- the opposite of the rule its sibling
    ``posttooluse/drift/ivy-edit.py`` documents as load-bearing. The active
    group is now only the fallback for a call that names no file.
    """

    def test_a_call_on_another_protocols_file_is_graded_against_that_protocol(
        self, tmp_path, run_hook
    ):
        workspace, _, _ = _seed_workspace(tmp_path)  # active group bgp, result fresh
        _stale_protocol(workspace, "quic")
        payload = {
            "session_id": "sess-drift-7a",
            "tool_name": IVY_COMPILE,
            "tool_input": {"relative_path": "protocol-testing/quic/quic_conn.ivy"},
        }

        out = run_hook(ADVISORY, payload, env={"IVY_WORKSPACE_ROOT": str(workspace)}, cwd=tmp_path)

        assert "quic_conn.ivy" in _context(out), out
        assert "stale_major" in _context(out)
        assert out["systemMessage"].startswith("[ivy-drift] quic:"), out

    def test_the_engines_bare_protocol_form_names_the_protocol_too(self, tmp_path, run_hook):
        """``infer_protocol_from_path`` in ivy-lsp also reads ``quic/...`` as quic."""
        workspace, _, _ = _seed_workspace(tmp_path)
        _stale_protocol(workspace, "quic")
        payload = {
            "session_id": "sess-drift-7b",
            "tool_input": {"relative_path": "quic/quic_conn.ivy"},
        }

        out = run_hook(ADVISORY, payload, env={"IVY_WORKSPACE_ROOT": str(workspace)}, cwd=tmp_path)

        assert "quic_conn.ivy" in _context(out), out

    def test_a_named_file_in_no_protocol_is_not_graded_as_the_active_group(
        self, tmp_path, run_hook
    ):
        workspace, _, entry = _seed_workspace(tmp_path)
        entry.write_text("#lang ivy1.7\naction changed = {}\n")  # bgp stale_major
        payload = {
            "session_id": "sess-drift-7c",
            "tool_input": {"relative_path": "tests/fixtures/sample.ivy"},
        }

        out = run_hook(ADVISORY, payload, env={"IVY_WORKSPACE_ROOT": str(workspace)}, cwd=tmp_path)

        assert _context(out) == "", out
        assert out["systemMessage"].startswith("[ivy-noop]")

    def test_a_call_naming_no_file_still_grades_the_active_group(self, tmp_path, run_hook):
        workspace, _, entry = _seed_workspace(tmp_path)
        entry.write_text("#lang ivy1.7\naction changed = {}\n")
        payload = {"session_id": "sess-drift-7d", "tool_input": {}}

        out = run_hook(ADVISORY, payload, env={"IVY_WORKSPACE_ROOT": str(workspace)}, cwd=tmp_path)

        assert "bgp_connection.ivy" in _context(out), out


class TestTheClosureWalksRunOutsideTheLock:
    """Site 8: grading stats every closure file; only the dedup decision needs the lock.

    Both walks ran inside the slot's ``update`` fn, holding the lock for as long
    as the file system took, under a 5 s registration -- and every other
    PreToolUse fire of the session waited on it.
    """

    def test_no_freshness_walk_runs_while_the_slot_lock_is_held(self, tmp_path, monkeypatch, capsys):
        from lib.hook_utils import io as hook_io
        from lib.side_state import _store

        workspace, _, entry = _seed_workspace(tmp_path)
        entry.write_text("#lang ivy1.7\naction changed = {}\n")
        mod = _load(ADVISORY, "drift_advisory_lock")
        under_lock: list[str] = []

        def _spy(name, real):
            def wrapper(protocol_dir):
                if _store._IN_FN:
                    under_lock.append(name)
                return real(protocol_dir)
            return wrapper

        monkeypatch.setattr(mod, "index_freshness", _spy("index_freshness", mod.index_freshness))
        monkeypatch.setattr(mod, "result_freshness", _spy("result_freshness", mod.result_freshness))
        monkeypatch.setattr(mod, "read_stdin", lambda: {
            "session_id": "sess-drift-8",
            "tool_input": {"relative_path": "protocol-testing/bgp/bgp_connection.ivy"},
        })
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(workspace))
        hook_io._reset_emit_state()

        mod.main()

        assert "[IVY-DRIFT]" in capsys.readouterr().out
        assert under_lock == [], f"walked the closure under the slot lock: {under_lock}"


class TestTheSlotIsTouchedOnlyWhenSomethingIsStale:
    """Site 9: the dedup map is read under its lock only when there is a stale verdict.

    ``decide`` returned ``DELETE`` for a slot that did not exist whenever nothing
    was worth announcing, so every fresh call took the lock, created the lock
    sidecar and unlinked a file that was never there.
    """

    def test_a_fresh_tree_leaves_no_side_state_behind(self, tmp_path, run_hook):
        workspace, _, _ = _seed_workspace(tmp_path)  # result fresh, index absent
        payload = {"session_id": "sess-drift-9b", "tool_input": {}}

        out = run_hook(ADVISORY, payload, env={"IVY_WORKSPACE_ROOT": str(workspace)}, cwd=tmp_path)

        assert out["systemMessage"].startswith("[ivy-noop]")
        leftovers = [
            p.name for p in tmp_path.rglob("*")
            if p.name.startswith("drift-advisory")
        ]
        assert leftovers == [], leftovers

    def test_a_failed_slot_write_still_announces_and_says_why_it_will_repeat(
        self, tmp_path, run_hook
    ):
        """Site 9's other half, DECLINED as designed and pinned here.

        When the announced-map cannot be written, the advisory repeats on the
        next call -- the hook's stated policy ("a repeated advisory costs a
        line, a swallowed one costs a stale verdict cited as evidence"), the
        same one it applies to an unknown session. What keeps the repeat from
        being silent is the store's own warning on the envelope.
        """
        workspace, _, entry = _seed_workspace(tmp_path)
        entry.write_text("#lang ivy1.7\naction changed = {}\n")
        payload = {"session_id": "sess-drift-9a", "tool_input": {}}
        slot_path = side_state(payload)._path(DRIFT_ANNOUNCED)
        slot_path.parent.mkdir(parents=True)
        slot_path.with_name(slot_path.name + ".lock").touch()
        slot_path.parent.chmod(0o555)
        try:
            out = run_hook(
                ADVISORY, payload, env={"IVY_WORKSPACE_ROOT": str(workspace)}, cwd=tmp_path
            )
        finally:
            slot_path.parent.chmod(0o755)

        assert "[IVY-DRIFT]" in _context(out), out
        assert "[ivy-side-state] drift-advisory.json" in out["systemMessage"], out
        assert not slot_path.exists()


class TestTheEditNoticeFindsTheProtocolWhereTheEditNamedIt:
    """Site 10: ``protocol_dir_for`` resolved symlinks BEFORE looking for ``protocol-testing``.

    A protocol tree reached through a link (``protocol-testing/bgp`` pointing at
    a models directory elsewhere) lost the one path component the lookup
    needs, so an edit that invalidated bgp's verdict said nothing.
    """

    def test_a_symlinked_protocol_tree_is_found_where_the_edit_named_it(self, tmp_path):
        mod = _load(EDIT_NOTICE, "drift_edit_symlink")
        models = tmp_path / "elsewhere" / "bgp_models"
        models.mkdir(parents=True)
        (models / "conn.ivy").write_text("#lang ivy1.7\n")
        (tmp_path / "ws" / "protocol-testing").mkdir(parents=True)
        (tmp_path / "ws" / "protocol-testing" / "bgp").symlink_to(models)

        found = mod.protocol_dir_for(tmp_path / "ws" / "protocol-testing" / "bgp" / "conn.ivy")

        assert found == tmp_path / "ws" / "protocol-testing" / "bgp"

    def test_a_path_that_reaches_protocol_testing_only_through_a_link_still_resolves(
        self, tmp_path
    ):
        mod = _load(EDIT_NOTICE, "drift_edit_shortcut")
        protocol_dir = tmp_path / "ws" / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        (protocol_dir / "conn.ivy").write_text("#lang ivy1.7\n")
        (tmp_path / "shortcut").symlink_to(protocol_dir)

        found = mod.protocol_dir_for(tmp_path / "shortcut" / "conn.ivy")

        assert found == protocol_dir.resolve()


def test_every_resolve_ivy_path_call_names_its_event():
    """Site 10's other half: the noop ``resolve_ivy_path`` emits is attributed to an event.

    ``drift/ivy-edit.py`` relied on the ``PostToolUse`` default while its sibling
    passed it; a hook that ever moved to another event would misreport its noop.
    """
    import ast

    missing = []
    for path in sorted((PLUGIN_ROOT / "hooks" / "scripts").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", getattr(node.func, "attr", None)) == "resolve_ivy_path"
                and not any(kw.arg == "event" for kw in node.keywords)
            ):
                missing.append(f"{path.relative_to(PLUGIN_ROOT)}:{node.lineno}")
    assert missing == [], missing


class TestBothSurfacesWarnAndNeverBlock:
    """R3, asserted on the source rather than trusted from the docstring."""

    @pytest.mark.parametrize("script", [EDIT_NOTICE, ADVISORY])
    def test_no_deny_decision_is_ever_emitted(self, script):
        body = script.read_text(encoding="utf-8")
        assert "permissionDecision" not in body, (
            f"{script.name} must warn, never deny (ticket 11 R3)"
        )
        assert "sys.exit(2)" not in body and "exit(2)" not in body
