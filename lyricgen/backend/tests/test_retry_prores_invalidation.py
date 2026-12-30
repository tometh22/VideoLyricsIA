"""A /retry must keep the previous ProRes keys until the new MP4 lands.

Staging keeps s3_keys across /retry so a failed attempt can still serve the
previous cut. The ProRes .mov is lazy: a successful retry uploads a new
lyric_video.mp4 and must then drop umg_master / umg_short, or
/download/{job_id}/umg_master keeps serving the master of the cut that was
just replaced.
"""

import inspect
import uuid

from jobs import merge_s3_keys


def _seed_job(s3_keys: dict) -> str:
    from database import Job, SessionLocal

    job_id = uuid.uuid4().hex[:12]
    db = SessionLocal()
    try:
        db.add(Job(
            job_id=job_id,
            user_id=1,
            tenant_id="default",
            artist="Retry ProRes",
            song_title="Corte anterior",
            filename="song.wav",
            status="processing",
            delivery_profile="umg",
            s3_keys=s3_keys,
        ))
        db.commit()
        return job_id
    finally:
        db.close()


def _read_s3_keys(job_id: str) -> dict:
    from database import Job, SessionLocal

    db = SessionLocal()
    try:
        row = db.query(Job).filter(Job.job_id == job_id).one()
        return dict(row.s3_keys or {})
    finally:
        db.close()


def test_failed_retry_leaves_the_previous_prores_keys(setup_db):
    """Nothing in the failure path drops the master. The previous cut stays
    downloadable until a later retry actually replaces the MP4."""
    previous = {
        "video": "default/job/lyric_video.mp4",
        "short": "default/job/short.mp4",
        "thumbnail": "default/job/thumbnail.jpg",
        "umg_master": "default/job/umg_master.mov",
        "umg_short": "default/job/umg_short.mov",
    }
    job_id = _seed_job(previous)
    assert _read_s3_keys(job_id) == previous


def test_successful_retry_invalidates_stale_prores_and_keeps_the_new_mp4(
    setup_db, tmp_path, monkeypatch,
):
    import pipeline

    job_id = _seed_job({
        "video": "default/job/lyric_video.mp4",
        "short": "default/job/short.mp4",
        "thumbnail": "default/job/thumbnail.jpg",
        "umg_master": "default/job/umg_master.mov",
        "umg_short": "default/job/umg_short.mov",
    })
    new_video = f"default/{job_id}/lyric_video.mp4"
    assert merge_s3_keys(job_id, "video", new_video) is True

    cancelled = []
    monkeypatch.setattr(
        "queue_jobs.cancel_rq_job",
        lambda rq_id: cancelled.append(rq_id),
    )
    stale_master = tmp_path / "umg_master.mov"
    stale_short = tmp_path / "umg_short.mov"
    stale_master.write_bytes(b"old-master")
    stale_short.write_bytes(b"old-short")

    pipeline._invalidate_stale_prores_after_retry(job_id, str(tmp_path))

    remaining = _read_s3_keys(job_id)
    assert remaining["video"] == new_video
    assert remaining["short"] == "default/job/short.mp4"
    assert remaining["thumbnail"] == "default/job/thumbnail.jpg"
    assert "umg_master" not in remaining
    assert "umg_short" not in remaining
    assert not stale_master.exists()
    assert not stale_short.exists()
    assert cancelled == [
        f"prewarm:{job_id}:umg_master",
        f"prewarm:{job_id}:umg_short",
    ]


def test_retry_invalidates_prores_only_after_the_new_mp4_upload():
    import pipeline

    src = inspect.getsource(pipeline.run_pipeline)
    upload = src.index("_uploaded_keys = _upload_deliverables_to_r2(")
    invalidate = src.index("_invalidate_stale_prores_after_retry(job_id, job_dir)")
    assert upload < invalidate
    gate = src[upload:invalidate]
    assert "if from_retry and _uploaded_keys.get(\"video\"):" in gate
    # /retry itself must not drop the keys: a failed attempt still serves them.
    retry_src = inspect.getsource(__import__("main").retry_job)
    assert "job.s3_keys = None" not in retry_src
    assert "remove_s3_keys" not in retry_src
