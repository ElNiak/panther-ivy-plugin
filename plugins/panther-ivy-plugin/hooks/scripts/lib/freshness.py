#!/usr/bin/env python3
"""Index and result freshness: the STALENESS_RULE iron law, computed.

The law says a tool result for ``F`` is stale if ``F`` -- or any file in
``F``'s transitive include closure -- changed after the result's timestamp.
Until now it shipped as prose only (``.claude/rules/iron-laws.md``, and the
card at ``workspace/scope.py``), so nothing ever evaluated it and the model
was asked to police itself.

Two subjects, one vocabulary. **Index freshness** is whole-protocol and
answers "does ``.ivy-index/`` still describe this tree?"; **result freshness**
is per-file and answers "is the last recorded verdict for this file still
about the bytes on disk?". Both grade ``fresh | stale_minor | stale_major |
absent`` on the same ratio, because both are counting changed files out of a
known set -- the index counts its manifest, a result counts its own include
closure.

Everything here is a pure filesystem read of artifacts the engine already
writes: ``.ivy-index/manifest.json`` and ``.ivy-index/result_fingerprints.jsonl``.
No engine import (``workspace/detect.py`` dropped its ``WorkspaceContext``
delegation after that cost 7.6 s of a 10 s hook timeout) and no MCP call --
a hook cannot make one. Measured at 1.9 ms over bgp's 50 files.

**Absence is never freshness.** ``.ivy-index/`` carries a ``.gitignore`` of
``*``, so a ``git clean -fdx`` removes both artifacts outright. Every path
that cannot answer returns ``absent``, which a reader must render as "nothing
recorded" -- never as "nothing has changed".

One budgeted walk, :func:`walk_ivy_files`, finds the ``.ivy`` files on disk
for both the index verdict and :func:`count_ivy_files`, the count both
SessionStart cards print, each under its own budget.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from lib.workspace_root import load_ivyworkspace, marker_may_be_planted

_INDEX_DIR_NAME = ".ivy-index"
_MANIFEST_NAME = "manifest.json"
_MARKER_NAME = ".ivyworkspace"
_FINGERPRINTS_NAME = "result_fingerprints.jsonl"

#: NUL joins the parts of a fingerprint key. Mirrors ``_KEY_SEP`` in the
#: engine's ``verification_cache``; a POSIX path cannot contain NUL, an isolate
#: or action name is confined to ``[a-zA-Z0-9_.]`` and a seed is decimal
#: digits, so no part can smuggle the separator in and split a key at the
#: wrong place.
_KEY_SEP = "\x00"

#: A seed as the engine's ``_encode_key`` writes it: ASCII digits only, so a
#: Unicode digit ``str.isdigit`` would admit never decodes. Mirrors
#: ``verification_cache._SEED_DIGITS_RE``.
_SEED_DIGITS_RE = re.compile(r"[0-9]+")

#: The engine's merge slots (``verification_cache.FAN_OUT_CACHE_SLOT`` in the
#: isolate position, ``ACTION_FAN_OUT_SLOT`` in the action position). A real
#: name can never produce them, and a reader must never show them as one
#: (Engine Landing 67 R6): they are labelled as the fan-out they key.
_FAN_OUT_SLOT = "*fan_out"
_ACTION_FAN_OUT_SLOT = "*action_fan_out"

#: A decoded fingerprint key: ``(abs_path, isolate, action, seed)``, the
#: engine's ``VerifyKey``. ``isolate`` is None for a whole-file run, ``action``
#: None for a whole-isolate run, and ``seed`` 0 for none.
FingerprintKey = Tuple[str, Optional[str], Optional[str], int]

#: Below this fraction of changed files a verdict is ``stale_minor``. Copied
#: from the engine's own threshold (``ivy_lsp/core/workspace/context.py``) so
#: that a hook and ``ivy_index(action="status")`` can never grade the same tree
#: differently -- one word set, one rule, two readers.
STALE_MINOR_RATIO = 0.10

#: The stored-index format the engine loads. Copied from the engine's
#: ``INDEX_FORMAT_VERSION`` (``ivy_lsp/lsp/index_builder.py``), which a hook
#: cannot import; ``tests/test_freshness.py`` pins the copy to that line. The
#: engine never loads a manifest recording any other format and rebuilds it
#: whole, so :func:`index_freshness` reads one ``stale_major``, as the engine's
#: ``check_status`` does.
INDEX_FORMAT_VERSION = 37

#: The names of the folders in ``protocol-testing/`` that hold no protocol, beside
#: the hidden ones. Copied from the engine's ``DEFAULT_EXCLUDE_DIRS``
#: (``ivy_lsp/infra/utils/folder_exclusion.py``); ``tests/test_freshness.py`` pins
#: the copy.
NO_PROTOCOLS_NAMES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        "build",
        "dist",
        "submodules",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
    }
)

#: Tolerance on an mtime comparison before the hash is consulted, matching the
#: engine's. Filesystems and archive tools perturb mtimes by sub-second amounts
#: that say nothing about content.
_MTIME_TOLERANCE_S = 1.0

FRESH = "fresh"
STALE_MINOR = "stale_minor"
STALE_MAJOR = "stale_major"
ABSENT = "absent"


@dataclass(frozen=True)
class Freshness:
    """One freshness verdict, with the counts that produced it.

    ``verdict`` is the only field a caller must render. The rest exist so a
    card can say *why* without the reader having to trust a bare adjective:
    a ``stale_major`` over 47 of 50 files and one over 1 of 1 are different
    situations and should not read identically.

    ``subject`` names the file a result verdict is about; it is ``None`` for
    an index verdict, which is about a whole protocol. ``scope`` labels what
    the result checked inside that file when that is narrower than the
    isolate -- ``action hit of isolate c`` -- or a fan-out's merge; it is empty
    for a whole-file or whole-isolate result (see :func:`scope_label`).
    ``detail`` carries the one case the ratio cannot express -- see
    :func:`result_freshness`.
    """

    verdict: str
    changed: int = 0
    total: int = 0
    subject: str | None = None
    detail: str = ""
    scope: str = ""

    @property
    def is_stale(self) -> bool:
        """True for a verdict that should stop a result being cited as evidence."""
        return self.verdict in (STALE_MINOR, STALE_MAJOR)

    @property
    def scoped_subject(self) -> str:
        """What a line names the result as: ``<scope> in <file>``, or the file alone.

        One phrase for every reader (the SessionStart card's ledger line and the
        drift advisory), so a per-action result can never read as the isolate's
        on one surface and as the action's on another.
        """
        subject = self.subject or "?"
        return f"{self.scope} in {subject}" if self.scope else subject


def grade(changed: int, total: int, *, forced_major: bool = False) -> str:
    """Grade a changed/total ratio into the shared vocabulary.

    Args:
        changed: Number of files that differ from what was recorded.
        total: Number of files the record covered.
        forced_major: When True, any change at all is ``stale_major``. Used
            for the one asymmetry a ratio cannot express -- see
            :func:`result_freshness`.

    Returns:
        ``fresh`` when nothing changed; ``stale_minor`` below
        `STALE_MINOR_RATIO`; ``stale_major`` otherwise. A change against a
        total of zero is ``stale_major``: a record covering no files cannot
        certify anything, so it must not be graded gently.
    """
    if changed == 0:
        return FRESH
    if forced_major:
        return STALE_MAJOR
    if total > 0 and (changed / total) < STALE_MINOR_RATIO:
        return STALE_MINOR
    return STALE_MAJOR


def _file_sha256(path: Path) -> str:
    """SHA-256 of *path*, or "" when it cannot be read."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(8192), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def _mtime(path: Path) -> float | None:
    """Modification time of *path*, or None when it cannot be stat-ed."""
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _index_file_changed(path: Path, expected_mtime: float, expected_sha: str) -> bool:
    """The index manifest's rule: mtime first, hash only when the mtime moved.

    Mirrors ``WorkspaceContext._check_staleness``. The tolerance matters
    because an index covers hundreds of files and hashing them all on every
    session start would not be free; a sub-second perturbation says nothing
    about content, so the hash is reserved for the case where mtime alone
    gets it wrong -- a file rewritten with identical bytes.
    """
    actual = _mtime(path)
    if actual is None:
        return True
    if abs(actual - expected_mtime) <= _MTIME_TOLERANCE_S:
        return False
    if not expected_sha:
        return True
    return _file_sha256(path) != expected_sha


def _entry_file_changed(path: Path, expected_mtime: float, expected_sha: str) -> bool:
    """The verified file's rule: the digest decides whenever there is one.

    Mirrors the engine's ``_entry_file_unchanged``, and deliberately does
    **not** gate the hash behind an mtime delta the way the index rule does.
    There is exactly one entry file, so hashing it is cheap -- and an edit
    made within the mtime tolerance of the recorded time is precisely the
    edit a staleness check must not miss. Caught by a test that edited the
    file immediately after recording it and was told, wrongly, ``fresh``.

    Falls back to mtime equality when either side has no digest: a missing
    hash is absence of evidence, never evidence of sameness.
    """
    if expected_sha:
        live = _file_sha256(path)
        if live:
            return live != expected_sha
    return _mtime(path) != expected_mtime


def _include_changed(path: Path, expected_mtime: float) -> bool:
    """An include's rule: exact mtime inequality, no tolerance and no hash.

    Mirrors the include loop in the engine's ``cache_is_fresh``. Stricter
    than the index rule on purpose -- ``content_sha`` certifies the entry
    file and nothing else, so a closure member that looks touched is treated
    as touched rather than argued with.
    """
    return _mtime(path) != expected_mtime


def _vouched_files(manifest: dict) -> Dict[str, Any]:
    """Every file a stored index's manifest vouches for, by protocol-relative path.

    Mirrors the engine's ``vouched_files`` (``ivy_lsp/core/workspace/context.py``),
    whose entries both of its staleness checks count: the protocol's own files
    (``files``), then under ``foreign_files`` (keyed ``../quic/...``) the other
    protocols' files its stored include graph names and every standard-library
    file of its include closure. A removed or changed file of either kind makes
    the stored index out of date.

    Args:
        manifest: A stored index's manifest.

    Returns:
        The entries of both maps, own files first. A map that is missing or not
        a mapping contributes nothing.
    """
    vouched: Dict[str, Any] = {}
    for key in ("files", "foreign_files"):
        entries = manifest.get(key)
        if isinstance(entries, dict):
            vouched.update(entries)
    return vouched


def _other_format_detail(stored_format: Any) -> str:
    """Say which format a manifest records, beside the one the engine loads.

    Args:
        stored_format: The manifest's ``version``, None when it has none.

    Returns:
        ``stored in index format <v>; the engine loads only format <N>``, the
        stored value as JSON writes it, so a number stored as text reads
        quoted; "stored with no index format number" when there is none.
    """
    if stored_format is None:
        stored = "stored with no index format number"
    else:
        stored = f"stored in index format {json.dumps(stored_format)}"
    return f"{stored}; the engine loads only format {INDEX_FORMAT_VERSION}"


def _excluded_prefixes(manifest: dict, protocol_dir: Path) -> Tuple[str, ...]:
    """The folders of the protocol that the build was told to leave out.

    Args:
        manifest: A stored index's manifest. Its ``exclude_paths`` name each
            excluded folder from the workspace root, the parent of
            ``protocol-testing/``.
        protocol_dir: ``protocol-testing/<protocol>/``.

    Returns:
        Each such folder below *protocol_dir*, relative to it and with a
        closing ``/``. Empty when the manifest lists none.
    """
    recorded = manifest.get("exclude_paths")
    if not isinstance(recorded, list):
        return ()
    protocol = f"{protocol_dir.parent.name}/{protocol_dir.name}/"
    return tuple(
        folder.rstrip("/")[len(protocol):] + "/"
        for folder in recorded
        if isinstance(folder, str) and folder.rstrip("/").startswith(protocol)
    )


def _path_in_workspace(path: str, workspace_root: str) -> str:
    """Write *path* relative to the workspace root, as the engine compares it.

    Mirrors the engine's ``path_in_workspace``
    (``ivy_lsp/infra/utils/folder_exclusion.py``): only an absolute path outside the
    root stays absolute, and no link below the root is followed.
    """
    written = path = os.path.normpath(path)
    if path.split(os.sep, 1)[0] == os.pardir:
        path = os.path.abspath(os.path.join(workspace_root, path))
    if not os.path.isabs(path):
        return written
    root = os.path.realpath(workspace_root)
    for folder in (*reversed(Path(path).parents), path):
        if os.path.realpath(folder) == root:
            return os.path.relpath(path, folder)
    return written


def _holds_the_workspace(place: str, workspace_root: str) -> bool:
    """Whether *place* is the workspace root or a folder above it."""
    if not os.path.isabs(place) and place.split(os.sep, 1)[0] not in (os.curdir, os.pardir):
        return False
    folder = os.path.realpath(os.path.join(workspace_root, place))
    root = os.path.realpath(workspace_root)
    return root == folder or root.startswith(folder + os.sep)


def _excluded_in_one_form(paths: Iterable[str], workspace_root: str) -> List[str]:
    """Write excluded paths in the one form that a comparison needs.

    Mirrors the engine's ``paths_in_one_form`` without its warning: an empty name,
    and a path that holds the workspace itself, exclude nothing.
    """
    places = [
        _path_in_workspace(path, workspace_root) for path in paths if path.rstrip(os.sep)
    ]
    return [place for place in places if not _holds_the_workspace(place, workspace_root)]


def _root_of_a_marker(folder: str, data: dict) -> str:
    """The workspace root that the marker in *folder* gives."""
    offset = data.get("workspace_root_offset")
    own_root = os.path.abspath(folder)
    return own_root if offset is None else os.path.normpath(os.path.join(own_root, offset))


def _is_a_name(value: Any) -> bool:
    """Whether *value* is text that a path and a reply can hold, as the engine asks it."""
    if not isinstance(value, str) or "\0" in value:
        return False
    try:
        value.encode()
    except UnicodeEncodeError:  # half of a character, which JSON can write
        return False
    return True


def _exclusions_of_a_marker(folder: str, workspace_root: str) -> Optional[List[str]]:
    """The folders that the marker in *folder* excludes, or None when it is faulty.

    It is, as in the engine, also when its offset leads to no folder.
    """
    try:
        data = load_ivyworkspace(folder)
        if not isinstance(data, dict) or data.get("version", 1) < 3:
            return None
        written = data.get("exclude_paths", [])
        if not isinstance(written, list) or not all(map(_is_a_name, written)):
            return None
        own_root = _root_of_a_marker(folder, data)
        if not os.path.isdir(own_root):
            return None
        places = _excluded_in_one_form(written, own_root)
        if os.path.realpath(own_root) != os.path.realpath(workspace_root):
            places = _excluded_in_one_form(
                [os.path.join(own_root, place) for place in places], workspace_root
            )
        return places
    except (TypeError, ValueError, RecursionError):
        return None


def _has_a_marker(folder: str) -> bool:
    """Whether *folder* holds a marker, one that may not be looked at included."""
    try:
        os.lstat(os.path.join(folder, _MARKER_NAME))  # also a link that leads nowhere
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        pass  # it is there for all that can be said, and it is faulty
    return True


def _folders_with_a_marker(root: str) -> List[str]:
    """The folders whose markers say what the workspace excludes.

    The root, a folder above it whose marker gives this root by its offset, and each
    protocol's folder, by name. A marker that another user may have put there is passed
    over, as in the engine, which warns of it.

    Args:
        root: The workspace root with no link on the way to it: the engine works there, so
            who owns a link to it, and where an offset leads, is asked there too.
    """
    folders = [root]
    for above in map(str, Path(root).parents):
        try:
            data = load_ivyworkspace(above)
            if data and os.path.realpath(_root_of_a_marker(above, data)) == root:
                folders.append(above)
        except (AttributeError, TypeError, ValueError, RecursionError):
            continue  # it names no root, so not this one
    protocol_testing = os.path.join(root, "protocol-testing")
    try:
        names = sorted(os.listdir(protocol_testing))
    except OSError:
        names = []
    protocols = [
        os.path.join(protocol_testing, name)
        for name in names
        if not name.startswith(".") and name not in NO_PROTOCOLS_NAMES
    ]
    return [
        folder
        for those, of_a_protocol in ((folders, False), (protocols, True))
        for folder in those
        if _has_a_marker(folder)
        and not marker_may_be_planted(Path(folder), of_a_protocol=of_a_protocol)
    ]


def workspace_exclude_paths(workspace_root: str) -> Tuple[str, ...]:
    """Every folder that a marker of the workspace excludes.

    Mirrors the engine's function of the same name
    (``ivy_lsp/core/workspace/detection.py``), which every reader of the engine asks: a
    folder that the root's ``.ivyworkspace``, which can stand above it, or any
    protocol's excludes is left out for all of them. The engine warns of a faulty
    marker; here it adds nothing.

    Args:
        workspace_root: The folder that holds ``protocol-testing/``.

    Returns:
        The folders relative to *workspace_root*, each once: the root's marker's first,
        then the protocols' by name.
    """
    root = os.path.realpath(workspace_root)
    return tuple(
        dict.fromkeys(
            place
            for folder in _folders_with_a_marker(root)
            for place in _exclusions_of_a_marker(folder, root) or ()
        )
    )


def _written_place(path: str, folder: str) -> str:
    """The absolute place of *path* from *folder*, with no link in *path* followed."""
    return os.path.normpath(os.path.join(os.path.realpath(folder), path))


def _written_and_real(path: str, folder: str) -> Set[str]:
    """The absolute place of *path* from *folder*, and where its links lead."""
    written = _written_place(path, folder)
    try:
        return {written, os.path.realpath(written)}
    except ValueError:  # a name that no disk can hold
        return {written}


def _folders_of_foreign_files(manifest: dict, protocol_dir: str) -> Set[str]:
    """The folder of each file outside the protocol that its index includes."""
    foreign = manifest.get("foreign_files")
    folders: Set[str] = set()
    # A build writes these relative to the place that a linked protocol leads to.
    for relative in set(map(os.path.dirname, foreign if isinstance(foreign, dict) else ())):
        folders |= _written_and_real(relative, os.path.realpath(protocol_dir))
    return folders


def _lies_in(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + os.sep)


def _one_holds_the_other(first: str, second: str) -> bool:
    return _lies_in(first, second) or _lies_in(second, first)


def _not_covered(places: Set[str], others: Set[str]) -> List[str]:
    """The places that lie in none of *others* and below no other of their own."""
    return [
        place
        for place in sorted(places)
        if not any(_lies_in(place, other) for other in others | (places - {place}))
    ]


def excluded_folders_changed(
    manifest: dict, protocol_dir: str, workspace_root: str
) -> Optional[str]:
    """Say which excluded folders differ from those a stored index was built with.

    Mirrors the engine's function of the same name
    (``ivy_lsp/core/workspace/context.py``), with the same text. The lists are compared
    by what they exclude: a folder below one that the other list names changes nothing,
    and one below another folder of its own list adds nothing. A folder counts when it
    can hold a file or a requirement list of this index: when it lies in or above the
    protocol's own folder, or in or above the folder of a file of ``foreign_files``.
    Where a link leads counts for those files only: the protocol's own are left out by
    their place below its folder.

    Args:
        manifest: A stored index's manifest.
        protocol_dir: The protocol directory that holds the index.
        workspace_root: The workspace root its ``exclude_paths`` are relative to.

    Returns:
        A clause that names the folders, or None when none of them changes what the
        index can hold, and when the manifest records no list. When a folder is no
        longer excluded it names the faulty markers too, one of which may be why.
    """
    recorded = manifest.get("exclude_paths")
    if not isinstance(recorded, list):
        return None
    texts = [path for path in recorded if isinstance(path, str)]
    try:
        then = set(_excluded_in_one_form(texts, workspace_root))
    except ValueError:  # a name that no disk can hold
        then = set(texts)
    now = set(workspace_exclude_paths(workspace_root))
    added, dropped = _not_covered(now, then), _not_covered(then, now)
    if not added and not dropped:
        return None
    own = _written_place(
        _path_in_workspace(os.path.abspath(protocol_dir), workspace_root), workspace_root
    )
    foreign = _folders_of_foreign_files(manifest, protocol_dir)

    def _that_count(changed: List[str]) -> str:
        return ", ".join(
            place
            for place in changed
            if _one_holds_the_other(_written_place(place, workspace_root), own)
            or any(
                _one_holds_the_other(path, folder)
                for path in _written_and_real(place, workspace_root)
                for folder in foreign
            )
        )

    changes = []
    since = _that_count(added)
    if since:
        changes.append(f"excluded since: {since}")
    no_longer = _that_count(dropped)
    if no_longer:
        changes.append(f"no longer excluded: {no_longer}")
        root = os.path.realpath(workspace_root)
        faulty = [
            os.path.relpath(os.path.join(folder, _MARKER_NAME), root)
            for folder in _folders_with_a_marker(root)
            if _exclusions_of_a_marker(folder, root) is None
        ]
        if faulty:
            changes.append(f"faulty and excluding nothing: {', '.join(faulty)}")
    if not changes:
        return None
    told = f"it was built with other excluded folders ({'; '.join(changes)})"
    # A recorded name can hold half of a character, which no reply can carry.
    return told.encode(errors="backslashreplace").decode()


def index_freshness(protocol_dir: Path) -> Freshness:
    """Does ``<protocol_dir>/.ivy-index/`` still describe the files on disk?

    Reads the manifest the index builder writes and re-runs the engine's own
    comparison over every file it vouches for (:func:`_vouched_files`), then
    counts ``.ivy`` files present in the protocol directory that the manifest
    never saw -- a new file is a change to what the index covers, and the
    engine's `check_status` misses it because it iterates the manifest. A file
    in a folder that the manifest says was excluded from the build is none.

    **An index stored in another format is ``stale_major`` whatever its files
    say.** The engine loads only a manifest whose ``version`` is
    `INDEX_FORMAT_VERSION` and rebuilds any other whole, so, as its
    `check_status` does, every file the manifest vouches for counts as changed
    and in the total, nothing is walked, and the detail names both formats. An
    index built for a protocol of another name, one that was copied or renamed
    with its folder, is refused and graded in the same way.

    **An index is ``stale_major`` too when a folder that can hold a file of it is
    excluded since the build, or no longer is**, with the files that did change as its
    count and a detail that names the folders (:func:`excluded_folders_changed`): it
    holds files or requirements that no reader counts any more, or lacks some that
    they do. That is the one ``stale_major`` with a count of 0.

    The walk for those files is :func:`walk_ivy_files` under
    `INDEX_WALK_BUDGET_S`, so a dot-directory or ``__pycache__`` file is not
    counted. **A walk the budget cut short decides nothing it has not
    proved.** The files it found are a lower bound on what the index missed,
    and more can only add changes: a ``stale_major`` it already reached
    stands, with its count marked ``+``; anything gentler is ``absent`` with a
    detail, like :func:`result_freshness`'s incomplete closure, because the
    unread part of the tree may hold the files that would have made it stale.

    Args:
        protocol_dir: ``protocol-testing/<protocol>/``.

    Returns:
        A `Freshness` whose ``total`` counts every file the manifest vouches
        for, own and foreign. ``absent`` when there is no manifest, when it
        cannot be parsed, or when it records no files of its own -- an empty
        manifest describes nothing, and calling that ``fresh`` would certify a
        tree nobody indexed -- and, with a detail saying so, when the walk was
        cut short before it proved ``stale_major``. ``stale_major`` with every
        vouched file changed when the manifest records a format other than the
        engine's, or another protocol's name; ``stale_major`` with its true count
        when other folders that can hold its files are excluded now.
    """
    manifest_path = protocol_dir / _INDEX_DIR_NAME / _MANIFEST_NAME
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Freshness(ABSENT)
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        return Freshness(ABSENT)

    vouched = _vouched_files(manifest)
    stored_format = manifest.get("version")
    # The engine's own comparison, ``!=`` and nothing looser: a missing key or a
    # number stored as text differs, while the same number stored as a float
    # does not.
    if stored_format != INDEX_FORMAT_VERSION:
        return Freshness(
            STALE_MAJOR,
            len(vouched),
            len(vouched),
            detail=_other_format_detail(stored_format),
        )
    built_for = manifest.get("protocol")
    if built_for is not None and built_for != protocol_dir.name:
        return Freshness(
            STALE_MAJOR,
            len(vouched),
            len(vouched),
            detail=(
                f"built for the protocol {json.dumps(built_for)}; the engine does "
                f"not load it for {json.dumps(protocol_dir.name)}"
            ),
        )

    changed = 0
    for rel_path, record in vouched.items():
        if not isinstance(record, dict):
            changed += 1
            continue
        # A foreign key is joined as the engine joins it, with no lexical
        # normalization: the builder wrote it relative to the protocol dir's
        # real path, so the filesystem must resolve its ``..`` from where the
        # directory physically is, which ``os.path.normpath`` would not.
        if _index_file_changed(
            protocol_dir / rel_path,
            float(record.get("mtime") or 0.0),
            str(record.get("sha256") or ""),
        ):
            changed += 1

    paths, cut_short = walk_ivy_files(protocol_dir, INDEX_WALK_BUDGET_S)
    excluded = _excluded_prefixes(manifest, protocol_dir)
    on_disk = {
        rel
        for rel in (path.relative_to(protocol_dir).as_posix() for path in paths)
        if not rel.startswith(excluded)
    }
    unindexed = len(on_disk - set(files))

    total = len(vouched)
    other_folders = excluded_folders_changed(
        manifest,
        str(protocol_dir),
        os.path.dirname(os.path.dirname(os.path.abspath(protocol_dir))),
    )
    verdict = STALE_MAJOR if other_folders else grade(changed + unindexed, total)
    if cut_short and verdict != STALE_MAJOR:
        return Freshness(
            ABSENT,
            detail=(
                "the .ivy walk was cut short by its time budget, so files the "
                "index never saw cannot be counted"
            ),
        )
    mark = "+" if cut_short else ""
    details = [other_folders] if other_folders else []
    if unindexed or cut_short:
        details.append(f"{unindexed}{mark} not indexed")
    return Freshness(verdict, changed + unindexed, total, detail="; ".join(details))


#: Wall-clock ceiling on :func:`index_freshness`'s walk. Larger than the
#: count's below because this walk feeds a verdict: a cut-short walk grades
#: ``absent``, which the readiness gate refuses, so a false one can deny a
#: tool call. The hooks it runs in are registered for 5 s and 10 s.
INDEX_WALK_BUDGET_S = 1.0

#: Wall-clock ceiling on the ``.ivy`` count below. Small on purpose: the count
#: is a cosmetic suffix on a SessionStart line, and those hooks' whole
#: registered budgets are 10 s and 30 s.
IVY_COUNT_BUDGET_S = 0.25


def walk_ivy_files(root: Path, budget_s: float) -> tuple[list[Path], bool]:
    """List the ``.ivy`` files under ``root``, stopping at a wall-clock budget.

    ``rglob("*.ivy")`` is unbounded, and both walks here run inside hooks that
    cannot report their own timeout -- neither stdout nor stderr of a
    SIGTERMed hook reaches anyone. On a large or network-backed protocol tree
    the entire hook would therefore disappear silently rather than degrade. A
    partial list its caller knows to be partial is the honest degradation.

    ``__pycache__`` and dot-directories are skipped: neither holds protocol
    models, and ``.ivy-index/`` in particular can hold many files. A dot-file
    is skipped with them, which is correct for the same reason. A symlinked
    directory is not descended.

    Args:
        root: Directory to walk. A missing or unreadable directory lists
            nothing.
        budget_s: Seconds the walk may take; it is checked before each
            directory is read, so 0 reads none.

    Returns:
        ``(paths, cut_short)``. ``cut_short`` is True when the budget stopped
        the walk, so ``paths`` is a lower bound rather than the answer.
    """
    deadline = time.monotonic() + budget_s
    paths: list[Path] = []
    stack = [root]
    while stack:
        if time.monotonic() >= deadline:
            return paths, True
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    if entry.name.startswith(".") or entry.name == "__pycache__":
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.name.endswith(".ivy"):
                            paths.append(Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            continue
    return paths, False


def count_ivy_files(root: Path) -> tuple[int, bool]:
    """Count ``.ivy`` files under ``root`` by :func:`walk_ivy_files`'s rule.

    All that is at stake here is a number in a status line, so the budget is
    the small `IVY_COUNT_BUDGET_S`, and a caller marks a cut-short count with
    ``+``.

    Args:
        root: Directory to walk. A missing or unreadable directory counts 0.

    Returns:
        ``(count, truncated)``. ``truncated`` is True when the budget cut the
        walk short, so the count is a lower bound rather than the answer.
    """
    paths, truncated = walk_ivy_files(root, IVY_COUNT_BUDGET_S)
    return len(paths), truncated


def _decode_key(encoded: str) -> FingerprintKey | None:
    """Split a stored fingerprint key back into ``(abs_path, isolate, action, seed)``.

    Mirrors the engine's ``verification_cache._decode_key`` (Engine Landing 67
    R5/R6). The key is ``<abs_path> NUL <isolate> NUL <action> NUL <seed>``; a
    record written before the widening has two parts, ``<abs_path> NUL
    <isolate>``, and reads as that isolate with no action and seed 0. An empty
    isolate or action is restored to None.

    Args:
        encoded: One record's ``key``, as the engine wrote it, now or before.

    Returns:
        The four-part key, or None for any other number of parts or a seed
        that is not ASCII digits -- a key that cannot be trusted is skipped,
        never guessed at.
    """
    parts = encoded.split(_KEY_SEP)
    if len(parts) == 2:
        return parts[0], parts[1] or None, None, 0
    if len(parts) != 4 or not _SEED_DIGITS_RE.fullmatch(parts[3]):
        return None
    return parts[0], parts[1] or None, parts[2] or None, int(parts[3])


def scope_label(key: FingerprintKey) -> str:
    """Label what a fingerprinted result checked, when it is narrower than an isolate.

    Engine Landing 67 R6: a reader shows the latest record whatever its scope,
    labelled "action A of isolate I" when it is action-scoped, and a fan-out's
    merge slot as the fan-out it keys -- never as an isolate or action name.
    A whole-file or whole-isolate record gets no label, as before the ledger
    widened. The seed is not part of the label: it says which run, not what
    was checked.

    Args:
        key: A decoded key, from :func:`_decode_key`.

    Returns:
        ``"action <A> of isolate <I>"``, ``"the public-action fan-out of
        isolate <I>"``, ``"the isolate fan-out"``, or ``""``.
    """
    _path, isolate, action, _seed = key
    # The engine never writes an action without an isolate (22's P1), so the
    # isolate-less forms below are for a record nobody should have written.
    of_isolate = f" of isolate {isolate}" if isolate else ""
    if action == _ACTION_FAN_OUT_SLOT:
        return f"the public-action fan-out{of_isolate}"
    if action:
        return f"action {action}{of_isolate}"
    if isolate == _FAN_OUT_SLOT:
        return "the isolate fan-out"
    return ""


def load_fingerprints(protocol_dir: Path) -> Dict[FingerprintKey, Dict[str, Any]]:
    """Read the engine's result-fingerprint ledger, latest record per key.

    Mirrors ``verification_cache.load_fingerprints`` on the read side. Kept
    as a separate implementation rather than an import because a hook runs in
    its own interpreter with no engine on the path -- the format is the
    contract between them, not the code.

    Args:
        protocol_dir: ``protocol-testing/<protocol>/``.

    Returns:
        Mapping of ``(abs_path, isolate, action, seed)`` to the stored record;
        later lines win. Empty when the ledger is absent or unreadable.
        Malformed lines and untrusted keys are skipped rather than guessed at.
    """
    path = protocol_dir / _INDEX_DIR_NAME / _FINGERPRINTS_NAME
    out: Dict[FingerprintKey, Dict[str, Any]] = {}
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                key = _decode_key(str(record.get("key", "")))
                if key is None:
                    continue
                out[key] = record
    except OSError:
        return {}
    return out


def latest_fingerprint(protocol_dir: Path) -> Dict[str, Any] | None:
    """The most recently recorded result fingerprint, or None.

    One record, chosen by ``ts``: the card reports the last result, not a
    tally. A protocol accumulates a fingerprint per verify and per compile,
    and "3 of 7 recorded results are stale" is a different question from
    "is the thing you last ran still true?". Whatever its scope -- an
    action-scoped record is the latest like any other, and is labelled rather
    than skipped (Engine Landing 67 R6).
    """
    records = load_fingerprints(protocol_dir)
    if not records:
        return None
    return max(records.values(), key=lambda record: str(record.get("ts") or ""))


def result_freshness(protocol_dir: Path) -> Freshness:
    """Is the most recent recorded result still about the bytes on disk?

    The fingerprint holds the verified file's SHA-256 -- hashed by the engine
    *before* the run, so a file edited mid-run shows as a mismatch rather
    than being recorded under new bytes carrying an old verdict -- plus an
    mtime for every file in its include closure.

    **A change to the verified file itself is always ``stale_major``**,
    whatever the ratio says. Its verdict was proved about bytes that no
    longer exist, and for a fifty-file closure the single most invalidating
    edit there is would otherwise grade as ``stale_minor`` and read as
    something a reader could wave through.

    Args:
        protocol_dir: ``protocol-testing/<protocol>/``.

    Returns:
        A `Freshness` whose ``subject`` is the verified file's basename, whose
        ``scope`` labels a result narrower than an isolate (:func:`scope_label`)
        and whose ``total`` counts the entry file plus its closure. ``absent``
        when no fingerprint has been recorded, or when the closure was
        incomplete -- an entry whose closure the engine could not fully walk
        has files no edit can ever invalidate, so it must not be called
        fresh. Note the verdict is about *freshness only*: the recorded
        status (``PASS``, ``INCOMPLETE``, ``FAILURE``) is a separate axis and
        belongs to the caller to render beside it.
    """
    record = latest_fingerprint(protocol_dir)
    if record is None:
        return Freshness(ABSENT)

    key = _decode_key(str(record.get("key", "")))
    if key is None:
        return Freshness(ABSENT)
    abs_path = Path(key[0])
    subject = abs_path.name
    scope = scope_label(key)

    if not record.get("closure_complete", True):
        return Freshness(
            ABSENT,
            subject=subject,
            detail="the include closure was incomplete, so staleness cannot be decided",
            scope=scope,
        )

    entry_changed = _entry_file_changed(
        abs_path,
        float(record.get("file_mtime") or 0.0),
        str(record.get("content_sha") or ""),
    )

    include_mtimes = record.get("include_mtimes")
    if not isinstance(include_mtimes, dict):
        include_mtimes = {}
    changed_includes = sum(
        1
        for path, mtime in include_mtimes.items()
        if Path(path) != abs_path and _include_changed(Path(path), float(mtime or 0.0))
    )

    changed = changed_includes + (1 if entry_changed else 0)
    total = len([p for p in include_mtimes if Path(p) != abs_path]) + 1
    verdict = grade(changed, total, forced_major=entry_changed)
    detail = "the verified file itself changed" if entry_changed else ""
    return Freshness(verdict, changed, total, subject=subject, detail=detail, scope=scope)
