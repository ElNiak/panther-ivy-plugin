"""The handle: a hook names a statusline section, and the package files it.

A hook builds one :class:`Statusline` from its payload's session id and the group the session has
selected, then writes, clears or reads a section by its name. Which file the section is in, who
may lock it, whether its value is stamped and what a new launch does to it belong to the section's
entry in the catalogue (``catalogue.py``), never to the hook.

No verb raises for what the disk or the resolver does: the cache is presentation, and a status bar
that cannot be updated must never fail the hook whose real work has already happened. A write or a
clear reports it in its :class:`WriteOutcome`, which the hook's line is composed from; a read
gives ``None`` and warns.
"""

# pyright: reportMissingTypeArgument=false
from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Union

from lib.statusline_cache.catalogue import SECTIONS, Home, Launch, Trim
from lib.statusline_cache.current_test import CurrentTestFile
from lib.statusline_cache.paths import (
    _VALID_PATH_COMPONENT_RE,
    _normalize_active_group,
    workspace_root_for,
)
from lib.statusline_cache.session import PROVISIONAL, SessionFile
from lib.statusline_cache.shared import (
    NO_WORKSPACE_ROOT,
    NOTHING_TO_CLEAR,
    NOTHING_TO_WRITE,
    UNCHANGED,
    UNSAFE_SESSION_ID,
    Partition,
    WriteOutcome,
    _atomic_write,
    _failed,
    _tracks_write_outcome,
)
from lib.workspace_root import launcher_workspace_root

_Files = Union[type[Partition], type[SessionFile], type[CurrentTestFile]]

_HOMES: dict[Home, _Files] = {
    Home.PARTITION: Partition,
    Home.SESSION_FILE: SessionFile,
    Home.CURRENT_TEST_FILE: CurrentTestFile,
}


def _refusal(reason: str) -> WriteOutcome:
    """The outcome of a write or a clear that looked at no file."""
    return WriteOutcome(path=None, written=False, reason=reason)


def _is_provisional(value: object) -> bool:
    return isinstance(value, dict) and value.get(PROVISIONAL) is True


class Statusline:
    """One session's statusline sections, each named and filed by the catalogue.

    The constructor is the one place that resolves the root the files are kept under: the
    launcher's (``launcher_workspace_root``), under which the session's records are too. A
    session with no Workspace root, or a resolver that raises, is not an error here; every
    write then says so in its outcome.

    Args:
        session_id: The payload's session id. A section of the session's own files needs one:
            with an empty or unsafe id its write is refused and its read gives ``None``.
        group: The group the session has selected (``lib.hook_utils.session_selection``), which
            a section filed per group goes under; none selected, or an unsafe name, is
            ``default``.
    """

    def __init__(self, session_id: str, group: str | None = None) -> None:
        self._session_id = session_id
        self._root = self._key = self._group = ""
        #: Why no file can be looked at, for each verb to say in an outcome of its own.
        self._unresolved: str | None = None
        try:
            root = launcher_workspace_root()
            key = None if root is None else workspace_root_for(root)
            self._group = _normalize_active_group(group)
        except Exception as exc:
            self._unresolved = _failed(None, exc).reason
            return
        if key is None:
            self._unresolved = NO_WORKSPACE_ROOT
            return
        self._root, self._key = str(root), str(key)

    def _refused(self, home: Home) -> WriteOutcome | None:
        """Why no file of ``home`` can be looked at for this session, or ``None``."""
        if _HOMES[home].per_session and not _VALID_PATH_COMPONENT_RE.match(
            self._session_id or ""
        ):
            return _refusal(UNSAFE_SESSION_ID)
        return None if self._unresolved is None else _refusal(self._unresolved)

    @_tracks_write_outcome
    def write(
        self,
        sections: Mapping[str, dict | Callable[[dict | None], dict]],
        *,
        skip_if: Callable[[dict | None], bool] | None = None,
    ) -> WriteOutcome:
        """Write one section, or several of one file, each replacing its prior value whole.

        The sections named together land in one locked write, with one outcome to report, so
        they must be filed in one file. A section the write does not name is left alone. Each
        one is decided under the lock: a writer that decides from the section passes
        ``skip_if``, and one that keeps part of it passes a callable, because a read made
        before the call would race another hook's write.

        **A provisional value never replaces a final one**: over a current value without the
        marker it is kept back, and the other sections are still written.

        Args:
            sections: Section name to its whole new value, or to a callable handed the current
                value (``None`` when absent or not a dict) that returns it. An empty name and
                a value that is neither are skipped. A section the catalogue stamps gets
                ``last_checked_at``, the current UTC time, unless its value supplies one.
            skip_if: Asked of each section's current value; True keeps that section as it is.
                A callable value is not called then.

        Returns:
            The outcome. ``previous`` maps each section named to its prior value. ``reason``
            is ``"unchanged"`` when every section was kept, and the file was then not touched,
            an unreadable one included. A callable that returns anything but a dict is a
            failed write (``"write failed: TypeError"``).
        """
        wanted = {
            section: value
            for section, value in (sections or {}).items()
            if section and (isinstance(value, dict) or callable(value))
        }
        if not wanted:
            return _refusal(NOTHING_TO_WRITE)
        for section in wanted:
            if section not in SECTIONS:
                return _refusal(f"{section} is not a statusline section")
        home, *others = {SECTIONS[section].home: None for section in wanted}
        if others:
            return _refusal(f"{' and '.join(wanted)} are not filed in one file")
        refused = self._refused(home)
        if refused is not None:
            return refused
        files = _HOMES[home]

        def _apply(path: Path) -> WriteOutcome:
            read = files.load(path)
            held = files.sections(read.data, self._group)
            previous: dict = {}
            values: dict = {}
            for section, new in wanted.items():
                found = held.get(section)
                current = found if isinstance(found, dict) else None
                previous[section] = current
                if skip_if is not None and skip_if(current):
                    continue
                value = new(current) if callable(new) else new
                if not isinstance(value, dict):
                    raise TypeError(
                        f"section {section!r} must be written as a dict, "
                        f"got {type(value).__name__}"
                    )
                entry = SECTIONS[section]
                if _is_provisional(value):
                    if not entry.provisional:
                        return WriteOutcome(
                            path=path,
                            written=False,
                            reason=f"{section} is never provisional",
                            previous=previous,
                        )
                    if current is not None and not _is_provisional(current):
                        continue
                values[section] = dict(value)
                if entry.stamped and "last_checked_at" not in value:
                    values[section]["last_checked_at"] = datetime.now(
                        timezone.utc
                    ).isoformat()
            if not values:
                return WriteOutcome(
                    path=path, written=False, reason=UNCHANGED, previous=previous
                )
            held.update(values)
            files.stamp(read.data, self._key)
            _atomic_write(path, read.data)
            return read.landed(path, previous)

        return self._locked(files, _apply)

    @_tracks_write_outcome
    def clear(self, section: str) -> WriteOutcome:
        """Remove one section, for a section whose absence is itself the value.

        Nothing to remove writes nothing and says so. A file that cannot be read as a cache is
        written back as the skeleton and reported ``rebuilt``: the section is gone either way,
        and leaving the file would keep the renderer's cache-error token on the bar.

        Args:
            section: The section's name.

        Returns:
            The outcome. ``previous`` maps the section to its value when one was removed.
            ``reason`` is ``"nothing to clear"`` when the file or the section is absent.
        """
        if section not in SECTIONS:
            return _refusal(f"{section} is not a statusline section")
        return self._remove(
            SECTIONS[section].home, lambda name, _value: name == section
        )

    @_tracks_write_outcome
    def start_launch(self) -> WriteOutcome:
        """Apply each section's launch rule to this session's file.

        A ``--resume`` begins a new launch of the same session, which reads the file the
        previous one left. The startup wait calls this at its first look, when only
        ``workspace/detect.py`` can have written for the launch that has begun, and that write
        is marked provisional: so every value without the marker is the previous launch's.

        Returns:
            The outcome. ``previous`` maps each section removed to its value, in the file's
            order, then the label of each part trimmed to the value it was trimmed from.
            ``reason`` is ``"nothing to clear"`` when no rule applies to what the file holds.
        """

        def _goes(name: str, value: object) -> bool:
            entry = SECTIONS.get(name)
            return (
                entry is not None
                and entry.launch is Launch.REMOVE
                and not (entry.provisional and _is_provisional(value))
            )

        return self._remove(Home.SESSION_FILE, _goes, trimming=True)

    def read(self, section: str) -> dict | None:
        """Read one section, for a hook that decides whether to act.

        No lock is taken, because an atomic replace already prevents a torn read. The value can
        therefore be out of date by the time the caller acts on it, so a caller that then writes
        passes ``skip_if`` and has the write check again under the lock. A read never rebuilds
        an unreadable file; only a write does that, and reports it.

        Args:
            section: The section's name.

        Returns:
            The section, or ``None`` when no such section is declared, the session has no file
            for it, or the file or the section is missing, unreadable or not a dict.
        """
        if section not in SECTIONS:
            return None
        home = SECTIONS[section].home
        if self._refused(home) is not None:
            return None
        files = _HOMES[home]
        try:
            read = files.load(files.path(self._root, self._session_id, self._group))
            body = read.data
            if files.reads_other_versions and read.other_version is not None:
                body = read.other_version
            found = files.sections(body, self._group).get(section)
        except Exception as exc:
            # Imported here, not at the top: neither this package nor hook_utils imports
            # the other at load time (see ``paths.py``).
            from lib.hook_utils import push_warning

            push_warning(
                f"[ivy-statusline] the {section} section was not read "
                f"({type(exc).__name__}: {exc}); treated as absent"
            )
            return None
        return found if isinstance(found, dict) else None

    def _remove(
        self,
        home: Home,
        goes: Callable[[str, object], bool],
        *,
        trimming: bool = False,
    ) -> WriteOutcome:
        """Remove the sections ``goes`` selects from one file: the body of both clears.

        Args:
            home: The file.
            goes: Handed each name in the file and its value; True removes it.
            trimming: Whether to trim the sections whose launch rule is a :class:`Trim`.

        Returns:
            The outcome, as :meth:`clear` and :meth:`start_launch` describe it.
        """
        refused = self._refused(home)
        if refused is not None:
            return refused
        files = _HOMES[home]

        def _apply(path: Path) -> WriteOutcome:
            read = files.load(path)
            held = files.sections(read.data, self._group)
            previous: dict = {
                name: value for name, value in held.items() if goes(name, value)
            }
            for name in previous:
                del held[name]
            for name in list(held) if trimming else ():
                rule = SECTIONS[name].launch if name in SECTIONS else None
                if (
                    isinstance(rule, Trim)
                    and (kept := rule.trim(held[name])) != held[name]
                ):
                    previous[rule.label] = held[name]
                    held[name] = kept
            if not previous and not read.rebuilt:
                return WriteOutcome(path=path, written=False, reason=NOTHING_TO_CLEAR)
            files.stamp(read.data, self._key)
            _atomic_write(path, read.data)
            return read.landed(
                path,
                {
                    name: value if isinstance(value, dict) else None
                    for name, value in previous.items()
                },
            )

        return self._locked(files, _apply, only_existing=True)

    def _locked(
        self,
        files: _Files,
        apply: Callable[[Path], WriteOutcome],
        *,
        only_existing: bool = False,
    ) -> WriteOutcome:
        """Run ``apply`` on this session's file of one home, under the file's lock.

        Args:
            files: The home.
            apply: Handed the file's path; reads, changes and writes it.
            only_existing: Whether an absent file is left absent, with nothing to clear.

        Returns:
            ``apply``'s outcome, or the outcome of what it or the lock raised.
        """
        path: Path | None = None
        try:
            path = target = files.path(self._root, self._session_id, self._group)
            if only_existing and not target.exists():
                return WriteOutcome(path=target, written=False, reason=NOTHING_TO_CLEAR)
            return files.locked(target, lambda: apply(target))
        except Exception as exc:
            return _failed(path, exc)
