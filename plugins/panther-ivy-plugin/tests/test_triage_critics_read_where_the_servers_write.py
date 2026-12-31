"""The two triage critics look for a server's files where the servers write them.

A critic that looks in another folder finds nothing, and reads that as evidence about
the server. Triage-ops says where each file is; the two prompts name the same places,
and so does the toolkit's error reference, which sends nobody to delete one.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from tests._parity import assert_quotes_the_engine, engine_messages, require_engine

pytestmark = pytest.mark.unit

SKILLS = Path(__file__).resolve().parent.parent / "skills"
PROMPTS = SKILLS / "ivy" / "references" / "critic_prompts"
ERRORS = SKILLS / "ivy-toolkit" / "references" / "error-reference.md"

SESSION_FOLDER = (
    "`$IVY_OBSERVABILITY_DIR/sessions/<session id>/`",
    "`<workspace root>/.observability/sessions/<session id>/`",
)
LOG = "`ivy-<mode>-<timestamp>-<pid>.log`"
PID = "`<mode>-<wshash>-<session id>-<pid>.pid`"
PORT = "`${IVY_LSP_RUNTIME_DIR:-/tmp}/ivy-mcp-<wshash>.port`"
NO_SESSION = "`${IVY_LSP_LOG_DIR:-/tmp}`"
#: The id came from the shared hint file, so it may be another session's.
BORROWED_ID = "`(source: session file)`"


def _allowed(name: str) -> str:
    text = (PROMPTS / name).read_text(encoding="utf-8")
    return " ".join(text.split("<allowed_tools>")[1].split("</allowed_tools>")[0].split())


@pytest.mark.parametrize("prompt", ["g7_triage_diag.md", "g8_triage_verify.md"])
def test_a_triage_critic_is_told_where_each_file_is(prompt: str) -> None:
    allowed = _allowed(prompt)
    procedure = (SKILLS / "triage-ops" / "SKILL.md").read_text(encoding="utf-8")
    for place in (*SESSION_FOLDER, LOG, PID, PORT):
        assert place in allowed, place
        assert place in procedure, f"triage-ops names another place than {place}"
    assert f"A server started with no session logs in {NO_SESSION} and writes no PID file" in allowed
    borrowed = (
        f"One whose log says {BORROWED_ID} took its session id from the shared hint file, which names the "
        "last session to start in the workspace: it logs in that session's Session folder, which may not "
        "be its own session's, and writes no PID file"
    )
    assert borrowed in allowed


@pytest.mark.parametrize("prompt", ["g7_triage_diag.md", "g8_triage_verify.md"])
def test_a_triage_critic_is_sent_to_no_file_that_nothing_writes(prompt: str) -> None:
    text = (PROMPTS / prompt).read_text(encoding="utf-8")
    assert "Session folder" in text
    for gone in ("ivy-mcp-*.pid", "/tmp/ivy-*.pid", "/tmp/ivy-*.log"):
        assert gone not in text, gone


def test_the_launcher_writes_what_the_prompts_name() -> None:
    launcher = (SKILLS.parent / "scripts" / "start-ivy-server.sh").read_text(encoding="utf-8")
    for line in (
        '_PID_PREFIX="${MODE}-${_WS_HASH}-${_SESSION_TAG}"',
        '_OWN_PID_FILE="$SESSION_LOG_DIR/${_PID_PREFIX}-$$.pid"',
        'open_log "${SESSION_LOG_DIR}/ivy-${MODE}-${_IVY_LOG_TS}-$$.log"',
        '_IVY_LOG_DIR="${IVY_LSP_LOG_DIR:-/tmp}"',
        'if [ "$_SESSION_ID_SOURCE" = "session file" ]; then\n    _SESSION_TAG="unknown"\n',
        'if [ "$_SESSION_TAG" != "unknown" ]; then\n        _OWN_PID_FILE=',
        'if (umask 077 && echo $$ > "$_OWN_PID_FILE") 2>/dev/null; then',
        'log "Session id resolved: ${IVY_SESSION_ID} (source: ${_SESSION_ID_SOURCE})"',
        "came from the shared hint file, which names the last session to start in this workspace; "
        "it names the log folder only",
    ):
        assert line in launcher, line


def test_the_triage_texts_put_each_pid_file_in_its_own_sessions_folder() -> None:
    procedure = (SKILLS / "triage-ops" / "SKILL.md").read_text(encoding="utf-8")
    runbook = (SKILLS / "triage-ops" / "references" / "full-health-check.md").read_text(encoding="utf-8")
    for text in (procedure, runbook):
        words = " ".join(text.split())
        for gone in ("every session on the machine", "shared directory", "shared PID directory"):
            assert gone not in words, gone
    assert "The folders of this root's other sessions are listed too" in " ".join(procedure.split())
    assert "each in its own session's folder" in runbook
    deleters = next(line for line in procedure.splitlines() if line.startswith("- **PID files:** `<mode>"))
    for owner in ("the server as it exits", "`mcp/health.py`", "`cleanup/stale-pids.py`", "`cleanup/ivy-lsp.py`"):
        assert owner in deleters, owner
    assert "and the launcher." in deleters
    assert "removes the PID files of this root's dead servers" in procedure
    assert "the dead PID files of every session of this root" in " ".join(procedure.split())
    assert "never an `rm` of these files" in runbook
    assert "sweep removes them; `rm` no PID file by hand: other sessions' live servers have theirs too" in runbook


def _step_2() -> str:
    procedure = (SKILLS / "triage-ops" / "SKILL.md").read_text(encoding="utf-8")
    return procedure.split("\n#### Step 2: Trigger restart\n", 1)[1].split("\n#### ", 1)[0]


def test_the_procedure_makes_the_request_that_starts_a_language_server_again() -> None:
    (line,) = [line for line in _step_2().splitlines() if line.startswith("- For LSP:")]
    assert 'make that request yourself, `LSP(operation="documentSymbol"' in line
    agent = (SKILLS.parent / "agents" / "ivy-triage-agent.md").read_text(encoding="utf-8")
    assert "\n  - LSP\n" in agent


def test_claude_codes_own_start_of_a_server_needs_no_yes() -> None:
    procedure = (SKILLS / "triage-ops" / "SKILL.md").read_text(encoding="utf-8")
    gate = " ".join(procedure.split("### Phase 3 — Fix", 1)[1].split("</HARD-GATE>", 1)[0].split())
    assert "Do NOT trigger an MCP/LSP restart without the user's explicit yes" in gate
    assert "Claude Code's own start of a server that has exited" in gate and "is not such a restart" in gate


def test_the_texts_agree_on_what_starts_the_mcp_server_again() -> None:
    errors = (SKILLS / "ivy-toolkit" / "references" / "error-reference.md").read_text(encoding="utf-8")
    recovery = errors.split("\n## 8. MCP Server Unreachable\n", 1)[1].split("\n## ", 1)[0]
    lines = _step_2().splitlines()
    (interactive,) = [s for s in lines if s.startswith("- **Interactive session:**")]
    (headless,) = [s for s in lines if s.startswith("- **Headless session**")]
    assert "Claude Code does not start it again" in interactive
    assert "Claude Code starts a new one for the next ivy-tools call, once" in headless
    assert "In an interactive session Claude Code does not start an ended" in recovery
    assert "In a headless session (`claude -p`) step 1's call also makes" in recovery
    assert "makes Claude Code start a server that has exited again, once" in recovery
    for text in (_step_2(), recovery):
        assert "Claude Code" in text and "makes no further attempt" in text and "`/mcp`" in text
        assert "not** respawn" not in text


def test_a_missing_tool_is_neither_tried_again_nor_searched_for() -> None:
    """The next step for a missing tool is the user's ``/mcp``, never a second call."""
    procedure = (SKILLS / "triage-ops" / "SKILL.md").read_text(encoding="utf-8")
    step_0 = procedure.split("\n### Step 0", 1)[1].split("\n### Phase 1", 1)[0]
    rule = " ".join(step_0.split("**A missing tool.**", 1)[1].split())
    for part in (
        "In an interactive session Claude Code does not start an ended MCP server again",
        "answers `No such tool available` and that the server has disconnected",
        "Only the user can bring the tools back, with `/mcp`",
        "Until then make no ivy-tools call",
        "do not search for the tool again",
        "**Before Phase 3:** run the other checks of Phase 1",
        "**In Phase 3, or on a dispatch that starts there:** do not go back to Phase 2",
        "**In the review of a health check:** go on from its evidence file",
    ):
        assert part in rule, part
    check_2 = procedure.split("\n#### Check 2", 1)[1].split("\n#### ", 1)[0]
    assert "the server has disconnected, count MCP as down (Step 0)" in check_2
    assert "On `InputValidationError` only the schema is not loaded" in check_2
    assert procedure.count("unless the tool is missing (Step 0)") == 2
    assert "clear the flag (not when the tool is missing, Step 0;" in _step_2()
    assert "quote in `claim` what the call or the `ToolSearch` answered" in procedure
    section = _error_section("8. MCP Server Unreachable")
    assert "so do not repeat the call or search for the tool" in section


def test_the_manual_steps_send_the_reader_to_uvx_only_when_the_launcher_uses_it() -> None:
    procedure = (SKILLS / "triage-ops" / "SKILL.md").read_text(encoding="utf-8")
    steps = " ".join(procedure.split("\nSuggested manual steps:\n", 1)[1].split("```", 1)[0].split())
    assert "Check that uvx is on PATH only when it names uvx or REMOTE" in steps
    launcher = (SKILLS.parent / "scripts" / "start-ivy-server.sh").read_text(encoding="utf-8")
    using = re.findall(r'log "(Using [^"]*)"\n\s*(?:#.*\n\s*)?exec (\S+)', launcher)
    assert len(using) == 6, using
    for line, program in using:
        assert (program == "uvx") == ("uvx" in line or "REMOTE" in line), (line, program)
        assert (program != "uvx") == line.startswith("Using LOCAL ivy-lsp venv"), (line, program)


def test_the_triage_texts_agree_on_what_starts_a_language_server_again() -> None:
    procedure = (SKILLS / "triage-ops" / "SKILL.md").read_text(encoding="utf-8")
    runbook = (SKILLS / "triage-ops" / "references" / "full-health-check.md").read_text(encoding="utf-8")
    restart = procedure.split("\n#### Step 2: Trigger restart\n", 1)[1].split("\n#### ", 1)[0]
    actions = runbook.split("\n## Suggested Actions on failure\n", 1)[1]
    for text, start in ((restart, "- For LSP:"), (actions, "- If Step 2 fails:"), (actions, "- If Step 4 fails:")):
        (line,) = [line for line in text.splitlines() if line.startswith(start)]
        assert "Claude Code starts a crashed" in line and "again at the next LSP request, up to three times" in line, line
        assert "One that stays down comes back with `/reload-plugins` or a fresh session" in line, line
        assert "`/mcp` restarts MCP servers only." in line, line
    server = json.loads((SKILLS.parent / ".lsp.json").read_text(encoding="utf-8"))["ivy"]
    assert not {"restartOnCrash", "maxRestarts"} & server.keys(), "the texts describe Claude Code's defaults"


def test_no_port_is_named_as_the_cause_of_a_dead_server() -> None:
    procedure = (SKILLS / "triage-ops" / "SKILL.md").read_text(encoding="utf-8")
    diagnosis = " ".join(procedure.split("\n### Phase 2", 1)[1].split("\n### Phase 3", 1)[0].split())
    assert "No port explains a dead MCP server: it speaks over stdio and binds none." in diagnosis
    assert "Language Server's sidecar, which asks the system for a free port." in diagnosis
    assert "When no sidecar answers, the MCP server runs the calls itself." in diagnosis
    (causes,) = [line for line in procedure.splitlines() if line.startswith("| MCP | this session's")]
    assert " port" not in causes.lower(), causes
    law = procedure.split("\n## Iron-law binding\n", 1)[1].split("\n## ", 1)[0]
    assert " port" not in law.lower(), "the quick checks read no port"
    prompt = (PROMPTS / "g7_triage_diag.md").read_text(encoding="utf-8")
    assert "confirm it with `nc -z 127.0.0.1 P`" in prompt
    for gone in ("conflict", "in use", "lsof"):
        assert gone not in diagnosis.lower(), gone
    assert "The MCP server has no port; a sidecar gets a free one: no conflict kills either" in prompt
    for text in (procedure, prompt):
        for gone in ("port conflict", "occupied by another process"):
            assert gone not in text.lower(), gone


def test_the_servers_bind_ports_as_the_diagnosis_says() -> None:
    server = json.loads((SKILLS.parent / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["ivy-tools"]
    assert "command" in server and "url" not in server, "a server that is started speaks over stdio"
    sidecar = require_engine("ivy_lsp/mcp/sidecar.py").read_text(encoding="utf-8")
    assert 'sock.bind(("127.0.0.1", 0))' in sidecar


def test_the_mcp_servers_fatal_line_is_the_one_the_diagnosis_names() -> None:
    main = "ivy_lsp/__main__.py"
    assert_quotes_the_engine(SKILLS / "triage-ops" / "SKILL.md", "[MCP-FATAL]", main)


def test_each_stale_port_file_has_the_owner_that_triage_names() -> None:
    procedure = (SKILLS / "triage-ops" / "SKILL.md").read_text(encoding="utf-8")
    owners = " ".join(procedure.split("\n- **Port files** (", 1)[1].split("\n\n", 1)[0].split())
    assert "the sidecar that wrote one removes it on shutdown" in owners
    assert "the hook `mcp/health.py` unlinks this workspace's stale one" in owners
    assert "evidence (the port refuses and the file is past its staleness window)" in owners
    assert "one per workspace; a Language Server's sidecar's." in procedure
    hook = (SKILLS.parent / "hooks" / "scripts" / "mcp" / "health.py").read_text(encoding="utf-8")
    assert "os.unlink(port.port_file)" in hook
    rule = (SKILLS.parent / ".claude" / "rules" / "output-style.md").read_text(encoding="utf-8")
    assert "a sidecar removes its own on shutdown, and `mcp/health.py` unlinks this workspace's stale one" in rule


def _error_section(heading: str) -> str:
    text = ERRORS.read_text(encoding="utf-8").split(f"\n## {heading}\n", 1)[1]
    return " ".join(text.split("\n---\n", 1)[0].split())


def test_the_error_reference_says_where_an_unreachable_servers_files_are() -> None:
    section = _error_section("8. MCP Server Unreachable")
    for place in (
        *SESSION_FOLDER,
        LOG.replace("<mode>", "mcp"),
        PID.replace("<mode>", "mcp"),
        PORT,
        NO_SESSION,
    ):
        assert place in section, place
    assert "`ps -p` on the number inside it, not in its name, says whether the server still runs" in section
    assert "if it fails too, the server is down" in section
    cause = section.split("**Cause:**", 1)[1].split("**Recovery:**", 1)[0]
    assert "an error while the server starts, OOM kill, or the server exiting during a long compilation" in cause
    assert "port" not in cause
    assert "The user reconnects the server with `/mcp`." in section
    assert "is a Language Server's sidecar's (§ 9), not this server's" in section
    assert f"One whose log says {BORROWED_ID} logs in the folder of the last session to start" in section
    assert (
        "Delete none of them: other sessions use the port file, and the plugin's hooks and its launcher "
        "remove the stale ones"
    ) in section
    assert "Delete stale" not in section
    for gone in (
        "port conflicts",
        "HTTP connection",
        "ivy-mcp-<ws_hash>.pid",
        "/tmp/ivy-mcp-",
        "~/.ivy-lsp",
        "ivy-mcp-server.log",
    ):
        assert gone not in section, gone


def test_the_error_reference_says_where_a_sidecars_port_is() -> None:
    section = _error_section("9. Sidecar Delegation Failure")
    assert PORT in section
    own = "`${IVY_LSP_RUNTIME_DIR:-/tmp}/ivy-sidecar-<wshash>-<Claude Code pid>.port`"
    assert f"{own} for this session's own Language Server, which calls go to first" in section
    assert f"{PORT} for the last one to start in the workspace" in section
    assert "/tmp/ivy-mcp-" not in section


def test_the_engine_puts_its_own_pid_in_the_file_the_launcher_named() -> None:
    main = require_engine("ivy_lsp/__main__.py").read_text(encoding="utf-8")
    assert 'pid_path = os.environ.get("IVY_PID_FILE")' in main
    assert "f.write(str(os.getpid()))" in main


def test_the_error_reference_restarts_no_sidecar_from_a_folder() -> None:
    section = _error_section("9. Sidecar Delegation Failure")
    assert "A sidecar of another workspace root is not used: calls run locally." in section
    assert "It is a thread of the Language Server that Claude Code starts: the user starts a fresh session" in section
    assert "the user starts a fresh session in the right folder (a set `IVY_WORKSPACE_ROOT` decides first)" in section
    assert "Restart the sidecar" not in section
    assert "mcp-http-sidecar" in engine_messages("ivy_lsp/mcp/sidecar.py"), "the sidecar is no thread any more"
    assert "Workspace mismatch: ours=%s sidecar=%s" in engine_messages("ivy_lsp/mcp/client.py")


def test_the_engine_writes_the_port_files_that_the_texts_name() -> None:
    client = require_engine("ivy_lsp/mcp/client.py").read_text(encoding="utf-8")
    assert 'f"ivy-mcp-{ws_hash}.port"' in client
    assert '"ivy-sidecar-{ws_hash}-{claude_pid}.port"' in client
    config = ast.parse(require_engine("ivy_lsp/infra/config.py").read_text(encoding="utf-8"))
    rows = [
        [ast.literal_eval(value) for value in node.args]
        for node in ast.walk(config)
        if isinstance(node, ast.Call) and node.args and ast.unparse(node.args[0]) == "'runtime_dir'"
    ]
    assert rows == [["runtime_dir", "str", "IVY_LSP_RUNTIME_DIR", "/tmp"]]
