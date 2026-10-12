"""The plugin reads /tmp/ivy-session-<hash>.id with its own hash rule.

The rule must match the engine's ``workspace_hash`` byte for byte, or the two
sides read different files for the same workspace. The engine is imported
here, in tests, only to pin that; hooks never import it (ADR-0002).
"""

import sys
from pathlib import Path

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

_HOOK_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1] / "hooks" / "scripts")
sys.path.insert(0, _HOOK_SCRIPTS_DIR)

from lib.hook_utils.session import read_workspace_session_file, workspace_hash  # noqa: E402


@pytest.mark.parametrize(
    "root",
    ["/tmp/ws", "/Users/someone/PANTHER/panther_ivy", "/a/path/with spaces/and-ünicode"],
)
def test_hash_rule_matches_the_engine(root):
    engine = _parity.import_engine("ivy_lsp.infra.observability.session")
    assert workspace_hash(root) == engine.workspace_hash(root)


def test_reads_the_file_the_hash_names(tmp_path):
    root = "/some/workspace"
    (tmp_path / f"ivy-session-{workspace_hash(root)}.id").write_text("sess-42\n")
    assert read_workspace_session_file(root, session_dir=str(tmp_path)) == "sess-42"
    assert read_workspace_session_file("/other", session_dir=str(tmp_path)) is None
    (tmp_path / f"ivy-session-{workspace_hash('/empty')}.id").write_text("  \n")
    assert read_workspace_session_file("/empty", session_dir=str(tmp_path)) is None
