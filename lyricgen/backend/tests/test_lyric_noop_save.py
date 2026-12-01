"""A lyric save that only clears 'revisar' or rewrites line ids is not a new cut."""
import uuid

from database import EditorDocument, EditorVersion, Job, JobOutboxEvent, SessionLocal
from editor import lyric_rerender_needed, render_relevant_lyric_changed
from tests.conftest import auth
from tests.test_editor_documents import _token_for, _users_and_job


def _silence_quality_dispatch(monkeypatch):
    import main
    monkeypatch.setattr(main, "_dispatch_editor_quality_outbox", lambda _event_id: None)
    monkeypatch.setattr(main, "_dispatch_editor_quality_outbox_async", _async_noop)


async def _async_noop(_event_id):
    return None


def _load(job_id):
    db = SessionLocal()
    try:
        job = db.query(Job).filter_by(job_id=job_id).one()
        document = db.query(EditorDocument).filter_by(job_id=job_id).one()
        db.expunge(job)
        db.expunge(document)
        return job, document
    finally:
        db.close()


def _mark_approved(job_id, *, status="done", segments=None):
    db = SessionLocal()
    try:
        job = db.query(Job).filter_by(job_id=job_id).one()
        document = db.query(EditorDocument).filter_by(job_id=job_id).one()
        if segments is not None:
            document.current_segments = segments
            job.segments_json = segments
        job.status = status
        job.delivery_qc = {"status": "COMPLETE", "schema_version": 1}
        job.approved_by = job.user_id
        db.commit()
        revision = document.revision
    finally:
        db.close()
    return revision


def test_render_relevant_comparison_ignores_ids_and_review_only():
    base = [{"_id": "a", "segment_id": "a", "start": 0, "end": 1.0, "text": "hola", "review": True}]
    flags = [{"_id": "b", "segment_id": "other", "start": 0, "end": 1.00004, "text": "hola", "review": False}]
    assert render_relevant_lyric_changed(base, flags) is False
    nudged = [{"_id": "a", "start": 0, "end": 1.0001, "text": "hola", "review": True}]
    moved = [{"_id": "a", "start": 0, "end": 1.2, "text": "hola", "review": True}]
    rewritten = [{"_id": "a", "start": 0, "end": 1.0, "text": "hola!", "review": True}]
    shifted = [{"_id": "a", "start": 0, "end": 1.0, "text": "hola", "pos": {"x": 1, "y": 2}}]
    assert render_relevant_lyric_changed(base, nudged) is True
    assert render_relevant_lyric_changed(base, moved) is True
    assert render_relevant_lyric_changed(base, rewritten) is True
    assert render_relevant_lyric_changed(base, shifted) is True


def test_autosaved_text_still_needs_a_render_against_the_cut_on_screen():
    rendered = [{"start": 0, "end": 1, "text": "viejo"}]
    current = [{"start": 0, "end": 1, "text": "nuevo", "_id": "1"}]
    assert lyric_rerender_needed(current, current, rendered_segments=rendered) is True
    assert lyric_rerender_needed(current, current, rendered_segments=None) is True
    on_screen = [{"start": 0, "end": 1, "text": "viejo", "_id": "1", "review": True}]
    flagged = [{**on_screen[0], "review": False, "_id": "2"}]
    assert lyric_rerender_needed(on_screen, flagged, rendered_segments=rendered) is False
    # No recorded cut: a flag delta does not prove the video already shows
    # this text. The first render never stores that revision.
    assert lyric_rerender_needed(on_screen, flagged, rendered_segments=None) is True


def test_editor_save_persists_review_flags_without_qc_or_status_change(client, monkeypatch):
    _silence_quality_dispatch(monkeypatch)
    first, _, job_id = _users_and_job("lyric_noop")
    token = _token_for(first)
    original = [
        {"_id": "line-1", "segment_id": "line-1", "start": 0, "end": 1.5, "text": "una linea", "review": True},
        {"_id": "line-2", "start": 1.5, "end": 3, "text": "otra", "review": True},
    ]
    revision = _mark_approved(job_id, segments=original)
    cleared = [
        {"_id": "regen-1", "segment_id": "regen-1", "start": 0, "end": 1.5, "text": "una linea", "review": False},
        {"_id": "regen-2", "segment_id": "regen-2", "start": 1.5, "end": 3, "text": "otra"},
    ]
    saved = client.patch(
        f"/editor/{job_id}", headers=auth(token),
        json={"base_revision": revision, "segments": cleared, "checkpoint": "manual"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["applied"] is False
    assert saved.json()["revision"] == revision
    job, document = _load(job_id)
    assert job.status == "done"
    assert job.segments_revision == revision
    assert job.delivery_qc["status"] == "COMPLETE"
    assert document.current_segments[0]["review"] is False
    assert document.current_segments[0]["_id"] == "regen-1"
    assert job.segments_json[1]["segment_id"] == "regen-2"
    db = SessionLocal()
    try:
        assert db.query(JobOutboxEvent).filter_by(job_id=job_id).count() == 0
    finally:
        db.close()


def test_editor_save_still_reopens_qc_when_text_or_timing_changes(client, monkeypatch):
    _silence_quality_dispatch(monkeypatch)
    first, _, job_id = _users_and_job("lyric_real_edit")
    token = _token_for(first)
    original = [{"_id": "line-1", "start": 0, "end": 1.5, "text": "una linea", "review": True}]
    revision = _mark_approved(job_id, segments=original)
    timed = [{"_id": "line-1", "start": 0.4, "end": 1.5, "text": "una linea", "review": False}]
    saved = client.patch(
        f"/editor/{job_id}", headers=auth(token),
        json={"base_revision": revision, "segments": timed, "checkpoint": "manual"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["applied"] is True
    assert saved.json()["revision"] == revision + 1
    job, document = _load(job_id)
    assert job.status == "done"
    assert job.delivery_qc["status"] == "STALE"
    assert job.delivery_qc["stale_reason"] == "editor_segments_changed"
    assert document.current_segments[0]["start"] == 0.4
    assert document.current_segments[0]["review"] is False


def test_campaign_approval_stays_when_only_the_review_mark_changes(client, monkeypatch):
    _silence_quality_dispatch(monkeypatch)
    from database import BatchCampaign
    first, _, job_id = _users_and_job("lyric_campaign_noop")
    token = _token_for(first)
    original = [{"start": 0, "end": 1, "text": "verso", "review": True}]
    db = SessionLocal()
    try:
        job = db.query(Job).filter_by(job_id=job_id).one()
        campaign = BatchCampaign(
            id=uuid.uuid4().hex[:12], name="noop", tenant_id=job.tenant_id,
            created_by=first.id, status="active",
        )
        db.add(campaign)
        db.flush()
        job.campaign_id = campaign.id
        job.status = "lyrics_approved"
        job.approved_by = first.id
        document = db.query(EditorDocument).filter_by(job_id=job_id).one()
        document.current_segments = original
        job.segments_json = original
        revision = document.revision
        db.commit()
    finally:
        db.close()
    saved = client.patch(
        f"/editor/{job_id}", headers=auth(token),
        json={
            "base_revision": revision,
            "segments": [{"start": 0, "end": 1, "text": "verso", "review": False, "_id": "new"}],
            "checkpoint": "draft",
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["applied"] is False
    job, document = _load(job_id)
    assert job.status == "lyrics_approved"
    assert job.approved_by == first.id
    assert document.current_segments[0]["review"] is False


def test_legacy_save_persists_flags_without_bumping_revision(client, monkeypatch):
    _silence_quality_dispatch(monkeypatch)
    first, _, job_id = _users_and_job("lyric_legacy_noop")
    token = _token_for(first)
    original = [{"start": 0, "end": 1, "text": "hola", "review": True, "_id": "old"}]
    revision = _mark_approved(job_id, status="pending_review", segments=original)
    saved = client.post(
        f"/jobs/{job_id}/save-segments", headers=auth(token),
        json={
            "base_revision": revision,
            "segments": [{"start": 0, "end": 1, "text": "hola", "review": False, "_id": "new"}],
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["applied"] is False
    assert saved.json()["revision"] == revision
    job, _document = _load(job_id)
    assert job.status == "pending_review"
    assert job.delivery_qc["status"] == "COMPLETE"
    assert job.segments_json[0]["review"] is False
    assert job.segments_json[0]["_id"] == "new"


def _done_job_with_render(db, user, segments, *, rendered=None, revision=0, record_render=True):
    job_id = f"ed_{uuid.uuid4().hex[:9]}"
    render_params = (
        {"_rendered_segments_revision": revision, "_rendered_at": "2026-01-01T00:00:00+00:00"}
        if record_render else {}
    )
    db.add(Job(
        job_id=job_id, user_id=user.id, tenant_id=user.tenant_id,
        artist="Test", song_title="Cut", filename="test.mp3",
        status="done", delivery_profile="youtube", progress=100,
        bg_r2_key_cached="fake/bg.mp4",
        segments_json=segments, segments_revision=revision, edit_count=0,
        delivery_qc={"status": "COMPLETE", "schema_version": 1},
        render_params=render_params,
    ))
    db.flush()
    db.add(EditorDocument(
        job_id=job_id, tenant_id=user.tenant_id,
        current_segments=segments, original_segments=rendered or segments, revision=revision,
    ))
    db.add(EditorVersion(
        id=str(uuid.uuid4()), job_id=job_id, tenant_id=user.tenant_id,
        revision=revision, segments=rendered or segments, reason="manual",
    ))
    db.commit()
    return job_id


def test_lyrics_edit_skips_rerender_when_only_flags_differ_from_the_cut(client, monkeypatch, db):
    import main
    enqueued = []
    monkeypatch.setattr(main, "enqueue_edit", lambda **kwargs: enqueued.append(kwargs) or "noop")
    first, _, _job = _users_and_job("lyric_edit_noop")
    current = [{"_id": "now", "start": 0, "end": 2, "text": "igual", "review": True}]
    job_id = _done_job_with_render(db, first, current)
    token = _token_for(first)
    response = client.post(
        f"/edit/{job_id}",
        headers=auth(token),
        json={
            "edit_type": "lyrics",
            "base_revision": 0,
            "segments": [{"_id": "fresh", "segment_id": "fresh", "start": 0, "end": 2, "text": "igual", "review": False}],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rerender_skipped"] is True
    assert body["status"] == "done"
    assert enqueued == []
    job, document = _load(job_id)
    assert job.status == "done"
    assert job.edit_count == 0
    assert job.delivery_qc["status"] == "COMPLETE"
    assert document.current_segments[0]["review"] is False
    assert document.revision == 0
    assert db.query(JobOutboxEvent).filter_by(job_id=job_id, event_type="edit.enqueue").count() == 0


def test_lyrics_edit_renders_a_flag_clear_when_no_cut_was_recorded(client, monkeypatch, db):
    import main
    monkeypatch.setattr(main, "enqueue_edit", lambda **kwargs: "noop")
    first, _, _job = _users_and_job("lyric_edit_unrecorded")
    # The correction was autosaved. The first render never recorded which
    # revision is on screen, so clearing 'revisar' must not skip the render.
    current = [{"start": 0, "end": 2, "text": "nuevo", "_id": "saved", "review": True}]
    job_id = _done_job_with_render(db, first, current, record_render=False, revision=1)
    token = _token_for(first)
    response = client.post(
        f"/edit/{job_id}",
        headers=auth(token),
        json={
            "edit_type": "lyrics",
            "base_revision": 1,
            "segments": [{"start": 0, "end": 2, "text": "nuevo", "_id": "fresh", "review": False}],
        },
    )
    assert response.status_code == 202, response.text
    assert response.json().get("rerender_skipped") is not True
    job, _document = _load(job_id)
    assert job.status == "editing"


def test_metadata_draft_then_autosave_updates_the_checkpoint(client, monkeypatch):
    from editor import approve_document
    _silence_quality_dispatch(monkeypatch)
    first, _, job_id = _users_and_job("lyric_checkpoint_align")
    token = _token_for(first)
    flagged = [
        {"start": 0, "end": 1, "text": "one", "review": False, "_id": "fresh-1"},
        {"start": 1, "end": 2, "text": "two", "review": False, "_id": "fresh-2"},
    ]
    draft = client.patch(
        f"/editor/{job_id}", headers=auth(token),
        json={"base_revision": 0, "segments": flagged, "checkpoint": "draft"},
    )
    assert draft.status_code == 200, draft.text
    assert draft.json()["applied"] is False
    assert draft.json()["revision"] == 0
    db = SessionLocal()
    try:
        version = db.query(EditorVersion).filter_by(job_id=job_id, revision=0).one()
        assert version.segments[0]["review"] is False
        assert version.segments[0]["_id"] == "fresh-1"
    finally:
        db.close()
    again = client.patch(
        f"/editor/{job_id}", headers=auth(token),
        json={"base_revision": 0, "segments": flagged, "checkpoint": "autosave"},
    )
    assert again.status_code == 200, again.text
    assert again.json()["applied"] is False
    assert again.json()["revision"] == 0
    db = SessionLocal()
    try:
        job = db.query(Job).filter_by(job_id=job_id).one()
        _document, approved = approve_document(db, job, first.id, editor_revision=0)
        db.commit()
        assert approved.revision == 0
        assert approved.is_approved is True
        assert approved.segments[0]["review"] is False
        assert approved.segments[0]["_id"] == "fresh-1"
    finally:
        db.close()


def test_lyrics_edit_still_renders_when_text_changed_before_the_request(client, monkeypatch, db):
    import main
    monkeypatch.setattr(main, "enqueue_edit", lambda **kwargs: "noop")
    first, _, _job = _users_and_job("lyric_edit_real")
    rendered = [{"start": 0, "end": 2, "text": "viejo"}]
    current = [{"start": 0, "end": 2, "text": "nuevo", "_id": "saved"}]
    # The editor already autosaved the correction. The video is still the old cut.
    job_id = _done_job_with_render(db, first, rendered, rendered=rendered, revision=0)
    with SessionLocal() as write:
        job = write.query(Job).filter_by(job_id=job_id).one()
        document = write.query(EditorDocument).filter_by(job_id=job_id).one()
        job.segments_json = current
        job.segments_revision = 1
        document.current_segments = current
        document.revision = 1
        write.commit()
    token = _token_for(first)
    response = client.post(
        f"/edit/{job_id}",
        headers=auth(token),
        json={"edit_type": "lyrics", "base_revision": 1, "segments": current},
    )
    assert response.status_code == 202, response.text
    job, _document = _load(job_id)
    assert job.status == "editing"
    assert job.segments_json[0]["text"] == "nuevo"


def test_lyrics_edit_with_a_font_still_renders_when_the_lines_match(client, monkeypatch, db):
    import main
    monkeypatch.setattr(main, "enqueue_edit", lambda **kwargs: "noop")
    first, _, _job = _users_and_job("lyric_edit_font")
    lines = [{"start": 0, "end": 1, "text": "igual"}]
    job_id = _done_job_with_render(db, first, lines)
    token = _token_for(first)
    response = client.post(
        f"/edit/{job_id}",
        headers=auth(token),
        json={"edit_type": "lyrics", "base_revision": 0, "segments": lines, "font": "bebas"},
    )
    assert response.status_code == 202, response.text
    job, _document = _load(job_id)
    assert job.status == "editing"
