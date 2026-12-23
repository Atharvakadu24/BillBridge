from __future__ import annotations

from typing import Protocol

from app.jobs.service import ClaimedJob


class TransientJobError(Exception):
    """Retryable error raised by a job handler."""


class PermanentJobError(Exception):
    """Non-retryable error raised by a job handler (transitions job to dead)."""


class JobHandler(Protocol):
    """Extension point for executing a claimed extraction job outside DB transactions."""

    def handle(self, job: ClaimedJob) -> str | None:
        """Process `job` and optionally return the model name used."""
