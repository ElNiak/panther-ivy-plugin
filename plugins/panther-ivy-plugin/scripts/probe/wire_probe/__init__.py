"""The wire probe's library: the judge of a Probe record, and the port to the ``claude`` process."""

from ._judge import EXIT_FAIL, EXIT_INCONCLUSIVE, EXIT_PASS, EXIT_VOID, ProbeVerdict, judge
from ._session import ClaudeCLI, Conversation, Session

__all__ = [
    "EXIT_FAIL",
    "EXIT_INCONCLUSIVE",
    "EXIT_PASS",
    "EXIT_VOID",
    "ClaudeCLI",
    "Conversation",
    "ProbeVerdict",
    "Session",
    "judge",
]
