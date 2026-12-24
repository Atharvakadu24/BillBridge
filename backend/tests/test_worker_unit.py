from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from app.config import WorkerSettings
from app.jobs.service import ClaimedJob, calculate_backoff_seconds, sanitize_job_error
from app.worker.runner import DocumentWorker

pytestmark = pytest.mark.unit


def test_worker_settings_defaults_and_validation() -> None:
    settings = WorkerSettings.from_env({})
    assert settings.worker_id.startswith("worker-")
    assert settings.poll_interval_seconds == 1.0
    assert settings.lease_timeout_seconds == 300
    assert settings.base_backoff_seconds == 5.0
    assert settings.max_backoff_seconds == 300.0

    with pytest.raises(ValueError, match="WORKER_POLL_INTERVAL_SECONDS"):
        WorkerSettings.from_env({"WORKER_POLL_INTERVAL_SECONDS": "0"})

    with pytest.raises(ValueError, match="WORKER_LEASE_TIMEOUT_SECONDS"):
        WorkerSettings.from_env({"WORKER_LEASE_TIMEOUT_SECONDS": "-5"})

    with pytest.raises(ValueError, match="WORKER_MAX_BACKOFF_SECONDS"):
        WorkerSettings.from_env(
            {
                "WORKER_BASE_BACKOFF_SECONDS": "30",
                "WORKER_MAX_BACKOFF_SECONDS": "10",
            }
        )


@pytest.mark.parametrize(
    ("attempts", "base", "cap", "expected"),
    [
        (1, 5.0, 300.0, 5.0),
        (2, 5.0, 300.0, 10.0),
        (3, 5.0, 300.0, 20.0),
        (4, 5.0, 30.0, 30.0),
        (10, 5.0, 60.0, 60.0),
    ],
)
def test_calculate_backoff_seconds_is_deterministic_and_bounded(
    attempts: int,
    base: float,
    cap: float,
    expected: float,
) -> None:
    assert calculate_backoff_seconds(attempts, base_seconds=base, max_seconds=cap) == expected


def test_sanitize_job_error_strips_newlines_and_bounds_length() -> None:
    assert sanitize_job_error(RuntimeError("")) == "RuntimeError"
    msg = sanitize_job_error(ValueError("line1\nline2\r\n" + "x" * 300))
    assert "\n" not in msg
    assert len(msg) == 256
    assert msg.startswith("ValueError: line1 line2")


def test_worker_without_handler_never_claims_or_falsely_completes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim_called = False

    def _unexpected_claim(*args: object, **kwargs: object) -> object:
        nonlocal claim_called
        claim_called = True
        return None

    monkeypatch.setattr("app.worker.runner.claim_next_job", _unexpected_claim)
    monkeypatch.setattr("app.worker.runner.recover_expired_jobs", lambda *a, **kw: [])

    worker = DocumentWorker(
        object(),  # type: ignore[arg-type]
        settings=WorkerSettings(worker_id="unit-worker-1"),
        handler=None,
    )
    assert worker.run_once() is False
    assert claim_called is False


def test_worker_isolates_handler_exception_and_stops_gracefully(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    fake_job = ClaimedJob(
        id=uuid.uuid4(),
        org_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        status="running",
        stage="queued",
        attempts=1,
        max_attempts=3,
        run_after=now,
        locked_at=now,
        locked_by="unit-worker-2",
        started_at=now,
    )
    failed_calls: list[tuple[uuid.UUID, bool]] = []

    class _BoomHandler:
        def handle(self, job: ClaimedJob) -> str | None:
            raise RuntimeError("transient upstream timeout")

    monkeypatch.setattr("app.worker.runner.recover_expired_jobs", lambda *a, **kw: [])
    monkeypatch.setattr("app.worker.runner.claim_next_job", lambda *a, **kw: fake_job)

    def _record_fail(*args: object, **kwargs: object) -> str:
        failed_calls.append((kwargs["job_id"], kwargs["transient"]))  # type: ignore[arg-type]
        return "queued"

    monkeypatch.setattr("app.worker.runner.fail_job", _record_fail)

    worker = DocumentWorker(
        object(),  # type: ignore[arg-type]
        settings=WorkerSettings(worker_id="unit-worker-2", poll_interval_seconds=0.01),
        handler=_BoomHandler(),
    )
    assert worker.run_once() is True
    assert failed_calls == [(fake_job.id, True)]

    worker.request_stop()
    worker.run_forever()
    assert worker.stop_requested is True


def test_worker_dead_letters_job_for_unregistered_stage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    fake_job = ClaimedJob(
        id=uuid.uuid4(),
        org_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        status="running",
        stage="unknown_stage",
        attempts=1,
        max_attempts=3,
        run_after=now,
        locked_at=now,
        locked_by="unit-worker-stage",
        started_at=now,
    )
    failed_calls: list[tuple[uuid.UUID, bool, str]] = []
    completed_calls: list[uuid.UUID] = []

    monkeypatch.setattr("app.worker.runner.recover_expired_jobs", lambda *a, **kw: [])
    monkeypatch.setattr("app.worker.runner.claim_next_job", lambda *a, **kw: fake_job)

    def _record_fail(*args: object, **kwargs: object) -> str:
        failed_calls.append(
            (kwargs["job_id"], kwargs["transient"], str(kwargs["error_message"]))  # type: ignore[arg-type]
        )
        return "dead"

    monkeypatch.setattr("app.worker.runner.fail_job", _record_fail)
    monkeypatch.setattr(
        "app.worker.runner.complete_job",
        lambda *a, **kw: completed_calls.append(kw["job_id"]),  # type: ignore[arg-type]
    )

    class _NoopHandler:
        def handle(self, job: ClaimedJob) -> str | None:
            raise AssertionError("Handler should not run for unregistered stage.")

    worker = DocumentWorker(
        object(),  # type: ignore[arg-type]
        settings=WorkerSettings(worker_id="unit-worker-stage"),
        stage_handlers={"queued": _NoopHandler()},
    )
    assert worker.run_once() is True
    assert completed_calls == []
    assert len(failed_calls) == 1
    assert failed_calls[0][0] == fake_job.id
    assert failed_calls[0][1] is False
    assert "No handler registered" in failed_calls[0][2]
