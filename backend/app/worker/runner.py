from __future__ import annotations

import logging
import signal
import threading
import time
from collections.abc import Mapping
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.config import (
    DatabaseSettings,
    ExtractionSettings,
    PreprocessingSettings,
    StorageSettings,
    WorkerSettings,
)
from app.db.session import create_db_engine, create_session_factory
from app.jobs.service import (
    StaleJobLeaseError,
    advance_job_stage,
    claim_next_job,
    complete_job,
    fail_job,
    recover_expired_jobs,
    sanitize_job_error,
)
from app.storage.local import LocalStorageBackend
from app.worker.handler import JobHandler, PermanentJobError

logger = logging.getLogger(__name__)


class DocumentWorker:
    """Polling worker executing claimed jobs outside database transactions."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        settings: WorkerSettings,
        handler: JobHandler | None = None,
        stage_handlers: Mapping[str, JobHandler] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._handler = handler
        self._stage_handlers = dict(stage_handlers) if stage_handlers is not None else None
        self._stop_event = threading.Event()
        self._last_recovery_monotonic = 0.0

    @property
    def worker_id(self) -> str:
        return self._settings.worker_id

    @property
    def stop_requested(self) -> bool:
        return self._stop_event.is_set()

    def request_stop(self) -> None:
        self._stop_event.set()

    def maybe_recover_expired_jobs(self) -> int:
        now_mono = time.monotonic()
        if (
            self._last_recovery_monotonic > 0.0
            and (now_mono - self._last_recovery_monotonic)
            < self._settings.recovery_interval_seconds
        ):
            return 0
        self._last_recovery_monotonic = now_mono
        recovered = recover_expired_jobs(
            self._session_factory,
            lease_timeout_seconds=self._settings.lease_timeout_seconds,
        )
        if recovered:
            logger.info(
                "Recovered expired extraction jobs.",
                extra={"worker_id": self.worker_id, "recovered_count": len(recovered)},
            )
        return len(recovered)

    def run_once(self) -> bool:
        """Run one recovery check and at most one claim-handle-transition cycle."""
        try:
            self.maybe_recover_expired_jobs()
        except Exception as exc:
            logger.warning(
                "Lease recovery sweep failed.",
                extra={"worker_id": self.worker_id, "error_type": type(exc).__name__},
            )

        # Never claim or falsely mark jobs succeeded when no handler is registered.
        if self._handler is None and not self._stage_handlers:
            return False

        job = claim_next_job(self._session_factory, worker_id=self.worker_id)
        if job is None:
            return False

        active_handler: JobHandler | None
        if self._stage_handlers is not None:
            active_handler = self._stage_handlers.get(job.stage)
            if active_handler is None:
                self._safe_fail(
                    job.org_id,
                    job.id,
                    PermanentJobError(f"No handler registered for stage {job.stage!r}."),
                    transient=False,
                )
                return True
        else:
            active_handler = self._handler

        if active_handler is None:
            return False

        logger.info(
            "Claimed extraction job.",
            extra={
                "worker_id": self.worker_id,
                "job_id": str(job.id),
                "org_id": str(job.org_id),
                "stage": job.stage,
                "attempt": job.attempts,
            },
        )

        # Handler runs strictly outside any open DB transaction or checked-out connection.
        try:
            model_used = active_handler.handle(job)
        except StaleJobLeaseError:
            logger.warning(
                "Skipped persistence because job lease was lost.",
                extra={"worker_id": self.worker_id, "job_id": str(job.id)},
            )
            return True
        except PermanentJobError as exc:
            self._safe_fail(job.org_id, job.id, exc, transient=False)
            return True
        except Exception as exc:
            self._safe_fail(job.org_id, job.id, exc, transient=True)
            return True

        try:
            if self._stage_handlers is not None and job.stage in {"queued", "preprocessing"}:
                advance_job_stage(
                    self._session_factory,
                    org_id=job.org_id,
                    job_id=job.id,
                    worker_id=self.worker_id,
                    next_stage="extraction",
                )
                logger.info(
                    "Advanced job to extraction stage.",
                    extra={"worker_id": self.worker_id, "job_id": str(job.id)},
                )
            elif (
                self._stage_handlers is not None
                and job.stage == "extraction"
                and "grounding" in self._stage_handlers
            ):
                advance_job_stage(
                    self._session_factory,
                    org_id=job.org_id,
                    job_id=job.id,
                    worker_id=self.worker_id,
                    next_stage="grounding",
                )
                logger.info(
                    "Advanced job to grounding stage.",
                    extra={"worker_id": self.worker_id, "job_id": str(job.id)},
                )
            elif (
                self._stage_handlers is not None
                and job.stage == "grounding"
                and "validation" in self._stage_handlers
            ):
                advance_job_stage(
                    self._session_factory,
                    org_id=job.org_id,
                    job_id=job.id,
                    worker_id=self.worker_id,
                    next_stage="validation",
                )
                logger.info(
                    "Advanced job to validation stage.",
                    extra={"worker_id": self.worker_id, "job_id": str(job.id)},
                )
            elif (
                self._stage_handlers is not None
                and job.stage == "validation"
                and "confidence" in self._stage_handlers
            ):
                advance_job_stage(
                    self._session_factory,
                    org_id=job.org_id,
                    job_id=job.id,
                    worker_id=self.worker_id,
                    next_stage="confidence",
                )
                logger.info(
                    "Advanced job to confidence stage.",
                    extra={"worker_id": self.worker_id, "job_id": str(job.id)},
                )
            elif (
                self._stage_handlers is not None
                and job.stage == "confidence"
                and "invoice" in self._stage_handlers
            ):
                advance_job_stage(
                    self._session_factory,
                    org_id=job.org_id,
                    job_id=job.id,
                    worker_id=self.worker_id,
                    next_stage="invoice",
                )
                logger.info(
                    "Advanced job to invoice stage.",
                    extra={"worker_id": self.worker_id, "job_id": str(job.id)},
                )
            else:
                complete_job(
                    self._session_factory,
                    org_id=job.org_id,
                    job_id=job.id,
                    worker_id=self.worker_id,
                    model_used=model_used,
                )
                logger.info(
                    "Completed extraction job.",
                    extra={"worker_id": self.worker_id, "job_id": str(job.id)},
                )
        except StaleJobLeaseError:
            logger.warning(
                "Skipped completion because job lease was lost.",
                extra={"worker_id": self.worker_id, "job_id": str(job.id)},
            )
        except Exception as exc:
            logger.warning(
                "Failed to persist job completion.",
                extra={
                    "worker_id": self.worker_id,
                    "job_id": str(job.id),
                    "error_type": type(exc).__name__,
                },
            )
        return True

    def _safe_fail(self, org_id: Any, job_id: Any, exc: Exception, *, transient: bool) -> None:
        try:
            new_status = fail_job(
                self._session_factory,
                org_id=org_id,
                job_id=job_id,
                worker_id=self.worker_id,
                error_message=sanitize_job_error(exc),
                transient=transient,
                base_backoff_seconds=self._settings.base_backoff_seconds,
                max_backoff_seconds=self._settings.max_backoff_seconds,
            )
            logger.warning(
                "Recorded extraction job failure.",
                extra={
                    "worker_id": self.worker_id,
                    "job_id": str(job_id),
                    "new_status": new_status,
                    "error_type": type(exc).__name__,
                },
            )
        except StaleJobLeaseError:
            logger.warning(
                "Skipped failure transition because job lease was lost.",
                extra={"worker_id": self.worker_id, "job_id": str(job_id)},
            )
        except Exception as persist_exc:
            logger.warning(
                "Failed to persist job failure.",
                extra={
                    "worker_id": self.worker_id,
                    "job_id": str(job_id),
                    "error_type": type(persist_exc).__name__,
                },
            )

    def run_forever(self) -> None:
        """Poll for jobs until stop_requested is set."""
        logger.info("Worker started.", extra={"worker_id": self.worker_id})
        while not self._stop_event.is_set():
            try:
                did_work = self.run_once()
            except Exception as exc:
                logger.warning(
                    "Unexpected worker loop error.",
                    extra={"worker_id": self.worker_id, "error_type": type(exc).__name__},
                )
                did_work = False
            if not did_work:
                self._stop_event.wait(timeout=self._settings.poll_interval_seconds)
        logger.info("Worker stopped.", extra={"worker_id": self.worker_id})


def build_extraction_provider(extraction_settings: ExtractionSettings) -> Any:
    """Construct the configured ExtractionProvider without contacting external services."""
    from app.extraction.ollama import OllamaExtractionProvider
    from app.extraction.provider import TransientExtractionError

    if extraction_settings.provider == "ollama":
        return OllamaExtractionProvider(
            base_url=extraction_settings.ollama_base_url,
            model_name=extraction_settings.ollama_model,
            timeout_seconds=extraction_settings.ollama_timeout_seconds,
        )

    class _UnconfiguredProvider:
        def extract(self, request: Any) -> Any:
            raise TransientExtractionError("Extraction provider is disabled (none).")

    return _UnconfiguredProvider()


def main() -> None:
    """Executable entry point for running the BillBridge background worker."""
    from app.confidence.handler import ConfidenceHandler
    from app.extraction.handler import ExtractionHandler
    from app.grounding.handler import GroundingHandler
    from app.invoices.handler import InvoiceMaterializationHandler
    from app.preprocessing.handler import PreprocessingHandler
    from app.validation.handler import ValidationHandler

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    db_settings = DatabaseSettings.from_env()
    worker_settings = WorkerSettings.from_env()
    storage_settings = StorageSettings.from_env()
    preproc_settings = PreprocessingSettings.from_env()
    extraction_settings = ExtractionSettings.from_env()

    engine = create_db_engine(db_settings.runtime_url, echo=db_settings.sql_echo)
    session_factory = create_session_factory(engine)
    storage = LocalStorageBackend(
        root_dir=storage_settings.local_storage_root,
        max_size_bytes=storage_settings.max_upload_size_bytes,
    )
    preproc_handler = PreprocessingHandler(
        session_factory,
        storage=storage,
        settings=preproc_settings,
        lease_timeout_seconds=worker_settings.lease_timeout_seconds,
    )
    provider = build_extraction_provider(extraction_settings)

    extraction_handler = ExtractionHandler(
        session_factory,
        storage=storage,
        provider=provider,
        lease_timeout_seconds=worker_settings.lease_timeout_seconds,
    )
    grounding_handler = GroundingHandler(
        session_factory,
        storage=storage,
        lease_timeout_seconds=worker_settings.lease_timeout_seconds,
    )
    validation_handler = ValidationHandler(
        session_factory,
        storage=storage,
        lease_timeout_seconds=worker_settings.lease_timeout_seconds,
    )
    confidence_handler = ConfidenceHandler(
        session_factory,
        storage=storage,
        lease_timeout_seconds=worker_settings.lease_timeout_seconds,
    )
    invoice_handler = InvoiceMaterializationHandler(
        session_factory,
        storage=storage,
        lease_timeout_seconds=worker_settings.lease_timeout_seconds,
    )
    worker = DocumentWorker(
        session_factory,
        settings=worker_settings,
        stage_handlers={
            "queued": preproc_handler,
            "preprocessing": preproc_handler,
            "extraction": extraction_handler,
            "grounding": grounding_handler,
            "validation": validation_handler,
            "confidence": confidence_handler,
            "invoice": invoice_handler,
        },
    )

    def _handle_signal(_signum: int, _frame: Any) -> None:
        worker.request_stop()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        worker.run_forever()
    finally:
        engine.dispose()
