"""Contract tests pinning ``hooks/hooks.json`` against the runtime and the
scripts it registers.

Three independent gaps this file closes (none covered by
``tests/test_manifests.py``'s structural checks or
``tests/test_hook_output_discipline.py``'s per-script envelope-shape scan):

  1. Every event name used as a top-level key in ``hooks.json`` must be one
     ``hook_utils.io.emit_hook_output`` actually accepts
     (``VALID_EVENT_NAMES``) -- registering a hook under a name that
     ``emit_hook_output`` rejects would raise ``ValueError`` the instant the
     hook tried to emit anything.
  2. Every PreToolUse / PostToolUse / PostToolUseFailure matcher that
     targets a specific ``ivy_*`` MCP tool call is anchored on the
     ivy-tools server prefix, so it cannot also match Serena's
     overlapping tool names (``ivy_diagnostics``, ``ivy_goto_definition``,
     ``ivy_server_status``, ``ivy_test_scope``). Two categories of matcher
     are legitimately exempt -- see the exception sets below.
  3. For every script ``hooks.json`` registers, the literal event-name
     argument(s) passed to ``emit_hook_output`` / ``emit_noop`` /
     ``emit_dedup`` in that script's own source match an event the script
     is actually registered under. This is the gap
     ``tests/test_hook_output_discipline.py`` leaves -- it checks envelope
     *shape* (system_message present, no hand-rolled ``hookSpecificOutput``)
     but never cross-checks the literal against hooks.json.

All three read ``hooks/hooks.json`` and the scripts it names directly, so a
future edit to either side re-runs against the other automatically.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOKS_JSON = PLUGIN_ROOT / "hooks" / "hooks.json"
HOOKS_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"

# `run_hook_main` takes the event name as its first positional argument, exactly
# like the emit helpers, so listing it here gives the crash guard's event literal
# the same registration-parity check for free. A wrong literal would otherwise
# only surface when a hook actually crashed -- the one moment it must work.
_EMIT_FUNCS = {"emit_hook_output", "emit_noop", "emit_dedup", "run_hook_main"}


def _load_hooks_json() -> dict:
    return json.loads(HOOKS_JSON.read_text(encoding="utf-8"))


def _load_valid_event_names() -> frozenset[str]:
    """Import the real ``VALID_EVENT_NAMES`` set, not a re-typed copy.

    A hand-typed duplicate of this set (as ``tests/test_manifests.py``'s
    ``TestHooksJson.VALID_EVENT_NAMES`` already is) drifts silently from
    the real registry -- this is exactly the "two readers of one input"
    failure mode. Import the module instead.
    """
    spec = importlib.util.spec_from_file_location(
        "lib.hook_utils.io", HOOKS_SCRIPTS / "lib" / "hook_utils" / "io.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.VALID_EVENT_NAMES


def _iter_hook_entries(config: dict, event_name: str):
    """Yield every ``(matcher, command)`` pair registered under one event."""
    for entry in config["hooks"].get(event_name, []):
        matcher = entry.get("matcher", "")
        for hook in entry.get("hooks", []):
            yield matcher, hook.get("command", "")


def _script_path_from_command(command: str) -> str | None:
    """Extract the ``hooks/scripts/...`` relative path from a command string.

    Mirrors ``tests/test_manifests.py::TestHooksJson``'s
    ``test_script_paths_reference_existing_files`` extraction technique so
    both tests read the same shape the same way.
    """
    if "${CLAUDE_PLUGIN_ROOT}/" not in command:
        return None
    return command.split("${CLAUDE_PLUGIN_ROOT}/", 1)[1].split()[0]


def _registered_events_by_script(config: dict) -> dict[str, set[str]]:
    """Map each ``hooks/scripts/...`` relative path to its registered events."""
    registered: dict[str, set[str]] = {}
    for event_name, entries in config["hooks"].items():
        for entry in entries:
            for hook in entry.get("hooks", []):
                rel = _script_path_from_command(hook.get("command", ""))
                if rel is None:
                    continue
                registered.setdefault(rel, set()).add(event_name)
    return registered


class TestEveryEventNameIsValid:
    def test_hooks_json_event_names_are_all_in_valid_event_names(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # io.py imports ``lib.*`` from hooks/scripts.
        monkeypatch.syspath_prepend(str(HOOKS_SCRIPTS))
        config = _load_hooks_json()
        valid = _load_valid_event_names()
        unknown = sorted(set(config["hooks"]) - valid)
        assert not unknown, (
            f"hooks.json registers events not in io.py's VALID_EVENT_NAMES: "
            f"{unknown}. emit_hook_output would raise ValueError the first "
            "time one of these hooks tried to emit."
        )


class TestIvyToolMatchersAreAnchored:
    """Matchers under PreToolUse / PostToolUse / PostToolUseFailure that
    target a specific ivy-tools MCP tool call must be anchored on the
    ivy-tools server prefix so they cannot also select a Serena result
    (Serena exposes ``ivy_diagnostics``, ``ivy_goto_definition``,
    ``ivy_server_status``, and ``ivy_test_scope`` of its own).
    """

    _ANCHOR = "mcp__plugin_panther-ivy-plugin_ivy-tools__"

    # Real full tool names on each server, used to probe a matcher's actual
    # selectivity rather than trusting its literal text.
    _IVY_TOOLS_NAMES = (
        f"{_ANCHOR}ivy_verify",
        f"{_ANCHOR}ivy_compile",
        f"{_ANCHOR}ivy_diagnostics",
        f"{_ANCHOR}ivy_coverage",
        f"{_ANCHOR}ivy_iut_test",
        f"{_ANCHOR}ivy_quality",
        f"{_ANCHOR}ivy_status",
        f"{_ANCHOR}ivy_model_info",
    )
    _SERENA_OVERLAP_NAMES = (
        "mcp__plugin_panther-ivy-plugin_serena__ivy_diagnostics",
        "mcp__plugin_panther-ivy-plugin_serena__ivy_goto_definition",
        "mcp__plugin_panther-ivy-plugin_serena__ivy_server_status",
        "mcp__plugin_panther-ivy-plugin_serena__ivy_test_scope",
    )

    # Matchers naming a Claude Code BUILT-IN tool (not an MCP pattern) whose
    # underlying script happens to be ivy-related. These cannot be anchored
    # on an MCP server prefix at all -- they never match an MCP tool call.
    #   - "Bash" (pretooluse/block-direct-ivy.py): intercepts raw shell
    #     invocations of ivyc/ivy_check, not an MCP tool call.
    #   - "Skill" (record/skill-invocation.py): tracks
    #     panther-ivy-plugin:* skill invocations, not MCP tool calls.
    _BUILTIN_TOOL_EXEMPT_COMMANDS = (
        "pretooluse/block-direct-ivy.py",
        "record/skill-invocation.py",
    )

    # Matchers that are deliberately broader than one tool and are tracked
    # separately from this slice's scope (not touched here):
    #   - mcp/activity.py: intentionally fires on every
    #     mcp__plugin_panther-ivy-plugin_* call, INCLUDING Serena's, because
    #     it is a passive activity-flag writer (journaling-contract.md
    #     §11.2), not a permission gate -- over-matching Serena is harmless.
    #     Since Statusline Repair ticket 62 it also heals `mcp`, gated on the
    #     ivy-tools prefix inside the hook, so a Serena call still does
    #     nothing but mark activity (tests/test_mcp_heal.py).
    #   - workspace/change-notify.py + statusline/sync.py
    #     (`mcp__.*ivy_workspace`; sync.py since Statusline Repair ticket 17)
    #     and render/project-md.py + statusline/sync.py
    #     (`mcp__.*ivy_workflow_state`): not anchored today; out of scope
    #     for this slice per the B4 brief, which names only `:15`/`:97`.
    #   - observability/observe.py: fires on every tool call
    #     (`mcp__|Bash|Write|Edit|Agent`, or unfiltered on
    #     PostToolUseFailure) by design -- it is the observability sink,
    #     not a permission gate.
    _BROAD_ON_PURPOSE_COMMANDS = (
        "mcp/activity.py",
        "workspace/change-notify.py",
        "render/project-md.py",
        "statusline/sync.py",
        "observability/observe.py",
    )

    def _entries(self, config: dict) -> list[tuple[str, str, str]]:
        """Return ``(event_name, matcher, command)`` for the three in-scope events."""
        out = []
        for event_name in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
            for matcher, command in _iter_hook_entries(config, event_name):
                out.append((event_name, matcher, command))
        return out

    def test_matchers_targeting_a_specific_ivy_tool_are_anchored(self) -> None:
        config = _load_hooks_json()
        failures = []
        for event_name, matcher, command in self._entries(config):
            if any(exempt in command for exempt in self._BUILTIN_TOOL_EXEMPT_COMMANDS):
                continue
            if any(exempt in command for exempt in self._BROAD_ON_PURPOSE_COMMANDS):
                continue
            # A matcher "mentions an ivy tool" iff it selects at least one
            # real ivy-tools tool name -- probing behavior, not text, is
            # what actually matters (a matcher could be anchored in
            # spelling but broken as a regex, or vice versa).
            matches_ivy_tools = any(
                re.search(matcher, name) for name in self._IVY_TOOLS_NAMES
            )
            if not matches_ivy_tools:
                continue
            if self._ANCHOR not in matcher:
                failures.append(
                    f"{event_name} matcher {matcher!r} ({command}) selects an "
                    f"ivy-tools call but is not anchored on {self._ANCHOR!r}"
                )
                continue
            over_matches = [
                name for name in self._SERENA_OVERLAP_NAMES if re.search(matcher, name)
            ]
            if over_matches:
                failures.append(
                    f"{event_name} matcher {matcher!r} ({command}) also matches "
                    f"Serena tool(s) {over_matches}"
                )
        assert not failures, "\n".join(failures)

    def test_g5_matcher_is_anchored_on_ivy_tools_iut_test(self) -> None:
        """`:97`'s bare ``ivy_iut_test`` matched as a substring by luck --
        anchor it on the full MCP name (B3b's ``_watches`` already rejects
        a foreign server, so this only saves a wasted subprocess).
        """
        config = _load_hooks_json()
        entries = [
            (matcher, command)
            for matcher, command in _iter_hook_entries(config, "PostToolUse")
            if "run-gate.py --id g5" in command
        ]
        assert len(entries) == 1, f"expected one g5 entry, got {entries}"
        matcher, _ = entries[0]
        assert matcher == f"{self._ANCHOR}ivy_iut_test", (
            f"g5 matcher {matcher!r} is not anchored on the ivy-tools server"
        )


class TestMatcherAlternativesAreRuntimeMatchable:
    """A metacharacter-free tool matcher is a list of exact tool names, not
    a list of prefixes.

    Claude Code (2.1.195 and later; observed 2026-09-07 on 2.1.263) treats a
    matcher that carries a regex metacharacter other than ``|`` as one
    regex, and splits a matcher made only of names and ``|`` into
    alternatives it compares as **exact** tool names -- the runtime WARN
    reads ``Hook matcher `mcp__` matches no tool (it is compared as an
    exact string)``. ``re.search``, which the anchoring tests above use,
    treats the same bare ``mcp__`` as a prefix that matches every MCP tool,
    so a matcher can be green there while it never fires on the wire. That
    is how the observability hook's ``mcp__|Bash|Write|Edit|Agent``
    registration logged every Bash call and no MCP call for months. The
    fix shape is ``mcp__.*``: a metacharacter turns the whole matcher into a
    regex again.
    """

    _EVENTS = ("PreToolUse", "PostToolUse", "PostToolUseFailure")
    _REGEX_METACHARS = set(".*+?[](){}^$\\")
    # Built-in Claude Code tool names this plugin registers on, spelled the
    # way the runtime reports them. A bare token outside this set that is
    # not a full MCP name is unmatchable and fails loudly here.
    _BUILTIN_TOOL_NAMES = frozenset(
        {"Bash", "Write", "Edit", "Agent", "Skill", "AskUserQuestion", "NotebookEdit"}
    )
    _FULL_MCP_NAME_RE = re.compile(r"^mcp__[A-Za-z0-9_-]+__[A-Za-z0-9_]+$")

    def _unmatchable_alternatives(self, matcher: str) -> list[str]:
        if any(ch in self._REGEX_METACHARS for ch in matcher):
            return []  # one regex; `|` inside it is regex alternation
        return [
            alternative
            for alternative in matcher.split("|")
            if alternative not in self._BUILTIN_TOOL_NAMES
            and self._FULL_MCP_NAME_RE.match(alternative) is None
        ]

    def test_every_exact_name_matcher_lists_only_real_tool_names(self) -> None:
        config = _load_hooks_json()
        unmatchable: list[str] = []
        for event_name in self._EVENTS:
            for matcher, command in _iter_hook_entries(config, event_name):
                if not matcher:
                    continue  # blank matcher == every tool, by contract
                for alternative in self._unmatchable_alternatives(matcher):
                    unmatchable.append(
                        f"{event_name} matcher {matcher!r} ({command}): "
                        f"alternative {alternative!r} is compared as an exact "
                        "tool name and names no tool, so the runtime never "
                        "fires it"
                    )
        assert not unmatchable, "\n".join(unmatchable)


class TestSessionStartMatcherScoping:
    """`mcp/indexing-wait.py` (12s sleep loop) and `cleanup/stale-workflow.py`
    (2h stale-clear, which can clear a LIVE workflow after an auto-compact)
    must not fire on `compact`.

    **The MECHANISM changed on 2026-09-11 (ticket 16); the requirement did not.**
    Both hooks used to carry `matcher: "startup|resume"`, and this class asserted
    that literal. That matcher excluded `compact` correctly and also excluded
    `fork` -- a fourth source value nobody had enumerated -- so a forked session
    got no readiness wait and no stale-flag clear, silently. Scoping now lives
    inside each script, read from the stdin `source`, where a default is
    expressible: see `TestSessionStartScopingIsNotEnumerated` for the rule and
    `cleanup/stale-pids.py::_is_new_session` for the shape. What this class
    still pins is that neither hook acts on `compact`, which is the part the
    measurements below paid for.

    **The indexing-wait half was re-measured and upheld, 2026-09-11**
    (hook-to-tool-contract ticket 10). Widening it to `startup|resume|compact`
    was proposed on the reasoning that after a compaction the server is
    already up, so the wait would return instantly. It does not: run against
    a fully warm server that answered `MCP server ready. Model: ready`, the
    hook took **12.80 s wall-clock**. Adding `compact` would therefore put
    ~13 s in front of every post-compaction turn, which is the latency this
    scoping was created to avoid. The change was made, measured, and
    reverted.

    Two traps for anyone re-measuring it. Its own `systemMessage` reads
    `[ivy-indexing] indexed (0s)` on that same 12.80 s run -- the reported
    duration covers only the LSP index wait, so it cannot be used to time
    the hook. And per `.claude/rules/output-style.md`, this hook cannot
    report its own timeout at all: a hook's SIGTERM handler reaches neither
    stdout nor stderr. Time it from outside the process.
    """

    _SCOPED_COMMANDS = ("mcp/indexing-wait.py", "cleanup/stale-workflow.py")

    def test_both_hooks_are_still_registered_on_session_start(self) -> None:
        """They are unscoped now, so only the registration itself can be pinned here."""
        config = _load_hooks_json()
        seen = set()
        for _, command in _iter_hook_entries(config, "SessionStart"):
            seen.update(c for c in self._SCOPED_COMMANDS if c in command)
        assert seen == set(self._SCOPED_COMMANDS), (
            f"expected to find both commands registered on SessionStart, found {seen}"
        )

    def test_neither_hook_acts_on_compact(self) -> None:
        """The requirement the 12.80 s measurement bought, asserted at its new home.

        `indexing-wait.py` would put ~13 s in front of every post-compaction turn.
        `stale-workflow.py` would clear a workflow that is still LIVE, because an
        auto-compact can fire on a session whose workflow was last touched more than
        the 2 h staleness window ago while it is still being worked.

        Both now refuse `compact` in Python rather than by matcher, so this reads the
        scripts. It asserts the source name appears in each script's skip logic, not a
        particular spelling of the predicate -- the two differ on purpose
        (`stale-workflow.py` tests "not compact"; `indexing-wait.py` names a set).
        """
        for rel in self._SCOPED_COMMANDS:
            body = (HOOKS_SCRIPTS / rel).read_text(encoding="utf-8")
            assert '"compact"' in body, (
                f"{rel} no longer mentions 'compact'. Its scoping moved out of hooks.json "
                "in ticket 16, so the script is the only thing keeping it off a compaction; "
                "if the predicate was removed, ~13 s of latency (indexing-wait) or a cleared "
                "live workflow (stale-workflow) comes back."
            )
            assert "read_stdin" in body, (
                f"{rel} must read the SessionStart source from stdin to scope itself"
            )

    def test_no_post_compact_hook_registered(self) -> None:
        """Decision recorded in the B4 plan: no PostCompact hook yet (parked)."""
        config = _load_hooks_json()
        assert "PostCompact" not in config["hooks"]


class TestEmittedEventLiteralsMatchRegistration:
    """For every script hooks.json registers, the literal event-name
    argument(s) passed to emit_hook_output/emit_noop/emit_dedup in that
    script's own source must match an event the script is registered
    under. Four scripts pick their event dynamically from argv/stdin at
    runtime rather than passing a literal, and are handled via their own
    declared valid-event set instead of an AST literal scan; for each, every
    event it is registered under must be one of its choices:

      - record/agent-dispatch.py: ``--event`` is argparse-restricted to
        ``_KIND_FOR_EVENT``'s keys.
      - observability/observe.py: ``--event`` is checked against its own
        ``_KNOWN_EVENTS`` module constant.
      - record/return-shape.py: ``--event`` is argparse-restricted to its
        ``_EVENTS``.
      - statusline/claim.py: the payload's event is handled only when it is
        in its ``_EVENTS``.

    statusline/sync.py resolves its event name from the stdin payload
    against the global VALID_EVENT_NAMES (no per-script choices list) --
    its runtime behavior is covered by
    ``tests/test_sync_statusline_cache.py`` instead of a static literal
    check here.
    """

    _DYNAMIC_NO_STATIC_CHOICES = {"statusline/sync.py"}

    def _literal_events_in(self, script_path: Path) -> set[str]:
        tree = ast.parse(script_path.read_text(encoding="utf-8"))
        found: set[str] = set()
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                continue
            if node.func.id not in _EMIT_FUNCS:
                continue
            if not node.args:
                continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                found.add(first.value)
        return found

    def _load_module_attr(self, script_path: Path, mod_name: str, attr: str):
        spec = importlib.util.spec_from_file_location(mod_name, script_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return getattr(mod, attr)

    def test_every_registered_script_literal_matches_its_registration(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The scripts loaded below import ``lib.*`` from hooks/scripts.
        monkeypatch.syspath_prepend(str(HOOKS_SCRIPTS))
        config = _load_hooks_json()
        registered = _registered_events_by_script(config)
        failures = []

        agent_dispatch_choices = self._load_module_attr(
            HOOKS_SCRIPTS / "record" / "agent-dispatch.py",
            "b4_agent_dispatch",
            "_KIND_FOR_EVENT",
        ).keys()
        observe_choices = self._load_module_attr(
            HOOKS_SCRIPTS / "observability" / "observe.py",
            "b4_observe",
            "_KNOWN_EVENTS",
        )
        return_shape_choices = self._load_module_attr(
            HOOKS_SCRIPTS / "record" / "return-shape.py",
            "b4_return_shape",
            "_EVENTS",
        )
        claim_choices = self._load_module_attr(
            HOOKS_SCRIPTS / "statusline" / "claim.py",
            "b4_statusline_claim",
            "_EVENTS",
        )
        dynamic_choices = {
            "record/agent-dispatch.py": set(agent_dispatch_choices),
            "observability/observe.py": set(observe_choices),
            "record/return-shape.py": set(return_shape_choices),
            "statusline/claim.py": set(claim_choices),
        }

        for command_path, events in sorted(registered.items()):
            # A command names its script from the plugin root
            # (``hooks/scripts/record/agent-dispatch.py``); the choices above are
            # keyed from ``hooks/scripts``. Joining the command's path onto
            # ``hooks/scripts`` once more named no file, and every script was
            # skipped by the existence check below.
            rel = command_path.removeprefix("hooks/scripts/")
            script_path = HOOKS_SCRIPTS / rel
            assert script_path.is_file(), f"hooks.json names {command_path}, which is missing"
            if script_path.suffix != ".py":
                continue
            if rel in dynamic_choices:
                unsupported = events - dynamic_choices[rel]
                if unsupported:
                    failures.append(
                        f"{rel}: registered under {sorted(unsupported)} but its "
                        f"own --event choices are {sorted(dynamic_choices[rel])}"
                    )
                continue
            if rel in self._DYNAMIC_NO_STATIC_CHOICES:
                continue

            literals = self._literal_events_in(script_path)
            if not literals:
                continue  # nothing to cross-check (e.g. a library helper)
            unmatched = literals - events
            if unmatched:
                failures.append(
                    f"{rel}: emits literal event(s) {sorted(unmatched)} not "
                    f"among its hooks.json registration {sorted(events)}"
                )

        assert not failures, "\n".join(failures)


class TestSessionStartScopingIsNotEnumerated:
    """No SessionStart registration may select sources by listing them (ticket 16).

    ``SessionStart`` carries at least four source values -- ``startup``, ``compact``,
    ``resume`` and ``fork`` -- and the enumeration is empirical, so it may still be
    incomplete. Two registrations used to carry ``matcher: "startup|resume"``, which does not
    match ``fork``: on a forked session ``cleanup/stale-workflow.py`` never cleared a stale
    active-workflow flag and ``mcp/indexing-wait.py`` never waited for the MCP server. Nothing
    in the repository noticed, because a matcher that fails to match is silent.

    The ruling is that scoping is resolved **inside** the script, from the stdin ``source``,
    where a default is expressible: ``cleanup/stale-pids.py`` and ``cleanup/stale-workflow.py``
    test "not ``compact``", and ``mcp/indexing-wait.py`` names the two sources it skips. Under
    either shape an unrecognised future source keeps a defined behaviour instead of vanishing.

    This pins the *rule*, not the current matcher set, so it keeps meaning as hooks are added.
    A deliberate exception must be listed in ``_ALLOWED`` with its reason.
    """

    #: Registrations permitted to carry a source matcher, mapped to why. Empty on purpose:
    #: every SessionStart hook currently resolves its own scope from stdin.
    _ALLOWED: dict[str, str] = {}

    #: Every SessionStart source this machine has produced. A matcher naming any of them is
    #: enumerating sources, whatever else it also says.
    #:
    #: ``clear`` was added by ticket 17 and is the reason this tuple should be read as a
    #: floor rather than a census. It was missing while the comment above claimed
    #: completeness, because the tuple was derived from ``panther_ivy/.observability/``,
    #: which holds **zero** ``clear`` rows -- a window artifact (that corpus spans one week;
    #: 173 of the 230 ``clear``-bearing files in ``~/.claude/debug/`` are March--April and
    #: exactly one falls in September) rather than a blind recorder. Machine-wide the debug
    #: corpus counts ``clear`` **697** against ``compact`` 378 and ``resume`` 53, and the
    #: 2.1.268 binary carries the literal ``SessionStart hooks after /clear aborted:``.
    #:
    #: The lesson is the one the negative-gate rule below already encodes: a positive
    #: enumeration is wrong the moment the runtime grows a value, and the corpus you derive
    #: it from may simply not have been recording when that value was last used.
    _KNOWN_SOURCES = ("startup", "compact", "resume", "fork", "clear")

    def test_no_session_start_matcher_enumerates_sources(self) -> None:
        config = _load_hooks_json()
        offenders = []
        for matcher, command in _iter_hook_entries(config, "SessionStart"):
            if not matcher:
                continue
            rel = _script_path_from_command(command) or command
            if rel in self._ALLOWED:
                continue
            if any(source in matcher for source in self._KNOWN_SOURCES):
                offenders.append(f"{rel}: matcher {matcher!r}")

        assert not offenders, (
            "SessionStart scoping must live in the script, not in a hooks.json matcher "
            "(wayfinder map #4, ticket 16). A matcher that enumerates sources silently drops "
            "every value Claude Code adds later -- that is how `fork` was lost. Read the "
            "source from stdin and express the default, following "
            "`cleanup/stale-pids.py::_is_new_session`. If an exception is genuinely wanted, "
            "add it to _ALLOWED with its reason.\nOffending registrations:\n  "
            + "\n  ".join(offenders)
        )

    def test_a_session_start_hook_that_skips_a_source_announces_it(self) -> None:
        """A hook that skips a source must still emit, so a skip is not silence.

        Charter 6 of this map inherits workflow navigation's ruling that nothing goes quiet: a
        missing ``[ivy-*]`` line is the only observable signature of a hook that timed out. A
        script returning silently on an unwanted source would be indistinguishable from one
        SIGTERMed at its budget.
        """
        config = _load_hooks_json()
        failures = []
        for _, command in _iter_hook_entries(config, "SessionStart"):
            rel = _script_path_from_command(command)
            if rel is None:
                continue
            body = (PLUGIN_ROOT / rel).read_text(encoding="utf-8")
            if '"source"' not in body:
                continue  # does not branch on source at all
            if "emit_noop(" not in body:
                failures.append(f"{rel}: branches on source but never calls emit_noop")
        assert not failures, (
            "a SessionStart hook that skips a source must announce the skip:\n  "
            + "\n  ".join(failures)
        )


def _git(*args: str) -> str:
    """Run git inside the plugin root and return stdout.

    Every path here is cwd-relative: ``git ls-files`` reports relative to the
    working directory, and ``HEAD:./path`` resolves the same way, so nothing
    needs to know how deeply the plugin nests inside its repository.
    """
    return subprocess.run(
        ["git", *args],
        cwd=PLUGIN_ROOT,
        capture_output=True,
        text=True,
        check=True,
        env=os.environ.copy(),
    ).stdout


def _tracked_paths() -> set[str]:
    """Every path git tracks under the plugin root, relative to that root."""
    return {path for path in _git("ls-files", "-z").split("\0") if path}


def _committed_hooks_json() -> dict:
    """``hooks/hooks.json`` as of HEAD -- the version a fresh clone gets."""
    return json.loads(_git("show", "HEAD:./hooks/hooks.json"))


class TestEveryRegisteredScriptIsTracked:
    def test_committed_hooks_json_registers_no_untracked_script(self) -> None:
        """What HEAD registers, HEAD must also contain.

        ``session/start/check-hook-paths.py`` already warns when a registered
        path is missing, but it tests ``is_file()`` against the *working
        tree*. A script that is present-but-untracked satisfies it, and still
        reaches a fresh clone as a registration pointing at nothing -- so that
        hook is structurally unable to catch this, and no amount of running it
        would have.

        Not hypothetical: ``mcp/unknown-params.py`` and its table
        ``lib/hook_utils/tool_params.py`` were registered in a commit and left
        untracked for 23 commits, and no session ever warned.

        **Both sides are read from HEAD, deliberately.** Registering a hook in
        the working tree before adding its script is ordinary in-progress
        work; failing on that would make this test red in every developer's
        worktree, which is the same noise that rules the runtime hook out of
        doing this job. Only a *commit* promising a script it does not carry
        is a defect.
        """
        try:
            tracked = _tracked_paths()
            committed = _committed_hooks_json()
        except (OSError, subprocess.CalledProcessError) as exc:  # pragma: no cover
            pytest.skip(f"plugin root is not a usable git checkout: {exc}")

        registered = set(_registered_events_by_script(committed))
        untracked = sorted(registered - tracked)
        assert not untracked, (
            "HEAD's hooks.json registers scripts HEAD does not track, so a "
            "fresh clone gets a registration pointing at a file that is not "
            "there:\n  " + "\n  ".join(untracked)
        )
