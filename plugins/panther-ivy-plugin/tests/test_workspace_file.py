"""The hooks' placing helper: the one form a record keeps a subject's file and a cited path in.

``lib/workflow_state/workspace_file.py`` stores a file relative to the Workspace root when it lies
under it and absolute when it lies outside, and places a file given in another form from three
candidates. The engine's record action carries the mirror. Both are held to one table of cases,
``tests/fixtures/workspace_file_cases.json``, which each repository keeps a copy of
(``tests/test_workspace_file_parity.py`` holds the two copies equal).
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

CASES = json.loads((PLUGIN_ROOT / "tests" / "fixtures" / "workspace_file_cases.json").read_text())["cases"]


def _helper():
    return importlib.import_module("lib.workflow_state.workspace_file")


def _build(tmp: Path, case: dict) -> str | None:
    """Build a case's tree under ``tmp`` and return its root, as the writers would pass it."""
    for entry in case["tree"]:
        path = tmp / entry
        if entry.endswith("/"):
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("#lang ivy1.7\n")
    for link, target in case["links"].items():
        (tmp / link).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(tmp / target, tmp / link)
    root = case["root"]
    return str(tmp / root) if root else root


def _fill(text: str | None, tmp: Path) -> str | None:
    return None if text is None else text.replace("{tmp}", str(tmp))


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_each_case_is_placed_and_stored_as_the_table_says(tmp_path: Path, case: dict):
    root = _build(tmp_path, case)
    placed = _helper().place(_fill(case["given"], tmp_path), root)
    assert placed.stored == _fill(case["stored"], tmp_path)
    assert placed.candidate == case["candidate"]
    assert placed.note == _fill(case["note"], tmp_path)


def test_the_table_reaches_every_candidate_and_both_unplaced_reasons():
    assert {c["candidate"] for c in CASES} == {1, 2, 3, None}
    notes = [c["note"] or "" for c in CASES]
    assert any(n == "not placed: no Workspace root" for n in notes)
    assert any(n.startswith("not placed: no file at ") for n in notes)


def test_a_test_given_by_the_writer_decides_what_names_something(tmp_path: Path):
    """A citation is placed through its writer's resolver, not the disk: the test is passed in."""
    (tmp_path / "protocol-testing").mkdir()
    seen: list[str] = []

    def resolves(full: str) -> bool:
        seen.append(full)
        return full.endswith("protocol-testing/bgp/x.ivy")

    placed = _helper().place("bgp/x.ivy", str(tmp_path), test=resolves)
    assert placed.stored == "protocol-testing/bgp/x.ivy"
    assert placed.candidate == 3
    assert seen == [str(tmp_path / "bgp/x.ivy"), str(tmp_path / "protocol-testing/bgp/x.ivy")]


class TestASubject:
    @pytest.fixture
    def root(self, tmp_path: Path) -> str:
        target = tmp_path / "protocol-testing" / "bgp" / "conn.ivy"
        target.parent.mkdir(parents=True)
        target.write_text("#lang ivy1.7\n")
        return str(tmp_path)

    @pytest.mark.parametrize("kind", ["requirement_tag", "file_symbol"])
    def test_a_subject_naming_a_file_has_its_file_placed(self, root: str, kind: str):
        subject = {"kind": kind, "value": "rfc4271:6.8", "file": "bgp/conn.ivy"}
        placed_subject, placed = _helper().place_subject(subject, root)
        assert placed_subject == {"kind": kind, "value": "rfc4271:6.8", "file": "protocol-testing/bgp/conn.ivy"}
        assert placed.note == "placed from 'bgp/conn.ivy' as 'protocol-testing/bgp/conn.ivy'"
        assert subject["file"] == "bgp/conn.ivy", "the asker's subject is not changed in place"

    @pytest.mark.parametrize(
        "subject",
        [
            None,
            {"kind": "requirement_tag", "value": "rfc4271:6.8"},
            {"kind": "plugin_topic", "value": "hooks", "file": "bgp/conn.ivy"},
        ],
        ids=["no subject", "no file", "a plugin topic, whose stamp reads the plugin root"],
    )
    def test_a_subject_whose_stamp_reads_no_workspace_file_is_left_as_given(self, root: str, subject):
        placed_subject, placed = _helper().place_subject(subject, root)
        assert placed_subject == subject
        assert placed is None

    def test_placing_a_stored_subject_again_changes_nothing(self, root: str):
        helper = _helper()
        once, _ = helper.place_subject({"kind": "file_symbol", "value": "v", "file": "bgp/conn.ivy"}, root)
        twice, placed = helper.place_subject(once, root)
        assert twice == once
        assert placed.candidate == 1 and placed.note is None
