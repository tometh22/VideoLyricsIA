"""Import an operator draft without leaving it unbound to its audio.

Direct inserts that copied ``transcription_quality`` and skipped
``reference_hypothesis`` (audit ``job.operator_draft_imported`` /
``external_import``) reached lyric approval with no hypothesis and no
machine evidence. This is the supported path: same audio copies the
bound hypothesis; any other audio gets the unavailable marker and a
normal reference-generation job.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from database import AuditLog, Job
from editor import ensure_document
from jobs import create_job
from reference_hypothesis import ensure_job_reference


def _hypothesis_of(job: Job | None) -> Any:
    quality = getattr(job, "transcription_quality", None) if job is not None else None
    if not isinstance(quality, dict):
        return None
    return quality.get("reference_hypothesis")


def import_operator_draft(
    db,
    *,
    actor_user_id: int | None,
    user_id: int,
    tenant_id: str,
    artist: str,
    filename: str,
    segments: list[dict],
    audio_sha256: str,
    audio_revision: int,
    song_title: str = "",
    style: str = "oscuro",
    input_r2_key: str | None = None,
    input_audio_etag: str | None = None,
    campaign_id: str | None = None,
    campaign_item_id: str | None = None,
    parent_job: Job | None = None,
    copied_quality: dict | None = None,
    source: str = "external_import",
    workload_class: str = "batch",
    enqueue: bool = True,
    commit: bool = True,
) -> Job:
    """Create one reviewable job and bind a reference to its audio.

    Machine evidence is not copied. A snapshot belongs to the recording
    and the segment hash that produced it; a replacement audio does not
    inherit one. The editor document is therefore created empty of evidence.
    """
    job_id = create_job(
        db,
        artist=artist,
        style=style or "oscuro",
        filename=filename,
        user_id=user_id,
        tenant_id=tenant_id,
        initial_status="transcribed_pending",
        song_title=song_title or "",
        input_r2_key=input_r2_key,
        workload_class=workload_class if workload_class == "batch" else "interactive",
        campaign_id=campaign_id,
        campaign_item_id=campaign_item_id,
        commit=False,
    )
    job = db.query(Job).filter(Job.job_id == job_id).one()
    job.parent_job_id = parent_job.job_id if parent_job is not None else None
    job.input_audio_sha256 = str(audio_sha256 or "")
    job.input_audio_etag = input_audio_etag or job.input_audio_sha256
    job.audio_revision = int(audio_revision or 0)
    job.segments_json = list(segments or [])
    job.segments_revision = 0
    job.machine_snapshot_required = False
    quality = deepcopy(copied_quality) if isinstance(copied_quality, dict) else {}
    quality.pop("pre_background_approval", None)
    job.transcription_quality = quality
    outcome = ensure_job_reference(
        job,
        donor=_hypothesis_of(parent_job),
        enqueue=enqueue,
        source_version={
            "installed_by": "operator_draft_import",
            "source": source or "external_import",
        },
    )
    document = ensure_document(
        db, job.job_id, str(tenant_id), list(segments or []),
        initial_reason="migration",
    )
    if document.machine_evidence is not None:
        raise RuntimeError("operator_draft_import_must_not_copy_machine_evidence")
    hypothesis = (job.transcription_quality or {}).get("reference_hypothesis") or {}
    db.add(AuditLog(
        user_id=actor_user_id,
        action="job.operator_draft_imported",
        detail={
            "source": source or "external_import",
            "job_id": job.job_id,
            "parent_job_id": job.parent_job_id,
            "audio_sha256": str(job.input_audio_sha256 or ""),
            "audio_revision": int(job.audio_revision or 0),
            "reference_outcome": outcome,
            "reference_sha256": hypothesis.get("reference_sha256"),
            "manual_full_review_required": bool(
                (job.transcription_quality or {}).get("manual_full_review_required")
            ),
        },
    ))
    if commit:
        db.commit()
    else:
        db.flush()
    return job
