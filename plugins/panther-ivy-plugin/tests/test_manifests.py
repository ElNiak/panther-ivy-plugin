"""Validate structural correctness of plugin manifests and configuration files.

These tests ensure that plugin.json, hooks.json, .mcp.json, and the sibling
.lsp.json all have the required fields and that referenced file paths exist.
"""

import json
import subprocess
from pathlib import Path

import pytest

from tests._launchers import PLUGIN_ROOT, stand_in, uv_naming
from tests._shared_helpers import script_path_from_command

pytestmark = pytest.mark.unit


# ===================================================================
# plugin.json
# ===================================================================


class TestPluginJson:
    """Validate .claude-plugin/plugin.json has required fields."""

    def test_plugin_json_exists(self, plugin_root):
        path = plugin_root / ".claude-plugin" / "plugin.json"
        assert path.is_file(), f"plugin.json not found at {path}"

    def test_required_fields_present(self, plugin_root):
        path = plugin_root / ".claude-plugin" / "plugin.json"
        data = json.loads(path.read_text())

        assert "name" in data, "plugin.json missing 'name' field"
        assert "version" in data, "plugin.json missing 'version' field"
        assert "description" in data, "plugin.json missing 'description' field"

    def test_name_is_nonempty_string(self, plugin_root):
        data = json.loads(
            (plugin_root / ".claude-plugin" / "plugin.json").read_text()
        )
        assert isinstance(data["name"], str) and len(data["name"]) > 0

    def test_version_looks_like_semver(self, plugin_root):
        data = json.loads(
            (plugin_root / ".claude-plugin" / "plugin.json").read_text()
        )
        version = data["version"]
        parts = version.split(".")
        assert len(parts) >= 2, f"Version '{version}' should be semver-like (X.Y or X.Y.Z)"
        for part in parts:
            assert part.isdigit(), f"Version part '{part}' is not numeric"

    def test_user_config_holds_only_options_that_reach_a_consumer(self, plugin_root):
        """Statusline Repair ticket 15: every option is wired or deleted.

        ``statusline_mode`` and ``statusline_debug`` are gone (ticket 07 Q1):
        the renderer runs as the user's own ``statusLine`` command, which no
        option can reach, so its two environment variables are its only
        configuration.
        """
        data = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())
        assert set(data["userConfig"]) == {
            "log_level",
            "enable_serena",
            "force_reinstall",
            "observability_enabled",
            "observability_log_level",
            "injection_mirror",
            "enable_knowledge_capture",
            "enable_ticket_claim",
            "session_folders_cap_gb",
            "starting_workspace",
            "startup_wait_seconds",
            "performance_profile",
            "tool_timeout_scale",
            "enable_rfc_offline",
            "enable_prewarm_model",
            "enable_prewarm_graph",
        }

    def test_the_performance_profile_is_a_closed_choice_that_defaults_to_balanced(
        self, plugin_root
    ):
        """The launchers read the member when they start a server.

        A server already running keeps the counts it started with, so the
        description promises a change only from the next session start.
        """
        data = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())
        option = data["userConfig"]["performance_profile"]
        assert option["title"] == "Performance Profile"
        assert option["type"] == "string"
        assert option["options"] == ["low", "balanced", "high"]
        assert option["default"] == "balanced"
        assert option["sensitive"] is False
        assert option["description"] == (
            "How much parallel work each server the plugin starts may do: low, balanced or "
            "high. balanced, the default, sets nothing, so each server keeps its own defaults. "
            "low does less at once, which suits a busy machine or many open sessions; high does "
            "more at once, which suits one session on an idle machine. A count already set in "
            "its own environment variable (IVY_LSP_FAST_INDEX_WORKERS, IVY_LSP_PARSE_WORKERS, "
            "IVY_LSP_BULK_WORKERS, IVY_LSP_COMPILE_WORKERS, IVY_LSP_MAX_CONCURRENT_TOOLS) wins "
            "for that count. A change applies from the next session start."
        )

    def test_the_startup_wait_can_only_shorten_the_wait(self, plugin_root):
        """Claude Code's setters refuse a number outside ``min``/``max``, so 10 is the longest
        wait the option can set; a longer one is the environment variable's, and the description
        is where a user learns that and that 0 switches the wait off.
        """
        data = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())
        option = data["userConfig"]["startup_wait_seconds"]
        assert option["title"] == "Startup Wait (seconds)"
        assert option["type"] == "number"
        assert (option["default"], option["min"], option["max"]) == (10, 0, 10)
        assert option["sensitive"] is False
        assert option["description"] == (
            "How long, in seconds, a session start waits for this session's Ivy MCP server to "
            "be ready, from 0 to 10. The wait usually ends at this limit, because the semantic "
            "model takes minutes to build. 0 switches the wait off: nothing waits at session "
            "start, and the ivy-tools checks judge the server at the first ivy-tools call. "
            "Fractions are allowed. A change applies at the next session start. A longer wait, "
            "up to 25 seconds, is set with the environment variable IVY_LSP_INDEX_TIMEOUT, which "
            "decides before this option."
        )

    def test_the_tool_budget_scale_can_only_stretch_the_budgets(self, plugin_root):
        """Claude Code's setters refuse a number outside ``min``/``max``, so the option can
        only stretch the budgets, up to ten times. The launchers read it when they start a
        server, so the description promises a change only at each server's next start, and
        it says the default ``ivy_verify`` call's 120 s is the caller's, not this option's.
        """
        data = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())
        option = data["userConfig"]["tool_timeout_scale"]
        assert option["title"] == "Tool Budget Scale"
        assert option["type"] == "number"
        assert (option["default"], option["min"], option["max"]) == (1, 1, 10)
        assert option["sensitive"] is False
        assert option["description"] == (
            "How many times longer every ivy-tools call may run before its server stops it, "
            "from 1 to 10. 1, the default, sets nothing, so the variable "
            "IVY_LSP_TOOL_TIMEOUT_SCALE or the tool_timeout_scale key in .ivy-lsp.yaml decides. "
            "Fractions are allowed. Raise it on a slow or busy machine. The variable, when set, "
            "decides before this option; this option decides before .ivy-lsp.yaml. A change "
            "applies at each server's next start; until every server has restarted, a server "
            "may warn that another serves different tool budgets. It does not change the 120 "
            "seconds a default ivy_verify call is given: that is the call's own timeout "
            "argument."
        )

    def test_rfc_offline_mode_is_off_by_default_and_says_what_it_refuses(self, plugin_root):
        """The engine's mode serves a cached RFC at any age and refuses the rest, search
        included. The launchers read the option when they start a server, so a change
        applies at the next server start, and under ADR 0005 the old variable can turn the
        mode on but, while the option is on, not off.
        """
        data = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())
        option = data["userConfig"]["enable_rfc_offline"]
        assert option["title"] == "RFC Offline Mode"
        assert option["type"] == "boolean"
        assert option["default"] is False
        assert option["sensitive"] is False
        assert option["description"] == (
            "Fetch no RFC from the network. Every ivy-tools call that needs an RFC's text or "
            "record is served from the cache, whatever the cached copy's age, or from a local "
            "file; an RFC in neither is refused with an error that names this mode, and RFC "
            "search is unavailable. Off by default. The variable IVY_LSP_RFC_OFFLINE=1 also "
            "turns it on; while this option is on, the variable cannot turn it off. A change "
            "applies at the next server start."
        )

    def test_model_pre_warm_is_off_by_default_and_says_where_the_build_moves(
        self, plugin_root
    ):
        """Off, the model is built at the first ivy-tools call that needs it.

        That call waits for it or is asked to retry, so the description promises no
        call never builds it. Off is the default: the
        MCP server then loads its stored indexes at the first call that needs them,
        unless one cannot vouch for the start, which pre-warms as before. The
        launchers read the option when they start a server, and under ADR 0005 the
        old variable can turn the stage on but, while the option is on, not off.
        """
        data = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())
        option = data["userConfig"]["enable_prewarm_model"]
        assert option["title"] == "Pre-warm the Semantic Model"
        assert option["type"] == "boolean"
        assert option["default"] is False
        assert option["sensitive"] is False
        assert option["description"] == (
            "Build each server's semantic model in the background when the server "
            "starts, before any ivy-tools call asks for it; on, the ivy-tools MCP "
            "server also loads its stored indexes at start. Off by default: the MCP "
            "server loads its stored indexes at the first call that needs them, "
            "unless one is out of date or was built by another engine, which "
            "pre-warms as before, and the first ivy-tools call that needs the model "
            "starts its build, and waits for it or is asked to retry; the status bar "
            "reads model:off. The variable IVY_LSP_PREWARM_MODEL=1 also turns it on; "
            "while this option is on, the variable cannot turn it off. A change "
            "applies at the next server start."
        )

    def test_graph_pre_warm_is_off_by_default_and_names_the_one_server_it_acts_on(
        self, plugin_root
    ):
        """Only the MCP server pre-warms a requirement graph; the language server's sidecar
        reads the model flag alone, so the description says the option acts on one server.
        Off is the default.
        """
        data = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())
        option = data["userConfig"]["enable_prewarm_graph"]
        assert option["title"] == "Pre-warm the Requirement Graph"
        assert option["type"] == "boolean"
        assert option["default"] is False
        assert option["sensitive"] is False
        assert option["description"] == (
            "Build the ivy-tools MCP server's requirement graph in the background "
            "when it starts; on, it also loads its stored indexes at start. Off by "
            "default: the first ivy-tools call that needs the graph loads the stored "
            "indexes and starts its build, and waits for it or is asked to retry; a "
            "start whose stored index is out of date or was built by another engine "
            "pre-warms as before. Only the MCP server pre-warms a graph; the language "
            "server has none. The variable IVY_LSP_PREWARM_GRAPH=1 also turns it on; "
            "while this option is on, the variable cannot turn it off. A change "
            "applies at the next server start."
        )

    def test_the_starting_workspace_is_a_free_string_that_is_empty_by_default(self, plugin_root):
        """Groups are defined per workspace root, so the option offers no closed choice.

        An empty default is what a server block's placeholder renders while nothing is
        stored, and the description is where a user learns that empty means every file.
        """
        data = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())
        option = data["userConfig"]["starting_workspace"]
        assert option["title"] == "Starting Workspace"
        assert option["type"] == "string"
        assert option["default"] == ""
        assert "options" not in option
        assert option["sensitive"] is False
        assert option["description"] == (
            "The workspace a session starts with when it has chosen none of its own: the name "
            "of a group that the workspace root's `.ivyworkspace` file defines. Empty by "
            "default, which means none: such a session starts with no workspace, which means "
            "every file. A session that has chosen a workspace, or cleared its choice, keeps "
            "that across its launches and does not read this option. A name the workspace root "
            "does not define counts as none. The option is the same for every session of one "
            "user. `IVY_STARTING_WORKSPACE`, when it is set and not blank, decides before it. "
            "A change applies to sessions started after it."
        )

    def test_the_folder_cap_declares_its_range_and_says_a_removal_is_permanent(
        self, plugin_root
    ):
        """Claude Code's setters refuse a number outside ``min``/``max``.

        The range is therefore what keeps a slip of the hand from removing
        every Session folder older than a day, and the description is the one
        place a user is told that a removal cannot be undone.
        """
        data = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())
        option = data["userConfig"]["session_folders_cap_gb"]
        assert option["title"] == "Session Folders Cap (GB)"
        assert option["type"] == "number"
        assert (option["default"], option["min"], option["max"]) == (10, 1, 1000)
        assert option["sensitive"] is False
        assert option["description"] == (
            "The size, in gigabytes, that the Session folders of one workspace root may reach "
            "together (1 GB = 1,000,000,000 bytes). At each session start, while they exceed "
            "it, the plugin removes whole Session folders of other sessions, the least "
            "recently written first. A removal is permanent: the folder's logs, records and "
            "answered questions go with it. The current session's folder and any folder "
            "written in the last 24 hours are never removed. Fractions are allowed. A change "
            "applies at the next session start."
        )

    def test_ticket_claim_is_off_by_default_and_says_what_it_reads(self, plugin_root):
        """The description says what the option gates: the files read, the join and the notice."""
        data = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())
        option = data["userConfig"]["enable_ticket_claim"]
        assert option["title"] == "Enable Ticket Claim"
        assert option["type"] == "boolean"
        assert option["default"] is False
        assert option["sensitive"] is False
        assert option["description"] == (
            "Record which tickets of a `.scratch/` tracker this session holds. When on, a hook "
            "reads the header of every `.scratch/<map>/issues/*.md` under the nearest directory, "
            "from the session's own upward, that holds a `.scratch/<map>/map.md`. It records in "
            "the session's statusline cache each ticket whose `Status:` is `open` or `claimed` "
            "and whose `Claimed:` line carries this session's full id, and it says so when an "
            "edit writes a `Claimed:` line without that id. Off by default: nothing is scanned "
            "or recorded. A change applies from the next session start."
        )

    def test_knowledge_capture_is_on_by_default_and_says_when_a_change_applies(self, plugin_root):
        """A hook reads the option each time it runs, from the environment it was started with.

        Whether a value stored in the middle of a session reaches that session's
        next hook run is not known, so the description promises only what holds
        either way: the next session start.
        """
        data = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())
        option = data["userConfig"]["enable_knowledge_capture"]
        assert option["title"] == "Enable Knowledge Capture"
        assert option["type"] == "boolean"
        assert option["default"] is True
        assert "On by default" in option["description"]
        assert "next session start" in option["description"]

    def test_force_reinstall_says_where_it_has_no_effect(self, plugin_root):
        """Ticket 16 ruling 1: the option acts only on the local-source ``uvx`` branch."""
        data = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())
        description = data["userConfig"]["force_reinstall"]["description"]
        assert ".venv" in description
        assert "remote" in description

    def test_the_plugin_ships_no_settings_json(self, plugin_root):
        """Ticket 14: a plugin ``settings.json`` honours only ``agent`` and
        ``subagentStatusLine``, so its ``env`` block reached nothing. The file held
        only that block and was deleted (ticket 15 site 5); a plugin option reaches
        a hook as ``CLAUDE_PLUGIN_OPTION_<KEY>`` and a server by placeholder.
        """
        assert not (plugin_root / "settings.json").exists()


# ===================================================================
# hooks.json
# ===================================================================


class TestHooksJson:
    """Validate hooks/hooks.json structure and referenced scripts."""

    REGISTERED_EVENTS = {
        "PreToolUse", "PostToolUse", "PostToolUseFailure",
        "SessionStart", "SessionEnd",
        "Stop", "SubagentStart", "SubagentStop",
        "PreCompact", "UserPromptSubmit", "UserPromptExpansion",
        "Notification", "PermissionRequest",
    }

    def test_hooks_json_exists(self, plugin_root):
        path = plugin_root / "hooks" / "hooks.json"
        assert path.is_file(), f"hooks.json not found at {path}"

    def test_valid_event_names(self, plugin_root, monkeypatch):
        monkeypatch.syspath_prepend(str(plugin_root / "hooks" / "scripts"))
        from lib.hook_utils.io import VALID_EVENT_NAMES

        data = json.loads(
            (plugin_root / "hooks" / "hooks.json").read_text()
        )
        assert "hooks" in data, "hooks.json missing top-level 'hooks' key"
        for event_name in data["hooks"]:
            assert event_name in self.REGISTERED_EVENTS, (
                f"hooks.json registers '{event_name}', a valid event that "
                "REGISTERED_EVENTS does not name: add it there."
                if event_name in VALID_EVENT_NAMES
                else f"hooks.json registers '{event_name}', which is not an "
                "event name hook_utils/io.py knows."
            )

    def test_all_expected_events_present(self, plugin_root):
        data = json.loads(
            (plugin_root / "hooks" / "hooks.json").read_text()
        )
        for event_name in self.REGISTERED_EVENTS:
            assert event_name in data["hooks"], (
                f"Expected event '{event_name}' not found in hooks.json"
            )

    def test_script_paths_reference_existing_files(self, plugin_root):
        """Every hook command references a script via
        ``${CLAUDE_PLUGIN_ROOT}/hooks/scripts/<name>.{py,sh}`` — verify those
        files exist relative to the plugin root.
        """
        data = json.loads(
            (plugin_root / "hooks" / "hooks.json").read_text()
        )
        for event_name, entries in data["hooks"].items():
            for entry in entries:
                hooks_list = entry.get("hooks", [])
                for hook in hooks_list:
                    command = hook.get("command", "")
                    relative = script_path_from_command(command)
                    if relative is not None:
                        script_path = plugin_root / relative
                        assert script_path.is_file(), (
                            f"Hook script not found: {script_path} "
                            f"(referenced in {event_name} hook)"
                        )

    def test_hooks_have_type_and_command_or_prompt(self, plugin_root):
        """Each hook entry must have 'type' and either 'command' or 'prompt'."""
        data = json.loads(
            (plugin_root / "hooks" / "hooks.json").read_text()
        )
        for event_name, entries in data["hooks"].items():
            for entry in entries:
                for hook in entry.get("hooks", []):
                    assert "type" in hook, (
                        f"Hook in {event_name} missing 'type' field"
                    )
                    if hook["type"] == "prompt":
                        assert "prompt" in hook, (
                            f"Prompt hook in {event_name} missing 'prompt' field"
                        )
                    else:
                        assert "command" in hook, (
                            f"Hook in {event_name} missing 'command' field"
                        )

    def test_hooks_have_timeout(self, plugin_root):
        """Each command hook entry should have a 'timeout' field."""
        data = json.loads(
            (plugin_root / "hooks" / "hooks.json").read_text()
        )
        for event_name, entries in data["hooks"].items():
            for entry in entries:
                for hook in entry.get("hooks", []):
                    if hook.get("type") == "prompt":
                        continue  # Prompt hooks don't need timeouts
                    assert "timeout" in hook, (
                        f"Hook in {event_name} missing 'timeout' field"
                    )
                    assert isinstance(hook["timeout"], int), (
                        f"Hook timeout in {event_name} should be an integer"
                    )


# ===================================================================
# .mcp.json
# ===================================================================


class TestMcpJson:
    """Validate .mcp.json has the ivy-tools MCP server entry."""

    def test_mcp_json_exists(self, plugin_root):
        path = plugin_root / ".mcp.json"
        assert path.is_file(), f".mcp.json not found at {path}"

    def test_has_ivy_tools_server(self, plugin_root):
        data = json.loads((plugin_root / ".mcp.json").read_text())
        assert "mcpServers" in data, ".mcp.json missing 'mcpServers' key"
        assert "ivy-tools" in data["mcpServers"], (
            ".mcp.json missing 'ivy-tools' entry in mcpServers"
        )

    def test_ivy_tools_has_command(self, plugin_root):
        data = json.loads((plugin_root / ".mcp.json").read_text())
        server = data["mcpServers"]["ivy-tools"]
        assert "command" in server, "ivy-tools server missing 'command' field"
        assert "args" in server, "ivy-tools server missing 'args' field"

    def test_start_script_exists(self, plugin_root):
        """The start script referenced in .mcp.json args should exist."""
        data = json.loads((plugin_root / ".mcp.json").read_text())
        server = data["mcpServers"]["ivy-tools"]
        for arg in server.get("args", []):
            if "${CLAUDE_PLUGIN_ROOT}" in arg:
                relative = arg.split("${CLAUDE_PLUGIN_ROOT}/", 1)[1]
                script_path = plugin_root / relative
                assert script_path.is_file(), (
                    f"MCP start script not found: {script_path}"
                )

    def test_no_server_block_declares_claude_session_id(self, plugin_root):
        """An ``env`` entry replaces the variable the server would inherit.

        Claude Code hands an MCP server its id as ``CLAUDE_CODE_SESSION_ID``, and
        the session-id resolver skips an empty value, so a ``CLAUDE_SESSION_ID``
        entry here does nothing but hide the value the user's shell exports.
        """
        data = json.loads((plugin_root / ".mcp.json").read_text())
        declaring = [
            name
            for name, server in data["mcpServers"].items()
            if "CLAUDE_SESSION_ID" in server.get("env", {})
        ]
        assert (
            declaring == []
        ), f"server blocks declaring CLAUDE_SESSION_ID in .mcp.json: {declaring}"


# ===================================================================
# .lsp.json (unified plugin)
# ===================================================================


class TestLspJson:
    """Validate the .lsp.json configuration in the unified plugin."""

    def test_lsp_json_exists(self, ivy_lsp_root):
        path = ivy_lsp_root / ".lsp.json"
        assert path.is_file(), f".lsp.json not found at {path}"

    def test_has_ivy_language_entry(self, ivy_lsp_root):
        data = json.loads((ivy_lsp_root / ".lsp.json").read_text())
        assert "ivy" in data, ".lsp.json missing 'ivy' language server entry"

    def test_extension_to_language_mapping(self, ivy_lsp_root):
        """The .lsp.json must map .ivy extension to the 'ivy' language."""
        data = json.loads((ivy_lsp_root / ".lsp.json").read_text())
        ivy_config = data["ivy"]
        assert "extensionToLanguage" in ivy_config, (
            ".lsp.json ivy entry missing 'extensionToLanguage'"
        )
        ext_map = ivy_config["extensionToLanguage"]
        assert ".ivy" in ext_map, (
            "extensionToLanguage missing '.ivy' key"
        )
        assert ext_map[".ivy"] == "ivy", (
            f"Expected .ivy -> 'ivy', got .ivy -> '{ext_map['.ivy']}'"
        )

    def test_has_command_and_args(self, ivy_lsp_root):
        data = json.loads((ivy_lsp_root / ".lsp.json").read_text())
        ivy_config = data["ivy"]
        assert "command" in ivy_config, ".lsp.json ivy entry missing 'command'"
        assert "args" in ivy_config, ".lsp.json ivy entry missing 'args'"

    def test_the_ivy_server_declares_no_workspace_hint(self, ivy_lsp_root):
        """The launcher exports ``IVY_WORKSPACE_ROOT`` on every launch, and the
        engine's workspace detection reads that before the hint, so a hint
        declared here is never read.
        """
        data = json.loads((ivy_lsp_root / ".lsp.json").read_text())
        env = data["ivy"].get("env", {})
        assert "IVY_LSP_WORKSPACE_HINT" not in env, (
            f".lsp.json ivy env declares IVY_LSP_WORKSPACE_HINT: "
            f"{env['IVY_LSP_WORKSPACE_HINT']!r}"
        )


# ===================================================================
# Every server, of both files
# ===================================================================


def _servers(root: Path) -> dict[str, dict]:
    """Every server that the plugin declares, by its name."""
    declared = json.loads((root / ".mcp.json").read_text())["mcpServers"]
    return declared | json.loads((root / ".lsp.json").read_text())


@pytest.mark.parametrize("name", _servers(PLUGIN_ROOT))
def test_a_startup_file_of_bash_writes_nothing_on_a_servers_channel(tmp_path, name):
    """A server's standard output is its protocol channel, and BASH_ENV names a file that
    a plain bash reads first."""
    server = _servers(PLUGIN_ROOT)[name]
    startup = tmp_path / "startup.sh"
    startup.write_text("echo noise\n")
    serena = tmp_path / "panther/plugins/services/testers/panther_ivy/submodules/panther-serena"
    (serena / "src" / "serena").mkdir(parents=True)
    for program in (tmp_path / "bin" / "uvx", serena / ".venv" / "bin" / "serena-mcp-server"):
        stand_in(program, tmp_path / "server-env")
        program.write_text(program.read_text() + "echo served\n")
    stand_in(serena / ".venv" / "bin" / "ivy_lsp", tmp_path / "engine-env")
    for folder in ("home", "logs", "tmp"):
        (tmp_path / folder).mkdir()

    arguments = [part.replace("${CLAUDE_PLUGIN_ROOT}", str(PLUGIN_ROOT)) for part in server["args"]]
    done = subprocess.run(
        [server["command"], *arguments],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, cwd=tmp_path,
        env={
            "PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin:{uv_naming(tmp_path / 'uv')}",
            "HOME": str(tmp_path / "home"),
            "TMPDIR": str(tmp_path / "tmp"),
            "IVY_LSP_LOG_DIR": str(tmp_path / "logs"),
            "IVY_WORKSPACE_ROOT": str(tmp_path),
            "CLAUDE_PLUGIN_OPTION_ENABLE_SERENA": "true",
            "BASH_ENV": str(startup),
        },
    )
    assert done.stdout == "served\n", done.stderr
