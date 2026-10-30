"""The wire probe's library: a Probe case's loading, its recording, the judge of a Probe record, and the port to ``claude``."""

from ._case import (
    Case,
    CaseRefused,
    Roots,
    StagedCase,
    load,
    plan_copies,
    plugin_name,
    repository_root,
    stage,
)
from ._judge import EXIT_FAIL, EXIT_INCONCLUSIVE, EXIT_PASS, EXIT_VOID, ProbeVerdict, judge
from ._record import RecordingError, record
from ._session import ClaudeCLI, Conversation, Session

__all__ = [
    "EXIT_FAIL",
    "EXIT_INCONCLUSIVE",
    "EXIT_PASS",
    "EXIT_VOID",
    "Case",
    "CaseRefused",
    "ClaudeCLI",
    "Conversation",
    "ProbeVerdict",
    "RecordingError",
    "Roots",
    "Session",
    "StagedCase",
    "judge",
    "load",
    "plan_copies",
    "plugin_name",
    "record",
    "repository_root",
    "stage",
]
