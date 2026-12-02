"""Queue the same full-audio reference hypothesis the transcription worker uses.

The unavailable marker is written first, in the caller's transaction, so a
missing Gemini result never blocks review. This module only upgrades that
marker when the recording is still the one that was queued and nobody has
approved the manual pass yet.
"""

from __future__ import annotations

import logging
import os
import tempfile

logger = logging.getLogger(__name__)


def reference_rq_job_id(job_id: str, audio_sha256: str, audio_revision: int) -> str:
    """Stable id so a second enqueue of the same recording does not duplicate."""
    return f"reference:{job_id}:{audio_sha256}:{int(audio_revision)}"


def enqueue_reference_generation(
    job_id: str,
    *,
    audio_sha256: str,
    audio_revision: int,
    artist: str = "",
    title: str = "",
    workload_class: str = "interactive",
) -> str:
    """Enqueue one complete-audio Gemini hypothesis for this SHA and revision.

    Redis being down does not remove the unavailable marker already stored
    on the job. The returned token says whether a worker was queued.
    """
    rq_job_id = reference_rq_job_id(job_id, audio_sha256, int(audio_revision))
    if not job_id or not audio_sha256:
        return f"skipped:{rq_job_id}"
    try:
        from queue_jobs import _ENVIRONMENT, _init_redis, rq_payload_metadata
        connection, _default_queue, _enterprise_queue = _init_redis()
        if connection is None:
            if _ENVIRONMENT in {"production", "prod", "staging"}:
                logger.error(
                    "Reference generation not queued; Redis is required job=%s",
                    job_id,
                )
            return f"skipped:{rq_job_id}"
        from rq import Queue
        from rq.exceptions import NoSuchJobError
        from rq.job import Job as RQJob

        try:
            existing = RQJob.fetch(rq_job_id, connection=connection)
            status = existing.get_status(refresh=True)
            value = str(getattr(status, "value", status) or "").lower()
            if value in {"queued", "started", "deferred", "scheduled"}:
                return rq_job_id
            existing.delete()
        except NoSuchJobError:
            pass
        queue_name = (
            "transcription_batch" if workload_class == "batch" else "transcription"
        )
        queue = Queue(queue_name, connection=connection)
        queue.enqueue(
            run_reference_hypothesis_job,
            args=(job_id, audio_sha256, int(audio_revision)),
            kwargs={"artist": artist or "", "title": title or ""},
            job_id=rq_job_id,
            job_timeout=int(os.environ.get("REFERENCE_HYPOTHESIS_TIMEOUT", "300")),
            result_ttl=500,
            failure_ttl=7 * 24 * 3600,
            meta=rq_payload_metadata(
                "reference_hypothesis",
                db_job_id=job_id,
                workload_class=workload_class or "interactive",
            ),
        )
        return rq_job_id
    except Exception:
        logger.warning(
            "Reference generation enqueue failed job=%s", job_id, exc_info=True,
        )
        return f"skipped:{rq_job_id}"


def run_reference_hypothesis_job(
    job_id: str,
    audio_sha256: str,
    audio_revision: int,
    artist: str = "",
    title: str = "",
) -> dict:
    """Derive one full-audio hypothesis and store it if the marker is still due.

    Failures leave the unavailable marker in place. They do not change the
    job status and they do not replace a reference bound to other audio.
    """
    from quality_cache import sha256_file
    from reference_hypothesis import (
        build_from_candidate,
        reference_generation_may_replace,
        validate_binding,
    )

    import storage
    from database import Job, SessionLocal

    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.job_id == job_id).first()
        if job is None:
            return {"status": "missing"}
        if (
            str(job.input_audio_sha256 or "") != str(audio_sha256)
            or int(job.audio_revision or 0) != int(audio_revision)
        ):
            return {"status": "stale_audio"}
        current = (job.transcription_quality or {}).get("reference_hypothesis")
        if not reference_generation_may_replace(
            current,
            audio_sha256=audio_sha256,
            audio_revision=int(audio_revision),
        ):
            return {"status": "left_in_place"}
        source_key = str(job.input_r2_key or "")
        filename = os.path.basename(job.filename or "audio.bin") or "audio.bin"
    finally:
        db.close()

    if not source_key or not storage.is_enabled():
        return {"status": "audio_unavailable"}

    try:
        with tempfile.TemporaryDirectory(prefix=f"genly-reference-{job_id}-") as tmp:
            local_path = os.path.join(tmp, filename)
            if not storage.download_object(source_key, local_path):
                return {"status": "audio_unavailable"}
            if sha256_file(local_path) != audio_sha256:
                return {"status": "audio_hash_mismatch"}
            from pipeline import _gemini_derive_lyrics_from_full_audio
            derived = _gemini_derive_lyrics_from_full_audio(
                local_path, artist=artist or "", song=title or "",
            )
    except Exception:
        logger.warning(
            "Reference generation failed before persistence job=%s",
            job_id, exc_info=True,
        )
        return {"status": "generation_failed"}

    hypothesis, manual = build_from_candidate(
        {
            "text": derived or "",
            "provider": "gemini-2.5-flash-audio",
            "source_kind": "gemini_complete_audio_derived",
            "complete_audio_verified": True,
            "source_version": {
                "model": "gemini-2.5-flash",
                "audio_scope": "complete",
                "generated_by": "reference_generation",
            },
        },
        fallback_text="",
        audio_sha256=audio_sha256,
        audio_revision=int(audio_revision),
    )
    if manual:
        return {"status": "still_unavailable"}

    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.job_id == job_id).with_for_update().first()
        if job is None:
            return {"status": "missing"}
        if (
            str(job.input_audio_sha256 or "") != str(audio_sha256)
            or int(job.audio_revision or 0) != int(audio_revision)
        ):
            db.rollback()
            return {"status": "stale_audio"}
        quality = dict(job.transcription_quality or {})
        if not reference_generation_may_replace(
            quality.get("reference_hypothesis"),
            audio_sha256=audio_sha256,
            audio_revision=int(audio_revision),
        ):
            db.rollback()
            return {"status": "left_in_place"}
        ok, reason = validate_binding(
            hypothesis,
            audio_sha256=audio_sha256,
            audio_revision=int(audio_revision),
        )
        if not ok:
            db.rollback()
            return {"status": reason}
        quality["reference_hypothesis"] = hypothesis
        quality.pop("reference_hypothesis_unavailable", None)
        quality.pop("manual_full_review_required", None)
        job.transcription_quality = quality
        db.commit()
        return {"status": "replaced", "reference_sha256": hypothesis["reference_sha256"]}
    except Exception:
        db.rollback()
        logger.warning(
            "Reference generation persistence failed job=%s", job_id, exc_info=True,
        )
        return {"status": "generation_failed"}
    finally:
        db.close()
