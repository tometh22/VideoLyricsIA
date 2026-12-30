"""Tests para POST /retry/{job_id}:
1. El corte anterior, la aprobación y edit_count sobreviven al enqueue.
   El reset a 0 ocurre solo cuando el render nuevo termina (from_retry).
2. AuditLog captura previous_status REAL (no "processing" tras mutate).
"""

from datetime import datetime, timezone
import uuid

import pytest

from database import Job as JobModel, AuditLog, JobOutboxEvent


@pytest.fixture(autouse=True)
def _isolate_retry_endpoint_from_background_render(monkeypatch):
    """Keep endpoint-state assertions independent of a real fallback thread."""
    import main

    monkeypatch.setattr(main, "enqueue_pipeline", lambda **_kwargs: "queued:test")


def _create_error_job(db, edit_count: int = 3, tenant_id: str = "default"):
    """Crea job en status=error con input_r2_key para que /retry pase
    los checks de retryability (status in ('error','validation_failed')
    + input_r2_key presente)."""
    job_id = uuid.uuid4().hex[:12]
    job = JobModel(
        job_id=job_id,
        user_id=1,
        tenant_id=tenant_id,
        artist="Test",
        song_title="Retry Test",
        filename="test.mp3",
        status="error",
        delivery_profile="youtube",
        progress=42,
        edit_count=edit_count,
        error="Worker died mid-render",
        input_r2_key="inputs/test/track.wav",  # required para retry
    )
    db.add(job)
    db.commit()
    return job_id


def test_retry_keeps_the_previous_cut_until_the_new_render_succeeds(
    client, admin_token, db,
):
    """Enqueue must not wipe lyric_video / short / thumbnail, the approval
    or the edit budget. run_pipeline(from_retry=True) resets the budget
    only after the new files land, so a job at the edit limit is not
    stuck once the retry actually succeeds."""
    job_id = _create_error_job(db, edit_count=3)
    row = db.query(JobModel).filter(JobModel.job_id == job_id).one()
    row.approved_by = 1
    row.approved_at = datetime.now(timezone.utc)
    row.completed_at = datetime.now(timezone.utc)
    row.video_url = f"/outputs/{job_id}/lyric_video.mp4"
    row.short_url = f"/outputs/{job_id}/short.mp4"
    row.thumbnail_url = f"/outputs/{job_id}/thumbnail.jpg"
    row.s3_keys = {
        "video": f"outputs/{job_id}/lyric_video.mp4",
        "short": f"outputs/{job_id}/short.mp4",
        "thumbnail": f"outputs/{job_id}/thumbnail.jpg",
        "umg_master": f"outputs/{job_id}/umg_master.mov",
        "umg_short": f"outputs/{job_id}/umg_short.mov",
    }
    db.commit()

    res = client.post(
        f"/retry/{job_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert res.status_code == 200, f"expected 200, got {res.status_code}: {res.text[:200]}"

    db.expire_all()
    fresh = db.query(JobModel).filter(JobModel.job_id == job_id).first()
    assert fresh is not None
    assert fresh.status == "processing"
    assert fresh.edit_count == 3
    assert fresh.approved_by == 1
    assert fresh.approved_at is not None
    assert fresh.completed_at is not None
    assert fresh.video_url.endswith("lyric_video.mp4")
    assert fresh.short_url.endswith("short.mp4")
    assert fresh.thumbnail_url.endswith("thumbnail.jpg")
    assert fresh.s3_keys["video"].endswith("lyric_video.mp4")
    assert fresh.s3_keys["umg_master"].endswith("umg_master.mov")
    assert fresh.s3_keys["umg_short"].endswith("umg_short.mov")
    event = (
        db.query(JobOutboxEvent)
        .filter(JobOutboxEvent.job_id == job_id)
        .one()
    )
    assert event.payload["pipeline_kwargs"]["from_retry"] is True


def test_retry_audit_log_captures_actual_previous_status(client, admin_token, db):
    """AuditLog debe registrar `previous_status` ANTES del mutate.
    Bug viejo: capturaba job.status después de mutarlo a "processing",
    así que TODOS los retry logs decían previous_status="processing"
    (inservible para forensics)."""
    job_id = _create_error_job(db, edit_count=0)

    res = client.post(
        f"/retry/{job_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert res.status_code == 200

    db.expire_all()
    log = (
        db.query(AuditLog)
        .filter(AuditLog.action == "job.retry")
        .order_by(AuditLog.id.desc())
        .first()
    )
    assert log is not None, "AuditLog entry for retry no se creó"
    assert log.detail.get("job_id") == job_id
    assert log.detail.get("previous_status") == "error", (
        f"AuditLog.previous_status debería ser 'error' (status antes del retry), "
        f"quedó '{log.detail.get('previous_status')}'. Bug del capture-after-mutate."
    )


def test_retry_preserves_artist_song_title(client, admin_token, db):
    """Regression: campos que NO deberían tocarse en retry siguen
    intactos."""
    job_id = _create_error_job(db, edit_count=2)
    db.expire_all()
    pre = db.query(JobModel).filter(JobModel.job_id == job_id).first()
    pre_artist = pre.artist
    pre_song = pre.song_title

    res = client.post(
        f"/retry/{job_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert res.status_code == 200

    db.expire_all()
    fresh = db.query(JobModel).filter(JobModel.job_id == job_id).first()
    assert fresh.artist == pre_artist
    assert fresh.song_title == pre_song
    assert fresh.input_r2_key is not None  # input se preserva
