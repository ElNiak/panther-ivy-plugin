"""The workspace card says when this session has run under another workspace root.

A session keeps one Session folder for each workspace root it runs under, and a
launch reads nothing kept under another root. ``workspace/detect.py`` appends one
``IVY_WORKSPACE_ROOT`` line to the session's env file at every launch, and Claude
Code keeps that file across the launches of one session, so before appending its
own line the hook reads the earlier ones back. When one names a root other than
the root this launch detected, the card the model reads lists it, says this
launch reads none of the session's records or state kept under it, and, for a
worktree root, names the resume that returns the session to its worktree. The
user's line carries a short clause saying the same.

No line when this launch found no workspace root (its records go to the shared
temp folder, so the claim would be false), and none for an earlier line that
names an existing directory carrying no workspace marker (such a launch wrote
its working directory). An earlier root that is gone from disk is still listed:
a removed worktree is the case the line exists for.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SID = "33333333-3333-3333-3333-333333333333"


def _root(base: Path, rel: str) -> Path:
    """A workspace root at ``base/rel``: a directory holding ``protocol-testing/``."""
    root = base / rel
    (root / "protocol-testing").mkdir(parents=True)
    return root


def _env_file(base: Path, roots: list[str]) -> Path:
    """An env file as earlier launches of this hook left it."""
    path = base / "session-env" / "sessionstart-hook-2.sh"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for root in roots:
        lines.append(f'IVY_WORKSPACE_ROOT="{root}"\n')
        lines.append(f'IVY_SESSION_ID="{SID}"\n')
    path.write_text("".join(lines), "utf-8")
    return path


def _run(
    run_hook,
    hook_scripts_dir: Path,
    tmp_path: Path,
    *,
    env_file: Path | str,
    override: Path | None,
    cwd: Path,
    session_id: str = SID,
) -> tuple[str, str]:
    """Run the real hook; return the card (model) and the user's line."""
    payload = {"hook_event_name": "SessionStart", "source": "resume"}
    if session_id:
        payload["session_id"] = session_id
    out = run_hook(
        hook_scripts_dir / "workspace/detect.py",
        payload,
        env={
            "IVY_WORKSPACE_ROOT": str(override) if override is not None else "",
            "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
            "PANTHER_IVY_STATUSLINE_CACHE_ROOT": str(tmp_path / "cache"),
            "CLAUDE_ENV_FILE": str(env_file),
        },
        cwd=cwd,
    )
    return out["hookSpecificOutput"]["additionalContext"], out["systemMessage"]


def _card_line(roots: list[Path]) -> str:
    joined = ", ".join(str(r) for r in roots)
    if len(roots) == 1:
        return (
            f"Earlier launches of this session ran under another workspace root: "
            f"{joined}. This launch reads none of this session's records or state "
            "kept under it."
        )
    return (
        f"Earlier launches of this session ran under other workspace roots: "
        f"{joined}. This launch reads none of this session's records or state "
        "kept under them."
    )


def _route(name: str, session_id: str = SID) -> str:
    return (
        f"To return to worktree {name}, exit and run "
        f"`claude --worktree {name} --resume {session_id}` from the main checkout."
    )


def _user_clause(roots: list[Path]) -> str:
    joined = ", ".join(str(r) for r in roots)
    return f"This session also ran under {joined}; this launch reads none of its records there."


MARK = "Earlier launches of this session"
USER_MARK = "This session also ran under"


def test_a_first_launch_shows_no_line_and_writes_its_root(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    root = _root(tmp_path, "repo/panther_ivy")
    env_file = tmp_path / "session-env" / "sessionstart-hook-2.sh"
    env_file.parent.mkdir()
    card, user = _run(
        run_hook, hook_scripts_dir, tmp_path, env_file=env_file, override=root, cwd=root
    )
    assert MARK not in card and USER_MARK not in user
    assert f'IVY_WORKSPACE_ROOT="{root}"' in env_file.read_text("utf-8")


def test_an_earlier_launch_under_this_root_shows_no_line(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    root = _root(tmp_path, "repo/panther_ivy")
    env_file = _env_file(tmp_path, [str(root)])
    card, user = _run(
        run_hook, hook_scripts_dir, tmp_path, env_file=env_file, override=root, cwd=root
    )
    assert MARK not in card and USER_MARK not in user


def test_another_root_is_named_to_the_model_and_the_user(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    root = _root(tmp_path, "repo/panther_ivy")
    other = _root(tmp_path, "elsewhere/panther_ivy")
    env_file = _env_file(tmp_path, [str(other)])
    card, user = _run(
        run_hook, hook_scripts_dir, tmp_path, env_file=env_file, override=root, cwd=root
    )
    assert _card_line([other]) in card
    assert "To return to" not in card
    assert _user_clause([other]) in user
    # The read comes before this launch's own line is appended.
    assert env_file.read_text("utf-8").rstrip().splitlines()[-3:] == [
        f'IVY_WORKSPACE_ROOT="{root}"',
        'export IVY_WORKSPACE_ROOT_DETECTED=""',
        f'IVY_SESSION_ID="{SID}"',
    ]


def test_two_other_roots_are_listed_once_each_in_first_seen_order(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    root = _root(tmp_path, "repo/panther_ivy")
    first = _root(tmp_path, "b/panther_ivy")
    second = _root(tmp_path, "a/panther_ivy")
    env_file = _env_file(tmp_path, [str(first), str(second), str(first)])
    card, user = _run(
        run_hook, hook_scripts_dir, tmp_path, env_file=env_file, override=root, cwd=root
    )
    assert _card_line([first, second]) in card
    assert _user_clause([first, second]) in user


def test_a_worktree_root_names_the_resume_that_returns_to_it(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    main = _root(tmp_path, "repo/panther_ivy")
    worktree = _root(tmp_path, "repo/.claude/worktrees/wt-one/panther_ivy")
    env_file = _env_file(tmp_path, [str(worktree)])
    card, _user = _run(
        run_hook, hook_scripts_dir, tmp_path, env_file=env_file, override=main, cwd=main
    )
    assert _card_line([worktree]) + " " + _route("wt-one") in card


def test_back_in_the_worktree_the_main_root_is_named_without_a_route(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    main = _root(tmp_path, "repo/panther_ivy")
    worktree = _root(tmp_path, "repo/.claude/worktrees/wt-one/panther_ivy")
    env_file = _env_file(tmp_path, [str(worktree), str(main)])
    card, user = _run(
        run_hook,
        hook_scripts_dir,
        tmp_path,
        env_file=env_file,
        override=worktree,
        cwd=worktree,
    )
    assert _card_line([main]) in card
    assert "To return to" not in card
    assert _user_clause([main]) in user


def test_no_route_when_the_payload_names_no_session(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    main = _root(tmp_path, "repo/panther_ivy")
    worktree = _root(tmp_path, "repo/.claude/worktrees/wt-one/panther_ivy")
    env_file = _env_file(tmp_path, [str(worktree)])
    card, _user = _run(
        run_hook,
        hook_scripts_dir,
        tmp_path,
        env_file=env_file,
        override=main,
        cwd=main,
        session_id="",
    )
    assert _card_line([worktree]) in card
    assert "To return to" not in card


def test_a_root_gone_from_disk_is_still_named(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    root = _root(tmp_path, "repo/panther_ivy")
    gone = tmp_path / "repo/.claude/worktrees/removed/panther_ivy"
    env_file = _env_file(tmp_path, [str(gone)])
    card, _user = _run(
        run_hook, hook_scripts_dir, tmp_path, env_file=env_file, override=root, cwd=root
    )
    assert _card_line([gone]) + " " + _route("removed") in card


def test_an_existing_directory_with_no_workspace_marker_is_not_named(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    root = _root(tmp_path, "repo/panther_ivy")
    plain = tmp_path / "plain"
    plain.mkdir()
    env_file = _env_file(tmp_path, [str(plain)])
    card, user = _run(
        run_hook, hook_scripts_dir, tmp_path, env_file=env_file, override=root, cwd=root
    )
    assert MARK not in card and USER_MARK not in user


def test_a_marker_file_root_is_named(run_hook, hook_scripts_dir: Path, tmp_path: Path):
    """A root that holds ``.ivyworkspace`` and no ``protocol-testing/``."""
    root = _root(tmp_path, "repo/panther_ivy")
    standalone = tmp_path / "standalone"
    standalone.mkdir()
    (standalone / ".ivyworkspace").write_text("{}", "utf-8")
    env_file = _env_file(tmp_path, [str(standalone)])
    card, _user = _run(
        run_hook, hook_scripts_dir, tmp_path, env_file=env_file, override=root, cwd=root
    )
    assert _card_line([standalone]) in card


def test_a_launch_with_no_workspace_root_shows_no_line(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    other = _root(tmp_path, "elsewhere/panther_ivy")
    cwd = tmp_path / "nowhere"
    cwd.mkdir()
    env_file = _env_file(tmp_path, [str(other)])
    card, user = _run(
        run_hook, hook_scripts_dir, tmp_path, env_file=env_file, override=None, cwd=cwd
    )
    assert "No Ivy project detected" in card
    assert MARK not in card and USER_MARK not in user


def test_an_unreadable_env_file_is_a_warning_and_no_line(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    root = _root(tmp_path, "repo/panther_ivy")
    env_file = tmp_path / "session-env" / "sessionstart-hook-2.sh"
    env_file.mkdir(parents=True)  # a directory where the file should be
    card, user = _run(
        run_hook, hook_scripts_dir, tmp_path, env_file=env_file, override=root, cwd=root
    )
    assert MARK not in card and USER_MARK not in user
    assert user.startswith("WARN:")
    assert f"earlier workspace roots not read from {env_file}" in user


def test_an_unset_env_file_variable_shows_no_line(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    root = _root(tmp_path, "repo/panther_ivy")
    card, user = _run(
        run_hook, hook_scripts_dir, tmp_path, env_file="", override=root, cwd=root
    )
    assert MARK not in card and USER_MARK not in user
    assert "WARN:" not in user
