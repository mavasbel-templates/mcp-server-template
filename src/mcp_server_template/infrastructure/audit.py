"""mcp-infrastructure: AuditLog adapter writing one line per event to stderr."""

from __future__ import annotations

import sys


class StderrAuditLog:
    def record(self, event: str) -> None:
        print(f"audit {event}", file=sys.stderr)
