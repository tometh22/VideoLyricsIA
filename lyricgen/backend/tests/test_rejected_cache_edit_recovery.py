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


def test_pipeline_binds_lyrics_before_the_human_background_branch():
    import inspect

    lyrics, title = p._pipeline_lyric_context(
        [{"text": "lo que"}, {"text": "nos mata"}],
        song_title="Lo Que Nos Mata",
        mp3_path="/tmp/Artist - Lo Que Nos Mata.mp3",
    )
    assert lyrics == "lo que nos mata"
    assert title == "Lo Que Nos Mata"
    src = inspect.getsource(p.run_pipeline)
    assert src.index("_pipeline_lyric_context(") < src.index(
        "Using human-provided background"
    )
    recovery = src.index("policy-recovery-{job_id}-")
    assert "os.urandom(4).hex()" in src[recovery:recovery + 200]
    gradient = src.index(
        "bg_image_path = _write_safe_gradient_background(\n"
        "                            job_dir,\n"
        "                            style,\n"
        "                        )"
    )
    assert "_background_is_deterministic_fallback = True" in src[
        gradient:gradient + 350
    ]
    assert "_may_cache_background_asset(" in src
    assert "bg_r2_key_cached=None" in src
    done = src.index("if from_retry:")
    assert '_done_fields["edit_count"] = 0' in src[done:done + 700]
    guard = src.index("_guard_against_degraded_delivery(")
    assert "_abandon_if_pipeline_superseded(job_id)" in src[guard - 600:guard]


def test_a_gradient_is_not_a_cacheable_or_human_background():
    assert p._may_cache_background_asset(
        "/tmp/job/bg_policy_safe_fallback.mp4",
        is_deterministic_fallback=True,
    ) is False
    assert p._may_cache_background_asset(
        "/tmp/job/bg_initial_policy_fallback.mp4",
        is_deterministic_fallback=False,
    ) is False
    assert p._may_cache_background_asset(
        "/tmp/job/veo.mp4", is_deterministic_fallback=False,
    ) is True
    # A look that paints its own frame is a real cached asset, not a
    # policy fallback. Its name does not end in fallback.mp4.
    assert p._may_cache_background_asset(
        "/tmp/job/bg_look_owned.mp4", is_deterministic_fallback=False,
    ) is True
    assert p._preserved_background_is_fallback(
        "/tmp/job/bg_cached.mp4",
        "backgrounds/job/bg_cached.mp4",
        {"background_deterministic_fallback": True},
    ) is True
    assert p._preserved_background_is_fallback(
        "/tmp/job/bg_policy_safe_fallback.mp4",
        "backgrounds/job/bg_cached.mp4",
        {},
    ) is True
    assert p._preserved_background_is_fallback(
        "/tmp/job/bg_custom.mp4",
        "backgrounds/job/bg_custom.mp4",
        {"background_deterministic_fallback": True},
    ) is False
    assert p._preserved_background_is_fallback(
        "/tmp/job/bg_cached.mp4",
        "backgrounds/job/bg_cached.mp4",
        {"background_ai_generated": True},
    ) is False


def test_retry_refuses_a_cached_gradient(monkeypatch):
    from main import _retry_cached_background_is_reusable

    flagged = JobModel(
        bg_r2_key_cached="backgrounds/job/bg_cached.mp4",
        render_params={"background_deterministic_fallback": True},
    )
    assert _retry_cached_background_is_reusable(
        flagged, "worker died mid-render", "error",
    ) is False
    named = JobModel(
        bg_r2_key_cached="backgrounds/job/bg_policy_safe_fallback.mp4",
    )
    assert _retry_cached_background_is_reusable(
        named, "worker died mid-render", "error",
    ) is False
    scoped = JobModel(bg_r2_key_cached="backgrounds/job/bg_cached.mp4")
    assert _retry_cached_background_is_reusable(
        scoped, "worker died mid-render", "error",
        validation_result={"validation_scope": "deterministic_local_fallback"},
    ) is False


def test_claim_at_the_cap_does_not_rerun_and_tells_the_user(monkeypatch):
    job_id, event_id, dedupe = _seed_edit_event(
        attempts=5, job_status="processing",
    )
    monkeypatch.setenv("JOB_OUTBOX_MAX_ATTEMPTS", "2")
    calls = {"n": 0}

    def _run(*_a, **_k):
        calls["n"] += 1
        return {"status": "ok"}

    monkeypatch.setattr("pipeline.run_edit_pipeline", _run)
    result = transactional_outbox.run_outbox_edit_pipeline(
        job_id, event_id, dedupe, "lyrics", {}, "policy",
    )
    assert result["status"] == "failed"
    assert calls["n"] == 0
    db = SessionLocal()
    try:
        event = db.query(JobOutboxEvent).filter(JobOutboxEvent.id == event_id).one()
        job = db.query(Job).filter(Job.job_id == job_id).one()
        assert event.status == "failed"
        assert job.status == "error"
        assert job.error
        assert "reintentar" in job.error.lower()
    finally:
        db.close()


def test_a_newer_pipeline_is_not_rerun_by_the_old_event():
    from jobs import bind_job_attempt
    from transactional_outbox import create_pipeline_outbox_event

    job_id, first_id, first_key = _seed_edit_event(job_status="queued")
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.job_id == job_id).one()
        # The seed row is an edit. Replace the publication under test with
        # two pipeline attempts; the second is the one /retry committed.
        db.query(JobOutboxEvent).filter(JobOutboxEvent.id == first_id).delete()
        first = create_pipeline_outbox_event(
            db, job=job, purpose="generate", mp3_path=None, artist="Test",
            style="oscuro", plan="100", tenant_id="outbox-tests",
            pipeline_kwargs={},
        )
        second = create_pipeline_outbox_event(
            db, job=job, purpose="retry", mp3_path=None, artist="Test",
            style="oscuro", plan="100", tenant_id="outbox-tests",
            pipeline_kwargs={"from_retry": True},
        )
        first_id, first_key = first.id, first.dedupe_key
        second_id = second.id
        job.status = "processing"
        db.commit()
    finally:
        db.close()

    calls = {"n": 0}

    def _run():
        calls["n"] += 1
        return {"status": "ok"}

    result = transactional_outbox._run_outbox_job(
        kind="pipeline", job_id=job_id, event_id=first_id,
        dedupe_key=first_key, callback=_run,
    )
    assert result["status"] == "superseded"
    assert calls["n"] == 0
    db = SessionLocal()
    try:
        event = db.query(JobOutboxEvent).filter(JobOutboxEvent.id == first_id).one()
        job = db.query(Job).filter(Job.job_id == job_id).one()
        assert event.status == "skipped"
        assert event.last_error == "superseded_by_newer_attempt"
        assert job.status == "processing"
        assert job.active_pipeline_attempt_id == second_id
        with bind_job_attempt("pipeline", first_id):
            with pytest.raises(p.AttemptSuperseded):
                p._abandon_if_pipeline_superseded(job_id)
    finally:
        db.close()


def test_in_flight_superseded_worker_does_not_fail_the_replacement(monkeypatch):
    from transactional_outbox import create_pipeline_outbox_event

    job_id, _edit_id, _edit_key = _seed_edit_event(job_status="processing")
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.job_id == job_id).one()
        db.query(JobOutboxEvent).filter(JobOutboxEvent.job_id == job_id).delete()
        event = create_pipeline_outbox_event(
            db, job=job, purpose="generate", mp3_path=None, artist="Test",
            style="oscuro", plan="100", tenant_id="outbox-tests",
            pipeline_kwargs={},
        )
        event_id, dedupe = event.id, event.dedupe_key
        job.status = "processing"
        job.error = None
        db.commit()
    finally:
        db.close()

    def _lose():
        raise p.AttemptSuperseded("replaced")

    result = transactional_outbox._run_outbox_job(
        kind="pipeline", job_id=job_id, event_id=event_id,
        dedupe_key=dedupe, callback=_lose,
    )
    assert result["status"] == "superseded"
    db = SessionLocal()
    try:
        event = db.query(JobOutboxEvent).filter(JobOutboxEvent.id == event_id).one()
        job = db.query(Job).filter(Job.job_id == job_id).one()
        assert event.status == "skipped"
        assert job.status == "processing"
        assert job.error is None
    finally:
        db.close()


def test_failed_edit_does_not_clobber_a_newer_pipeline():
    from transactional_outbox import create_pipeline_outbox_event

    job_id, event_id, dedupe = _seed_edit_event(
        status="failed", job_status="processing",
    )
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.job_id == job_id).one()
        edit = db.query(JobOutboxEvent).filter(JobOutboxEvent.id == event_id).one()
        edit.created_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        edit.last_error = "consumer_failed:BackgroundDegraded:content"
        job.status = "processing"
        job.error = None
        job.error_category = None
        create_pipeline_outbox_event(
            db, job=job, purpose="retry", mp3_path=None, artist="Test",
            style="oscuro", plan="100", tenant_id="outbox-tests",
            pipeline_kwargs={"from_retry": True},
        )
        db.commit()
    finally:
        db.close()

    result = transactional_outbox.run_outbox_edit_pipeline(
        job_id, event_id, dedupe, "lyrics", {}, "policy",
    )
    assert result["status"] == "failed"
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.job_id == job_id).one()
        assert job.status == "processing"
        assert job.error is None
        assert job.error_category is None
    finally:
        db.close()


def test_quality_exhaustion_does_not_fail_the_render(monkeypatch):
    from auth import create_user
    from database import User

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == "admin").first()
        if user is None:
            user = create_user(
                db, "admin", "testadmin123", None, role="admin",
                tenant_id="default", plan="unlimited", enforce_reserved=False,
            )
        job_id = uuid.uuid4().hex[:12]
        db.add(Job(
            job_id=job_id, user_id=user.id, tenant_id="outbox-tests",
            artist="Test", song_title="Lo Que Nos Mata", filename="song.wav",
            status="processing",
        ))
        db.flush()
        event = transactional_outbox.create_outbox_event(
            db, job_id=job_id, event_type="quality.enqueue",
            dedupe_key=f"quality-cap:{job_id}",
            payload={"expected_revision": 1},
        )
        event_id = event.id
        db.commit()
    finally:
        db.close()
    monkeypatch.setenv("JOB_OUTBOX_MAX_ATTEMPTS", "1")

    def _boom(*_a, **_k):
        raise RuntimeError("redis down")

    monkeypatch.setattr(transactional_outbox, "_publish", _boom)
    result = transactional_outbox.dispatch_outbox_event(event_id)
    assert result["status"] == "failed"
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.job_id == job_id).one()
        event = db.query(JobOutboxEvent).filter(JobOutboxEvent.id == event_id).one()
        assert event.status == "failed"
        assert job.status == "processing"
        assert job.error is None
    finally:
        db.close()


def test_superseded_worker_does_not_hide_the_previous_cut(monkeypatch):
    from jobs import bind_job_attempt
    from transactional_outbox import create_pipeline_outbox_event

    job_id, _edit_id, _edit_key = _seed_edit_event(job_status="processing")
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.job_id == job_id).one()
        db.query(JobOutboxEvent).filter(JobOutboxEvent.job_id == job_id).delete()
        first = create_pipeline_outbox_event(
            db, job=job, purpose="generate", mp3_path=None, artist="Test",
            style="oscuro", plan="100", tenant_id="outbox-tests",
            pipeline_kwargs={},
        )
        second = create_pipeline_outbox_event(
            db, job=job, purpose="retry", mp3_path=None, artist="Test",
            style="oscuro", plan="100", tenant_id="outbox-tests",
            pipeline_kwargs={},
        )
        first_id, second_id = first.id, second.id
        db.commit()
    finally:
        db.close()
    marked = []
    monkeypatch.setattr(
        "delivery_freshness.mark_deliveries_stale",
        lambda job_id, reason: marked.append((job_id, reason)) or 1,
    )
    with bind_job_attempt("pipeline", first_id):
        p._release_preserved_delivery(job_id)
    assert marked == []
    with bind_job_attempt("pipeline", second_id):
        p._release_preserved_delivery(job_id)
    assert marked == [(job_id, "edit_failed")]
