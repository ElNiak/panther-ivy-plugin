"""The preserved-output store, written from a hook.

A **preserved output** lives at ``<state>/preserved/<sub-kind>/<digest>`` under
its home's state directory, where the digest is the SHA-256 of its bytes in
full hex. A citation names it by ``{digest, size, sub_kind}``, so the text it
names cannot change underneath it, and identical bytes are stored once per
sub-kind and home. Nothing here deletes, moves or renames a file once written.

A file is written once, without a lock: through a temporary name ending in
``.tmp``, renamed to its digest name, and skipped when the name is there. Two
writers of one name hold the same bytes, so neither can spoil the other.

The engine keeps a tool's whole output in the same store, through its own copy
of this writer (``ivy_lsp/mcp/tools/preserved.py``); hooks never import the
engine, so :func:`write_once` and :data:`NOT_PRESERVED` are held equal to the
engine's by ``tests/test_hooks_preserved_store.py``. The two differ in how the
home is found, by design: the engine is handed a protocol by its caller, and a
hook resolves the home itself (``journal_destination``) and passes it here.

Every file kept here lasts: the store is never rotated, and its directory is
tracked in git, so what a hook preserves is a file the person commits.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

from lib.workflow_state.context import _state_dir, home_label
from lib.workflow_state.pointer_resolver import in_its_protocol
from lib.workflow_state.record_schema import PRESERVED_DIR, PRESERVED_SUB_KINDS

#: Every reason starts so; a pointer is a dict.
NOT_PRESERVED = "not preserved: "


def write_once(folder: Path, name: str, content: bytes) -> Path:
    """Write *content* as *name* in *folder*, unless the name is there.

    A file already under the name is left as it is, its date included: the
    name says its bytes are these. A new file is written whole through a
    temporary name, so no reader ever finds a part of it under the name.

    Args:
        folder: The directory; made when missing.
        name: The file's name, derived from *content* by the caller.
        content: The file's bytes.

    Returns:
        The file's absolute path.

    Raises:
        OSError: The folder could not be made or the file not written, or a link takes it out of
            its protocol's folder.
    """
    path = folder / name
    in_its_protocol(str(path))
    if path.exists():
        return path.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".{name}.{os.getpid()}.tmp"
    try:
        tmp.write_bytes(content)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return path.resolve()


def store_path(home: str, sub_kind: str, digest: str) -> Path:
    """The path a preserved output of *home* is kept at.

    Args:
        home: The home directory, as ``journal_destination`` returns it.
        sub_kind: One of the closed sub-kinds.
        digest: The SHA-256 of the output's bytes, in full hex.

    Returns:
        ``<home>/.panther-ivy/preserved/<sub_kind>/<digest>``.
    """
    return _state_dir(home) / PRESERVED_DIR / sub_kind / digest


def preserve(home: str, sub_kind: str, content: bytes) -> dict[str, Any] | str:
    """Keep *content* in *home*'s store and return its pointer.

    Never raises on the filesystem: a write that fails is a reason, because
    keeping a copy must not cost the hook that keeps it.

    Args:
        home: The home directory, already resolved by the caller.
        sub_kind: One of the closed sub-kinds.
        content: The bytes to keep, whole.

    Returns:
        ``{digest, size, sub_kind, protocol}``, where ``protocol`` names the
        home as the engine's pointer does (a protocol, or ``plugin``), or a
        sentence starting :data:`NOT_PRESERVED` saying why nothing was kept.

    Raises:
        ValueError: *sub_kind* is not one of the closed sub-kinds.
    """
    if sub_kind not in PRESERVED_SUB_KINDS:
        raise ValueError(
            f"unknown preserved sub-kind {sub_kind!r}; expected one of "
            f"{list(PRESERVED_SUB_KINDS)}"
        )
    digest = hashlib.sha256(content).hexdigest()
    path = store_path(home, sub_kind, digest)
    try:
        write_once(path.parent, digest, content)
    except OSError as exc:
        return f"{NOT_PRESERVED}writing it under {path.parent} failed: {exc}"
    return {
        "digest": digest,
        "size": len(content),
        "sub_kind": sub_kind,
        "protocol": home_label(home),
    }
