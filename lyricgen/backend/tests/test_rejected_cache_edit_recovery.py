"""Lyrics edit + rejected background cache (2026-12-14, "Lo Que Nos Mata").

A foreground edit revalidated ``bg_cached.mp4``, Gemini rejected it, and
because the edit was not ``edit_type=background`` nothing regenerated it.
The pipeline wrote ``bg_edit_policy_fallback.mp4``, the never-degrade guard
classified that filename as a provider outage, and the outbox republished
``edit.enqueue`` without ever applying JOB_OUTBOX_MAX_ATTEMPTS. Retry reused
the same cache.
"""

from datetime import datetime, timedelta, timezone
import uuid

import pytest

import pipeline as p
import transactional_outbox
from database import Job, JobOutboxEvent, SessionLocal
from tests.conftest import auth
from tests.test_custom_background import _decode_user
from database import Job as JobModel


CERTIFIED = {"passed": True, "issues": [], "policy_mode": "enforce"}
UNSAFE_RECOVERY = {
    "passed": True,
    "recovered_from_unsafe_generation": True,
    "validation_scope": "deterministic_local_fallback",
}


def test_untrusted_recovery_is_not_kept_on_inconclusive_recheck(tmp_path):
    asset = tmp_path / "bg_cached_edit.mp4"
    asset.write_bytes(b"bird")
    assert p._should_keep_certified_background(
        "lyrics",
        verdict={"passed": False, "inconclusive": True},
        prior_validation_result=UNSAFE_RECOVERY,
        asset_path=str(asset),
    ) is False


def test_real_certification_is_still_kept_on_inconclusive_recheck(tmp_path):
    asset = tmp_path / "bg_cached_edit.mp4"
    asset.write_bytes(b"veo")
    assert p._should_keep_certified_background(
        "lyrics",
        verdict={"passed": False, "inconclusive": True},
        prior_validation_result=CERTIFIED,
        asset_path=str(asset),
    ) is True


@pytest.mark.parametrize("edit_type", ["lyrics", "typography", "metadata"])
def test_foreground_edit_regenerates_a_rejected_ai_cache(edit_type):
    assert p._edit_recovers_rejected_background_by_regenerating(
        edit_type, None, ai_generated=True, prior_validation_result=CERTIFIED,
    ) is True


def test_foreground_edit_regenerates_when_only_the_recovery_flag_marks_it():
    # The recovery path clears background_ai_generated. The flag on the
    # verdict is what still says the cache is not a human upload.
    assert p._edit_recovers_rejected_background_by_regenerating(
        "lyrics", None, ai_generated=False, prior_validation_result=UNSAFE_RECOVERY,
    ) is True


def test_human_upload_and_scene_timeline_are_not_replaced():
    assert p._edit_recovers_rejected_background_by_regenerating(
        "lyrics", None, ai_generated=False, prior_validation_result=CERTIFIED,
    ) is False
    assert p._edit_recovers_rejected_background_by_regenerating(
        "lyrics",
        {"scenes": [{"id": "a"}]},
        ai_generated=True,
        prior_validation_result=CERTIFIED,
    ) is False


def test_unsafe_fallback_basename_is_the_content_family(monkeypatch):
    monkeypatch.setenv("VEO_NO_DEGRADE_GUARD", "1")
    name = p._unsafe_generation_fallback_name()
    assert name == p._CONTENT_FALLBACK_BASENAME
    with pytest.raises(p.BackgroundDegraded) as exc:
        p._guard_against_degraded_delivery(
            "job1",
            bg_image_path=f"/tmp/job1/{name}",
            is_deterministic_fallback=True,
            animation_degraded=False,
        )
    assert exc.value.family == p.BG_DEGRADE_FAMILY_CONTENT


def test_edit_pipeline_wires_regeneration_and_a_fresh_nonce():
    import inspect

    src = inspect.getsource(p.run_edit_pipeline)
    assert "_edit_recovers_rejected_background_by_regenerating(" in src
    assert "_unsafe_generation_fallback_name()" in src
    assert 'f"edit-policy-recovery-{job_id}-"' in src
    assert 'f"{os.urandom(4).hex()}"' in src
    # The provider-outage filename stays on the generation-error paths.
    assert 'filename="bg_edit_policy_fallback.mp4"' in src


def test_retry_drops_cache_blamed_by_content_attention():
    job = JobModel(bg_r2_key_cached="backgrounds/job/bg_cached.mp4")
    from main import _retry_cached_background_is_reusable

    assert _retry_cached_background_is_reusable(
        job, "worker died mid-render", "error",
    ) is True
    assert _retry_cached_background_is_reusable(
        job,
        "El servicio de fondos tuvo una interrupción momentánea y no pudimos generar tu fondo.",
        "error",
        error_category="background_attention:provider",
        validation_result=UNSAFE_RECOVERY,
    ) is False
    assert _retry_cached_background_is_reusable(
        job,
        "El fondo generado no cumplió con las reglas de contenido.",
        "error",
        error_category="background_attention:content",
        validation_result=CERTIFIED,
    ) is False
    assert _retry_cached_background_is_reusable(
        job,
        "worker died mid-render",
        "error",
        validation_result={
            "passed": False,
            "inconclusive": False,
            "issues": ["animals: A bird is perched"],
        },
    ) is False
    assert _retry_cached_background_is_reusable(
        job,
        "worker died mid-render",
        "error",
        validation_result={"passed": False, "inconclusive": True},
    ) is True


def _seed_edit_event(*, status="pending", attempts=0, job_status="editing"):
    from auth import create_user
    from database import User

    db = SessionLocal()
    try:
        job_id = uuid.uuid4().hex[:12]
        user = db.query(User).filter(User.username == "admin").first()
        if user is None:
            user = create_user(
                db, "admin", "testadmin123", None, role="admin",
                tenant_id="default", plan="unlimited", enforce_reserved=False,
            )
        db.add(Job(
            job_id=job_id, user_id=user.id, tenant_id="outbox-tests",
            artist="Test", song_title="Lo Que Nos Mata", filename="song.wav",
            status=job_status,
        ))
        db.flush()
        event = transactional_outbox.create_outbox_event(
            db, job_id=job_id, event_type="edit.enqueue",
            dedupe_key=f"edit-cap:{job_id}:{uuid.uuid4().hex[:8]}",
            payload={"edit_type": "lyrics", "edit_params": {}},
        )
        event.status = status
        event.attempts = attempts
        event_id, dedupe_key = event.id, event.dedupe_key
        db.commit()
        return job_id, event_id, dedupe_key
    finally:
        db.close()


def test_consumer_failure_stops_at_max_attempts_and_tells_the_user(monkeypatch):
    job_id, event_id, dedupe = _seed_edit_event(attempts=1)
    monkeypatch.setenv("JOB_OUTBOX_MAX_ATTEMPTS", "2")
    calls = {"n": 0}

    def _reject(*_a, **_k):
        calls["n"] += 1
        raise p.BackgroundDegraded("cache rejected", family="content")

    monkeypatch.setattr("pipeline.run_edit_pipeline", _reject)
    with pytest.raises(p.BackgroundDegraded):
        transactional_outbox.run_outbox_edit_pipeline(
            job_id, event_id, dedupe, "lyrics", {}, "policy",
        )

    db = SessionLocal()
    try:
        event = db.query(JobOutboxEvent).filter(JobOutboxEvent.id == event_id).one()
        job = db.query(Job).filter(Job.job_id == job_id).one()
        assert event.status == "failed"
        assert "BackgroundDegraded:content" in (event.last_error or "")
        assert job.status == "error"
        assert job.error_category == "background_attention:content"
        assert "interrupción" not in (job.error or "")
        assert "contenido" in (job.error or "").lower()
    finally:
        db.close()

    # A later delivery must not re-enter the pipeline or republish the event.
    again = transactional_outbox.run_outbox_edit_pipeline(
        job_id, event_id, dedupe, "lyrics", {}, "policy",
    )
    assert again["status"] == "failed"
    assert calls["n"] == 1

    monkeypatch.setattr(
        transactional_outbox, "_publish", lambda *_a, **_k: "rq:other",
    )
    transactional_outbox.dispatch_pending_outbox_events()
    db = SessionLocal()
    try:
        event = db.query(JobOutboxEvent).filter(JobOutboxEvent.id == event_id).one()
        assert event.status == "failed"
    finally:
        db.close()


def test_consumer_failure_below_the_cap_stays_retryable(monkeypatch):
    job_id, event_id, dedupe = _seed_edit_event(attempts=0)
    monkeypatch.setenv("JOB_OUTBOX_MAX_ATTEMPTS", "5")

    def _reject(*_a, **_k):
        raise p.BackgroundDegraded("transient", family="provider")

    monkeypatch.setattr("pipeline.run_edit_pipeline", _reject)
    with pytest.raises(p.BackgroundDegraded):
        transactional_outbox.run_outbox_edit_pipeline(
            job_id, event_id, dedupe, "lyrics", {}, "policy",
        )

    db = SessionLocal()
    try:
        event = db.query(JobOutboxEvent).filter(JobOutboxEvent.id == event_id).one()
        assert event.status == "pending"
        assert transactional_outbox._aware(event.available_at) > transactional_outbox._now()
        event.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()

    monkeypatch.setattr(
        transactional_outbox, "_publish", lambda *_a, **_k: "rq:again",
    )
    result = transactional_outbox.dispatch_outbox_event(event_id)
    assert result["status"] == "dispatched"


def test_dispatch_refuses_an_already_exhausted_pending_event(monkeypatch):
    _job_id, event_id, _dedupe = _seed_edit_event(attempts=4)
    monkeypatch.setenv("JOB_OUTBOX_MAX_ATTEMPTS", "2")

    def _boom(*_a, **_k):
        raise AssertionError("exhausted event must not be published")

    monkeypatch.setattr(transactional_outbox, "_publish", _boom)
    result = transactional_outbox.dispatch_outbox_event(event_id)
    assert result["status"] == "failed"
    db = SessionLocal()
    try:
        event = db.query(JobOutboxEvent).filter(JobOutboxEvent.id == event_id).one()
        assert event.status == "failed"
    finally:
        db.close()


def test_stale_processing_at_the_cap_is_not_republished(monkeypatch):
    job_id, event_id, _dedupe = _seed_edit_event(status="processing", attempts=3)
    db = SessionLocal()
    try:
        event = db.query(JobOutboxEvent).filter(JobOutboxEvent.id == event_id).one()
        event.processing_at = datetime.now(timezone.utc) - timedelta(hours=3)
        event.processing_token = str(uuid.uuid4())
        event.last_error = "consumer_failed:BackgroundDegraded:content"
        db.commit()
    finally:
        db.close()
    monkeypatch.setenv("JOB_OUTBOX_MAX_ATTEMPTS", "2")
    monkeypatch.setenv("JOB_OUTBOX_STALE_PROCESSING_SECONDS", "300")
    monkeypatch.setattr(
        transactional_outbox, "_publish", lambda *_a, **_k: "rq:other",
    )
    transactional_outbox.dispatch_pending_outbox_events()
    db = SessionLocal()
    try:
        event = db.query(JobOutboxEvent).filter(JobOutboxEvent.id == event_id).one()
        job = db.query(Job).filter(Job.job_id == job_id).one()
        assert event.status == "failed"
        assert job.status == "error"
        assert job.error_category == "background_attention:content"
    finally:
        db.close()


def test_mislabelled_provider_outage_is_corrected_when_the_cache_was_unsafe(monkeypatch):
    job_id, event_id, dedupe = _seed_edit_event(attempts=1, job_status="editing")
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.job_id == job_id).one()
        job.validation_result = dict(UNSAFE_RECOVERY)
        job.error = (
            "El servicio de fondos tuvo una interrupción momentánea y no pudimos "
            "generar tu fondo."
        )
        job.status = "error"
        job.error_category = "background_attention:provider"
        db.commit()
    finally:
        db.close()
    monkeypatch.setenv("JOB_OUTBOX_MAX_ATTEMPTS", "2")
    monkeypatch.setattr(
        "pipeline.run_edit_pipeline",
        lambda *_a, **_k: (_ for _ in ()).throw(
            p.BackgroundDegraded("cache rejected", family="provider")
        ),
    )
    with pytest.raises(p.BackgroundDegraded):
        transactional_outbox.run_outbox_edit_pipeline(
            job_id, event_id, dedupe, "lyrics", {}, "policy",
        )
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.job_id == job_id).one()
        assert job.error_category == "background_attention:content"
        assert "interrupción" not in (job.error or "")
        assert "contenido" in (job.error or "").lower()
    finally:
        db.close()


def test_retry_endpoint_does_not_reuse_an_unsafe_cached_background(
    client, user_token, db, monkeypatch,
):
    me = _decode_user(client, user_token)
    jid = uuid.uuid4().hex[:12]
    cached = f"backgrounds/{jid}/bg_cached.mp4"
    db.add(JobModel(
        job_id=jid, user_id=me["id"], tenant_id=me["tenant_id"],
        artist="Test", song_title="Lo Que Nos Mata", filename="a.mp3",
        status="error",
        error=(
            "El servicio de fondos tuvo una interrupción momentánea y no pudimos "
            "generar tu fondo. Tu trabajo está guardado — reintentá el fondo en un "
            "momento."
        ),
        error_category="background_attention:provider",
        validation_result=dict(UNSAFE_RECOVERY),
        input_r2_key=f"inputs/{me['tenant_id']}/{jid}/a.mp3",
        bg_r2_key_cached=cached,
    ))
    db.commit()
    captured = {}
    monkeypatch.setattr("main.enqueue_pipeline", lambda **kw: captured.update(kw) or "rq")
    try:
        response = client.post(f"/retry/{jid}", headers=auth(user_token))
        assert response.status_code == 200, response.text
        assert captured.get("bg_r2_key") is None
        assert response.json().get("preserved_background") is False
    finally:
        db.query(JobModel).filter(JobModel.job_id == jid).delete(synchronize_session=False)
        db.commit()
