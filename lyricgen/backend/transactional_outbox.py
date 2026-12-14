"""Transactional publication for stateful jobs.

The database mutation and this intent are committed together.  Redis/RQ is
then a delivery mechanism, not the source of truth, so an ambiguous enqueue
timeout never requires rewinding an editor revision (the classic ABA bug).
"""

from __future__ import annotations

import logging
import uuid
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

logger = logging.getLogger(__name__)


OUTBOX_CONSUMER_MIN_LEASE_SECONDS = 3900
OUTBOX_DEFAULT_MAX_ATTEMPTS = 12


class OutboxDeliveryError(RuntimeError):
    """A classified publication failure.

    Outbox rows are durable state, so storing only ``RuntimeError`` makes an
    incident impossible to diagnose and causes non-retryable rollout/config
    results to spin forever.  Keep the public exception small and safe: the
    code is persisted, while the original exception remains available to the
    caller/logging path.
    """

    def __init__(self, code: str, *, retryable: bool = True):
        self.code = str(code)[:96] or "outbox_delivery_failed"
        self.retryable = bool(retryable)
        super().__init__(self.code)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    # SQLite drops timezone metadata even for timezone=True columns.  The
    # persisted value was written in UTC, so restore that contract on read.
    return value.replace(tzinfo=timezone.utc)


def _outbox_consumer_lease_seconds() -> int:
    """Keep one edit claim exclusive beyond the 3600-second RQ timeout."""
    try:
        configured = int(os.environ.get(
            "JOB_OUTBOX_CONSUMER_LEASE_SECONDS",
            str(OUTBOX_CONSUMER_MIN_LEASE_SECONDS),
        ))
    except (TypeError, ValueError):
        configured = OUTBOX_CONSUMER_MIN_LEASE_SECONDS
    return max(OUTBOX_CONSUMER_MIN_LEASE_SECONDS, configured)


def _outbox_stale_processing_seconds() -> int:
    """Never let the reconciler steal a claim before its consumer lease."""
    try:
        configured = int(os.environ.get(
            "JOB_OUTBOX_STALE_PROCESSING_SECONDS",
            str(OUTBOX_CONSUMER_MIN_LEASE_SECONDS),
        ))
    except (TypeError, ValueError):
        configured = OUTBOX_CONSUMER_MIN_LEASE_SECONDS
    return max(_outbox_consumer_lease_seconds(), configured)


def _outbox_max_attempts() -> int:
    """Bound transient outbox retries so a broken dependency cannot spin.

    Twelve attempts is long enough to cover a rolling deploy or a short R2 /
    Redis incident while still producing a visible terminal state within a
    bounded window. Operators can raise it for a controlled recovery.
    """
    try:
        configured = int(os.environ.get(
            "JOB_OUTBOX_MAX_ATTEMPTS", str(OUTBOX_DEFAULT_MAX_ATTEMPTS),
        ))
    except (TypeError, ValueError):
        configured = OUTBOX_DEFAULT_MAX_ATTEMPTS
    return max(1, min(configured, 100))


def _outbox_error_code(exc: Exception) -> str:
    code = getattr(exc, "code", None)
    if code:
        return str(code)[:140]
    # Generic dependency exceptions are deliberately classified without
    # persisting their messages, which may contain provider/request details.
    return type(exc).__name__[:140] or "outbox_delivery_failed"


def _outbox_retry_delay_seconds(attempts: int) -> int:
    return min(300, max(5, 2 ** min(int(attempts), 8)))


def _consumer_failure_code(exc: BaseException) -> str:
    """Stable, secret-free code persisted when a consumer raises.

    ``BackgroundDegraded.family`` is included so a later terminalization can
    tell a content rejection from a provider outage without re-running the
    pipeline. The exception message itself is never stored.
    """
    name = type(exc).__name__ or "Exception"
    family = getattr(exc, "family", None)
    if family in {"content", "provider"}:
        return f"consumer_failed:{name}:{family}"[:140]
    return f"consumer_failed:{name}"[:140]


def _family_from_consumer_error(last_error: str | None) -> str | None:
    text = str(last_error or "")
    marker = "BackgroundDegraded:"
    idx = text.find(marker)
    if idx < 0:
        return None
    family = text[idx + len(marker):].split(":", 1)[0]
    if family in {"content", "provider"}:
        return family
    return None


_LIFECYCLE_EVENT_TYPES = frozenset({
    "edit.enqueue",
    "pipeline.enqueue",
    "transcription.enqueue",
})
_ATTEMPT_COLUMN_BY_EVENT = {
    "pipeline.enqueue": "active_pipeline_attempt_id",
    "transcription.enqueue": "active_transcription_attempt_id",
}


def event_owns_terminal_update(db, job, event_id: str, event_type: str) -> bool:
    """Whether failing this event may change the user-visible job status.

    Quality and correction publications are advisory. Pipeline and
    transcription events own the row only while ``active_*_attempt_id``
    still points at them. An edit owns it until a later lifecycle event
    (another edit, or a /retry pipeline) exists. The check runs under
    ``update_job``'s row lock.
    """
    if event_type not in _LIFECYCLE_EVENT_TYPES:
        return False
    column = _ATTEMPT_COLUMN_BY_EVENT.get(event_type)
    if column is not None:
        owner = str(getattr(job, column, "") or "")
        if owner and owner != str(event_id):
            return False
    from database import JobOutboxEvent

    event = db.query(JobOutboxEvent).filter(
        JobOutboxEvent.id == str(event_id),
    ).first()
    if event is None or event.job_id != job.job_id:
        return False
    later = (
        db.query(JobOutboxEvent.id)
        .filter(
            JobOutboxEvent.job_id == job.job_id,
            JobOutboxEvent.id != str(event_id),
            JobOutboxEvent.event_type.in_(tuple(_LIFECYCLE_EVENT_TYPES)),
            JobOutboxEvent.created_at > event.created_at,
        )
        .first()
    )
    return later is None


def _event_is_superseded(db, event) -> bool:
    """True when a newer lifecycle publication already owns this job.

    Advisory events (quality, correction) are not lifecycle owners and are
    never treated as superseded here.
    """
    if str(event.event_type or "") not in _LIFECYCLE_EVENT_TYPES:
        return False
    from database import Job

    job = db.query(Job).filter(Job.job_id == event.job_id).first()
    if job is None:
        return False
    return not event_owns_terminal_update(
        db, job, str(event.id), str(event.event_type or ""),
    )


def _surface_exhausted_outbox_job(
    job_id: str,
    *,
    event_id: str,
    family: str | None = None,
    event_type: str = "",
) -> None:
    """Leave a user-visible terminal job state when the outbox gives up.

    The RQ failure callback only runs when that job's own retries are
    exhausted. A later retry that finds the event already ``failed`` returns
    without entering the pipeline, so the callback never fires — the row has
    to be terminal here. A success-shaped status is left alone.

    A content rejection that was mislabeled as a provider outage (the
    fallback filename bug) is corrected when the stored verdict says the
    cache was kept via ``recovered_from_unsafe_generation``.

    The write is fenced to ``event_id``. A quality publication, or a
    pipeline attempt that a newer /retry already replaced, must not mark
    that replacement as error.
    """
    from database import Job, SessionLocal
    from job_states import ACTIVE_STATUSES
    from jobs import bind_terminal_outbox_fence, update_job

    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.job_id == job_id).first()
        if job is None:
            return
        if not event_owns_terminal_update(db, job, event_id, event_type):
            logger.info(
                "[OUTBOX] exhausted event %s (%s) does not own job %s",
                event_id, event_type, job_id,
            )
            return
        status = str(job.status or "")
        validation = job.validation_result if isinstance(job.validation_result, dict) else {}
        unsafe_content = bool(validation.get("recovered_from_unsafe_generation"))
        error_text = str(job.error or "")
    finally:
        db.close()

    wants_content = family == "content" or unsafe_content
    in_flight = status in ACTIVE_STATUSES
    misleading_provider = wants_content and error_text.startswith(
        "El servicio de fondos tuvo una interrupción momentánea"
    )
    if not in_flight and not misleading_provider:
        return

    with bind_terminal_outbox_fence(event_id, event_type):
        if wants_content or family == "provider":
            from queue_jobs import BG_ATTENTION_CATEGORY_PREFIX, _BG_ATTENTION_COPY

            fam = "content" if wants_content else "provider"
            code = (
                "pipeline_background_attention"
                if event_type == "pipeline.enqueue"
                else "edit_background_attention"
            )
            update_job(
                job_id,
                status="error",
                error=_BG_ATTENTION_COPY[fam][:500],
                error_category=f"{BG_ATTENTION_CATEGORY_PREFIX}:{fam}",
                error_code=code,
            )
            return
        if not in_flight:
            return
        update_job(
            job_id,
            status="error",
            error=(
                "No pudimos completar el cambio después de varios intentos. "
                "Tu trabajo está guardado — podés reintentar."
            )[:500],
            error_code="outbox_attempts_exhausted",
        )


def create_outbox_event(
    db,
    *,
    job_id: str,
    event_type: str,
    dedupe_key: str,
    payload: dict[str, Any],
):
    from database import JobOutboxEvent

    existing = db.query(JobOutboxEvent).filter(
        JobOutboxEvent.dedupe_key == str(dedupe_key)[:160],
    ).first()
    if existing is not None:
        return existing
    event = JobOutboxEvent(
        id=str(uuid.uuid4()),
        job_id=job_id,
        event_type=str(event_type)[:64],
        dedupe_key=str(dedupe_key)[:160],
        payload=dict(payload),
        status="pending",
        attempts=0,
        available_at=_now(),
        created_at=_now(),
    )
    db.add(event)
    db.flush()
    return event


def create_quality_outbox_event(
    db,
    *,
    job,
    revision: int,
    segments: list[dict],
    quality: dict | None,
    reason: str,
):
    """Persist a content-free quality publication intent with the mutation."""
    if not isinstance(quality, dict) or not quality.get("unsafe_windows"):
        return None
    from transcription_quality import segments_hash

    snapshot_hash = segments_hash(segments)
    audio_revision = int(getattr(job, "audio_revision", 0) or 0)
    audio_sha256 = str(getattr(job, "input_audio_sha256", "") or "").lower()
    return create_outbox_event(
        db,
        job_id=job.job_id,
        event_type="quality.enqueue",
        dedupe_key=(
            f"quality:{job.job_id}:{int(revision)}:{snapshot_hash[:20]}:"
            f"{audio_revision}:{audio_sha256[:20]}"
        ),
        payload={
            "expected_revision": int(revision),
            "expected_segments_hash": snapshot_hash,
            "expected_audio_revision": audio_revision,
            "expected_audio_sha256": audio_sha256,
            "filename": str(getattr(job, "filename", "") or ""),
            "tenant_id": str(getattr(job, "tenant_id", "") or ""),
            "reason": str(reason)[:64],
            "allow_audio_identity_backfill": True,
        },
    )


def create_pipeline_outbox_event(
    db,
    *,
    job,
    purpose: str,
    mp3_path: str | None,
    artist: str,
    style: str,
    plan: str,
    tenant_id: str,
    pipeline_kwargs: dict[str, Any],
):
    """Commit-ready intent for a render pipeline invocation."""
    # Every render (generate, edit, retry, campaign, art track) passes here:
    # the title card and the portal snapshot both come from the Job, so the
    # UMG-canonical artist/title is fixed once, before anything is drawn.
    try:
        from umg_metadata import normalize_job

        fixed = normalize_job(db, job)
    except Exception:  # pragma: no cover - a name check never blocks a render
        logger.warning("[OUTBOX] metadata normalization skipped job=%s", job.job_id, exc_info=True)
        fixed = None
    if fixed is not None:
        artist = fixed.artist
        if "song_title" in pipeline_kwargs:
            pipeline_kwargs = {**pipeline_kwargs, "song_title": fixed.title}
    event = create_outbox_event(
        db,
        job_id=job.job_id,
        event_type="pipeline.enqueue",
        dedupe_key=f"pipeline:{job.job_id}:{uuid.uuid4()}",
        payload={
            "purpose": str(purpose)[:32],
            "mp3_path": mp3_path,
            "artist": artist,
            "style": style,
            "plan": plan,
            "tenant_id": tenant_id,
            "pipeline_kwargs": dict(pipeline_kwargs),
        },
    )
    job.active_pipeline_attempt_id = event.id
    return event


def create_transcription_outbox_event(
    db,
    *,
    job,
    audio_path: str,
    transcription_kwargs: dict[str, Any],
    request_fingerprint: str = "",
    idempotency_key_hash: str = "",
):
    """Commit-ready intent for a transcription invocation."""
    event = create_outbox_event(
        db,
        job_id=job.job_id,
        event_type="transcription.enqueue",
        dedupe_key=f"transcription:{job.job_id}:{uuid.uuid4()}",
        payload={
            "audio_path": audio_path,
            "transcription_kwargs": dict(transcription_kwargs),
            "request_fingerprint": str(request_fingerprint)[:64],
            "idempotency_key_hash": str(idempotency_key_hash)[:64],
        },
    )
    job.active_transcription_attempt_id = event.id
    return event


def _publish(
    event,
    *,
    edit_publisher: Callable[..., str | None] | None = None,
    pipeline_publisher: Callable[..., str | None] | None = None,
    transcription_publisher: Callable[..., str | None] | None = None,
) -> str | None:
    payload = dict(event.payload or {})
    if event.event_type == "correction.enqueue":
        from queue_jobs import enqueue_correction_learning
        from database import SessionLocal, Job
        with SessionLocal() as snapshot_db:
            job = snapshot_db.query(Job).filter_by(job_id=event.job_id).one()
            if (job.input_audio_sha256 != payload.get('audio_sha256')
                    or job.audio_revision != payload.get('audio_revision')):
                raise OutboxDeliveryError('correction_audio_snapshot_stale', retryable=False)
        rq_id = enqueue_correction_learning(event.job_id, str(payload['approved_version_id']),
                                            source_confidence='operational_review')
        if str(rq_id).startswith('disabled:'):
            raise OutboxDeliveryError('correction_capture_disabled', retryable=False)
        return rq_id
    if event.event_type == "edit.enqueue":
        if edit_publisher is None:
            from queue_jobs import enqueue_edit as edit_publisher

        return edit_publisher(
            job_id=event.job_id,
            edit_type=str(payload["edit_type"]),
            edit_params=dict(payload.get("edit_params") or {}),
            plan=str(payload.get("plan") or "100"),
            tenant_id=str(payload.get("tenant_id") or ""),
            workload_class=str(payload.get("workload_class") or "interactive"),
            publication_id=str(event.id),
            publication_dedupe_key=str(event.dedupe_key),
        )
    if event.event_type == "quality.enqueue":
        from queue_jobs import (
            _valid_quality_audio_identity,
            enqueue_transcription_quality,
            ensure_legacy_audio_identity,
        )

        audio_revision = int(payload.get("expected_audio_revision") or 0)
        audio_sha256 = str(payload.get("expected_audio_sha256") or "").lower()
        if not _valid_quality_audio_identity(audio_revision, audio_sha256):
            identity = ensure_legacy_audio_identity(event.job_id)
            if not identity:
                raise OutboxDeliveryError("audio_identity_backfill_pending")
            audio_revision = int(identity["audio_revision"])
            audio_sha256 = str(identity["audio_sha256"])
        result = enqueue_transcription_quality(
            event.job_id,
            expected_revision=int(payload["expected_revision"]),
            expected_segments_hash=str(payload["expected_segments_hash"]),
            filename=str(payload.get("filename") or ""),
            tenant_id=str(payload.get("tenant_id") or ""),
            expected_audio_revision=audio_revision,
            expected_audio_sha256=audio_sha256,
            publication_id=str(event.id),
            publication_dedupe_key=str(event.dedupe_key),
        )
        if str(result).startswith(("disabled:", "rollout-excluded:")):
            # Quality analysis is advisory. A disabled or excluded rollout is
            # a deliberate terminal outcome, not a transient delivery error.
            raise OutboxDeliveryError(
                str(result).split(":", 1)[0] + "_quality_delivery",
                retryable=False,
            )
        if str(result).startswith(("rollout:", "identity-missing:")):
            raise OutboxDeliveryError(
                str(result).split(":", 1)[0] + "_quality_delivery",
            )
        return result
    if event.event_type == "pipeline.enqueue":
        if pipeline_publisher is None:
            from queue_jobs import enqueue_pipeline as pipeline_publisher

        return pipeline_publisher(
            job_id=event.job_id,
            mp3_path=payload.get("mp3_path"),
            artist=str(payload.get("artist") or ""),
            style=str(payload.get("style") or "oscuro"),
            plan=str(payload.get("plan") or "100"),
            tenant_id=str(payload.get("tenant_id") or ""),
            publication_id=str(event.id),
            publication_dedupe_key=str(event.dedupe_key),
            **dict(payload.get("pipeline_kwargs") or {}),
        )
    if event.event_type == "transcription.enqueue":
        if transcription_publisher is None:
            from queue_jobs import enqueue_transcription as transcription_publisher

        return transcription_publisher(
            event.job_id,
            str(payload.get("audio_path") or ""),
            publication_id=str(event.id),
            publication_dedupe_key=str(event.dedupe_key),
            **dict(payload.get("transcription_kwargs") or {}),
        )
    raise OutboxDeliveryError(
        f"unsupported_event_type:{event.event_type}", retryable=False,
    )


def dispatch_outbox_event(
    event_id: str,
    *,
    raise_on_error: bool = False,
    edit_publisher: Callable[..., str | None] | None = None,
    pipeline_publisher: Callable[..., str | None] | None = None,
    transcription_publisher: Callable[..., str | None] | None = None,
) -> dict:
    from database import JobOutboxEvent, SessionLocal

    db = SessionLocal()
    try:
        event = db.query(JobOutboxEvent).filter(
            JobOutboxEvent.id == event_id,
        ).with_for_update().first()
        if event is None:
            return {"status": "missing", "event_id": event_id}
        if event.status in {"dispatched", "processing", "consumed", "failed", "skipped"}:
            return {"status": event.status, "event_id": event_id, "deduplicated": True}
        if _aware(event.available_at) and _aware(event.available_at) > _now():
            return {"status": "deferred", "event_id": event_id}
        # The cap also applies when a previous consumer failure (or a stale
        # claim) put the row back to pending. Without this, a successful
        # republish never consults JOB_OUTBOX_MAX_ATTEMPTS.
        if int(event.attempts or 0) >= _outbox_max_attempts():
            event.status = "failed"
            event.last_error = (
                f"{event.last_error or 'attempts_exhausted'}:attempts={event.attempts}"
            )[:160]
            event.available_at = _now()
            job_id = event.job_id
            event_type = str(event.event_type or "")
            family = _family_from_consumer_error(event.last_error)
            db.commit()
            try:
                _surface_exhausted_outbox_job(
                    job_id, event_id=event_id, family=family, event_type=event_type,
                )
            except Exception:
                logger.exception(
                    "[OUTBOX] could not surface exhausted event %s", event_id,
                )
            return {
                "status": "failed", "event_id": event_id,
                "error": "attempts_exhausted", "attempts": event.attempts,
            }
        try:
            rq_id = _publish(
                event,
                edit_publisher=edit_publisher,
                pipeline_publisher=pipeline_publisher,
                transcription_publisher=transcription_publisher,
            )
        except Exception as exc:
            event.attempts = int(event.attempts or 0) + 1
            error_code = _outbox_error_code(exc)
            retryable = bool(getattr(exc, "retryable", True))
            exhausted = event.attempts >= _outbox_max_attempts()
            if retryable and not exhausted:
                event.status = "pending"
                event.last_error = error_code
                event.available_at = _now() + timedelta(
                    seconds=_outbox_retry_delay_seconds(event.attempts),
                )
            else:
                # ``skipped`` is intentional for advisory quality rollouts;
                # ``failed`` means a retryable dependency never recovered.
                event.status = "failed" if retryable else "skipped"
                event.last_error = (
                    f"{error_code}:attempts={event.attempts}"
                )[:160]
                event.available_at = _now()
            terminal_job_id = event.job_id if event.status == "failed" else ""
            terminal_type = str(event.event_type or "")
            db.commit()
            if terminal_job_id:
                try:
                    _surface_exhausted_outbox_job(
                        terminal_job_id, event_id=event_id, event_type=terminal_type,
                    )
                except Exception:
                    logger.exception(
                        "[OUTBOX] could not surface failed publish %s", event_id,
                    )
            if raise_on_error:
                raise
            return {
                "status": event.status, "event_id": event_id,
                "error": error_code, "attempts": event.attempts,
            }
        event.status = "dispatched"
        event.dispatched_at = _now()
        event.last_error = None
        event.attempts = int(event.attempts or 0) + 1
        db.commit()
        return {"status": "dispatched", "event_id": event_id, "rq_job_id": rq_id}
    finally:
        db.close()


def dispatch_pending_outbox_events(*, limit: int = 50) -> dict:
    from database import JobOutboxEvent, SessionLocal

    db = SessionLocal()
    try:
        # A worker can disappear after claiming but before RQ records failure.
        # Do not strand that event forever; the threshold exceeds the edit
        # job timeout so a legitimately long render cannot be stolen.
        stale_seconds = _outbox_stale_processing_seconds()
        stale_cutoff = _now() - timedelta(seconds=stale_seconds)
        stale = db.query(JobOutboxEvent).filter(
            JobOutboxEvent.status == "processing",
            JobOutboxEvent.processing_at < stale_cutoff,
        ).with_for_update().all()
        exhausted_stale: list[tuple[str, str, str, str | None]] = []
        for event in stale:
            event.processing_at = None
            event.processing_token = None
            event.available_at = _now()
            if int(event.attempts or 0) >= _outbox_max_attempts():
                # A dead worker must not republish an event that already
                # burned its attempts. Same cap as a consumer exception.
                event.status = "failed"
                event.last_error = (
                    f"{event.last_error or 'stale_consumer_exhausted'}:"
                    f"attempts={event.attempts}"
                )[:160]
                exhausted_stale.append((
                    event.id, event.job_id, str(event.event_type or ""),
                    event.last_error,
                ))
            else:
                event.status = "pending"
                event.last_error = "stale_consumer_recovered"
        if stale:
            db.commit()
        for stale_event_id, job_id, event_type, last_error in exhausted_stale:
            try:
                _surface_exhausted_outbox_job(
                    job_id,
                    event_id=stale_event_id,
                    family=_family_from_consumer_error(last_error),
                    event_type=event_type,
                )
            except Exception:
                logger.exception(
                    "[OUTBOX] could not surface stale exhausted event job=%s",
                    job_id,
                )
        ids = [row.id for row in (
            db.query(JobOutboxEvent)
            .filter(
                JobOutboxEvent.status == "pending",
                JobOutboxEvent.available_at <= _now(),
            )
            .order_by(JobOutboxEvent.created_at.asc())
            .limit(max(1, min(int(limit), 200)))
            .all()
        )]
    finally:
        db.close()
    results = [dispatch_outbox_event(event_id) for event_id in ids]
    return {
        "attempted": len(results),
        "dispatched": sum(item.get("status") == "dispatched" for item in results),
        "pending": sum(item.get("status") == "pending" for item in results),
        "failed": sum(item.get("status") == "failed" for item in results),
        "skipped": sum(item.get("status") == "skipped" for item in results),
    }


def _claim_outbox_consumer(
    event_id: str, dedupe_key: str, token: str, *, lease_seconds: int | None = None,
) -> str:
    """Claim one event execution; stale claims are recoverable by RQ retry."""
    from database import JobOutboxEvent, SessionLocal

    effective_lease = max(
        OUTBOX_CONSUMER_MIN_LEASE_SECONDS,
        int(lease_seconds) if lease_seconds is not None
        else _outbox_consumer_lease_seconds(),
    )

    db = SessionLocal()
    try:
        event = db.query(JobOutboxEvent).filter(
            JobOutboxEvent.id == event_id,
        ).with_for_update().first()
        if event is None or str(event.dedupe_key) != str(dedupe_key):
            return "invalid"
        if event.status == "consumed":
            return "consumed"
        # failed/skipped are terminal. Reclaiming them is what turned a
        # bounded RQ retry into an infinite reconciler loop: the consumer
        # put the row back to pending, the reconciler published a new job,
        # and this claim incremented attempts with no ceiling.
        if event.status == "failed":
            return "failed"
        if event.status == "skipped":
            return "skipped"
        # RQ retries call the consumer directly, not dispatch. A pending or
        # dispatched row that already burned the cap must not enter the
        # pipeline again.
        if int(event.attempts or 0) >= _outbox_max_attempts():
            event.status = "failed"
            event.last_error = (
                f"{event.last_error or 'attempts_exhausted'}:"
                f"attempts={event.attempts}"
            )[:160]
            event.available_at = _now()
            db.commit()
            return "failed"
        processing_at = _aware(event.processing_at)
        if (
            event.status == "processing"
            and processing_at is not None
            and processing_at >= _now() - timedelta(seconds=effective_lease)
        ):
            return "busy"
        # A newer /retry (or a newer edit) owns the job. Mark this event
        # terminal so its RQ retry and the reconciler both stop.
        if _event_is_superseded(db, event):
            event.status = "skipped"
            event.last_error = "superseded_by_newer_attempt"
            event.processing_at = None
            event.processing_token = None
            event.available_at = _now()
            db.commit()
            return "superseded"
        event.status = "processing"
        event.processing_at = _now()
        event.processing_token = token
        event.attempts = int(event.attempts or 0) + 1
        db.commit()
        return "claimed"
    finally:
        db.close()


def _finish_outbox_consumer(
    event_id: str,
    dedupe_key: str,
    token: str,
    *,
    success: bool,
    error_code: str | None = None,
    force_status: str | None = None,
) -> str:
    """Finish a claim. Returns the resulting status, or "" if the token lost.

    A consumer failure used to unconditionally return the row to ``pending``
    with ``available_at = now``. The reconciler then republished it, and the
    attempt cap was only consulted when ``_publish`` itself raised — so a
    pipeline that kept raising (BackgroundDegraded on a bad cached
    background) retried for hours.
    """
    from database import JobOutboxEvent, SessionLocal

    db = SessionLocal()
    try:
        event = db.query(JobOutboxEvent).filter(
            JobOutboxEvent.id == event_id,
        ).with_for_update().first()
        if (
            event is None
            or str(event.dedupe_key) != str(dedupe_key)
            or str(event.processing_token or "") != str(token)
        ):
            return ""
        event.processing_at = None
        event.processing_token = None
        if success:
            event.status = "consumed"
            event.consumed_at = _now()
            event.last_error = None
        elif force_status in {"skipped", "failed"}:
            event.status = force_status
            event.last_error = (error_code or force_status)[:160]
            event.available_at = _now()
        else:
            code = (error_code or "consumer_failed")[:140]
            attempts = int(event.attempts or 0)
            if attempts >= _outbox_max_attempts():
                event.status = "failed"
                event.last_error = f"{code}:attempts={attempts}"[:160]
                event.available_at = _now()
                logger.error(
                    "[OUTBOX] event %s exhausted after %s attempts (%s)",
                    event_id, attempts, event.last_error,
                )
            else:
                # RQ still retries this same job id. Hold the reconciler off
                # for the backoff window so it does not publish a second
                # copy while those retries are in flight. When the window
                # passes and the row is still pending, republish is allowed
                # until the cap above.
                event.status = "pending"
                event.last_error = code
                event.available_at = _now() + timedelta(
                    seconds=_outbox_retry_delay_seconds(attempts),
                )
        db.commit()
        return str(event.status)
    finally:
        db.close()


def _stopped_claim(
    claim: str, job_id: str, event_id: str, event_type: str,
) -> dict | None:
    """Return a terminal result when the consumer must not run.

    ``None`` means the caller holds the claim and should execute.
    ``failed`` and ``skipped`` are not re-entered. ``superseded`` is an
    older publication whose replacement already owns the job.
    """
    if claim == "consumed":
        return {"status": "already_consumed", "event_id": event_id}
    if claim == "failed":
        _surface_terminal_outbox_claim(job_id, event_id, event_type)
        return {"status": "failed", "event_id": event_id}
    if claim in {"skipped", "superseded"}:
        return {"status": claim, "event_id": event_id}
    if claim == "busy":
        raise RuntimeError("outbox_consumer_busy")
    if claim != "claimed":
        raise RuntimeError("outbox_consumer_identity_mismatch")
    return None


def run_outbox_edit_pipeline(
    job_id: str,
    event_id: str,
    dedupe_key: str,
    edit_type: str,
    edit_params: dict,
    policy_fingerprint: str,
):
    """Idempotent event-scoped adapter around the existing edit pipeline."""
    token = str(uuid.uuid4())
    lease = _outbox_consumer_lease_seconds()
    claim = _claim_outbox_consumer(
        event_id, dedupe_key, token, lease_seconds=lease,
    )
    stopped = _stopped_claim(claim, job_id, event_id, "edit.enqueue")
    if stopped is not None:
        return stopped
    try:
        from pipeline import run_edit_pipeline
        result = run_edit_pipeline(
            job_id, edit_type, dict(edit_params or {}), policy_fingerprint,
        )
    except BaseException as exc:
        if type(exc).__name__ == "AttemptSuperseded":
            _finish_outbox_consumer(
                event_id, dedupe_key, token, success=False,
                error_code="superseded", force_status="skipped",
            )
            return {"status": "superseded", "event_id": event_id}
        final = _finish_outbox_consumer(
            event_id, dedupe_key, token, success=False,
            error_code=_consumer_failure_code(exc),
        )
        if final == "failed":
            family = (
                getattr(exc, "family", None)
                if type(exc).__name__ == "BackgroundDegraded"
                else None
            )
            try:
                _surface_exhausted_outbox_job(
                    job_id,
                    event_id=event_id,
                    family=family if family in {"content", "provider"} else None,
                    event_type="edit.enqueue",
                )
            except Exception:
                logger.exception(
                    "[OUTBOX] could not surface exhausted edit %s", event_id,
                )
        raise
    _finish_outbox_consumer(event_id, dedupe_key, token, success=True)
    return result


def _run_outbox_job(
    *,
    kind: str,
    job_id: str,
    event_id: str,
    dedupe_key: str,
    callback: Callable[[], Any],
):
    token = str(uuid.uuid4())
    claim = _claim_outbox_consumer(event_id, dedupe_key, token)
    stopped = _stopped_claim(claim, job_id, event_id, f"{kind}.enqueue")
    if stopped is not None:
        return stopped
    try:
        from jobs import bind_job_attempt
        with bind_job_attempt(kind, event_id):
            result = callback()
    except BaseException as exc:
        if type(exc).__name__ == "AttemptSuperseded":
            _finish_outbox_consumer(
                event_id, dedupe_key, token, success=False,
                error_code="superseded", force_status="skipped",
            )
            return {"status": "superseded", "event_id": event_id}
        final = _finish_outbox_consumer(
            event_id, dedupe_key, token, success=False,
            error_code=_consumer_failure_code(exc),
        )
        if final == "failed":
            family = (
                getattr(exc, "family", None)
                if type(exc).__name__ == "BackgroundDegraded"
                else None
            )
            try:
                _surface_exhausted_outbox_job(
                    job_id,
                    event_id=event_id,
                    family=family if family in {"content", "provider"} else None,
                    event_type=f"{kind}.enqueue",
                )
            except Exception:
                logger.exception(
                    "[OUTBOX] could not surface exhausted %s %s", kind, event_id,
                )
        raise
    _finish_outbox_consumer(event_id, dedupe_key, token, success=True)
    return result


def _surface_terminal_outbox_claim(job_id: str, event_id: str, event_type: str) -> None:
    """A retry that arrives after the event is already failed must not re-enter.

    The attempt that crossed the cap already recorded the failure. This call
    only fills in the user-visible job state if that attempt died before it
    could, using the family persisted on the outbox row.
    """
    from database import JobOutboxEvent, SessionLocal

    db = SessionLocal()
    try:
        event = db.query(JobOutboxEvent).filter(JobOutboxEvent.id == event_id).first()
        last_error = event.last_error if event is not None else None
        stored_type = str(event.event_type or event_type) if event is not None else event_type
    finally:
        db.close()
    try:
        _surface_exhausted_outbox_job(
            job_id,
            event_id=event_id,
            family=_family_from_consumer_error(last_error),
            event_type=stored_type,
        )
    except Exception:
        logger.exception(
            "[OUTBOX] could not surface terminal claim %s", event_id,
        )


def run_outbox_pipeline(
    job_id: str,
    event_id: str,
    dedupe_key: str,
    mp3_path: str | None,
    artist: str,
    style: str,
    pipeline_kwargs: dict,
):
    def _call():
        from pipeline import run_pipeline
        return run_pipeline(
            job_id, mp3_path, artist, style, **dict(pipeline_kwargs or {}),
        )

    return _run_outbox_job(
        kind="pipeline", job_id=job_id, event_id=event_id,
        dedupe_key=dedupe_key, callback=_call,
    )


def run_outbox_transcription(
    job_id: str,
    event_id: str,
    dedupe_key: str,
    audio_path: str,
    transcription_kwargs: dict,
):
    def _call():
        from transcription_worker import run_transcription_job
        return run_transcription_job(
            job_id, audio_path, **dict(transcription_kwargs or {}),
        )

    return _run_outbox_job(
        kind="transcription", job_id=job_id, event_id=event_id,
        dedupe_key=dedupe_key, callback=_call,
    )


def reconcile_job_outbox() -> dict:
    """RQ entry point; always arranges a successor wake-up."""
    try:
        return dispatch_pending_outbox_events()
    finally:
        try:
            from queue_jobs import ensure_job_outbox_reconciler_scheduled
            ensure_job_outbox_reconciler_scheduled()
            from queue_jobs import ensure_change_request_reconciler_scheduled
            ensure_change_request_reconciler_scheduled()
        except Exception:
            pass
