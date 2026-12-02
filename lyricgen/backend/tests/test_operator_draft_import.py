"""Operator-draft import must bind a reference to the audio it actually stored."""

import uuid

import pytest

from database import AuditLog, EditorDocument, Job, User
from operator_draft_import import import_operator_draft
from reference_hypothesis import (
    OUTCOME_ALREADY_BOUND,
    build,
    ensure_job_reference,
    validate_binding,
)


def _user(db):
    return db.query(User).first()


def _parent(db, user, *, audio_sha, text="Letra del padre"):
    parent = Job(
        job_id=uuid.uuid4().hex[:12],
        user_id=user.id,
        tenant_id=user.tenant_id,
        artist="Babasónicos",
        song_title="Escamas",
        filename="escamas-padre.wav",
        status="done",
        workload_class="batch",
        input_audio_sha256=audio_sha,
        audio_revision=1,
        transcription_quality={
            "reference_hypothesis": build(
                text=text,
                provider="gemini-2.5-flash-audio",
                audio_sha256=audio_sha,
                audio_revision=1,
                source_kind="gemini_complete_audio_derived",
                complete_audio_verified=True,
            ),
        },
    )
    db.add(parent)
    db.flush()
    return parent


def _segments():
    return [
        {"segment_id": "line-1", "start": 0, "end": 1, "text": "Escamas"},
        {"segment_id": "line-2", "start": 1, "end": 2, "text": "en el agua"},
    ]


@pytest.fixture
def queued(monkeypatch):
    calls = []

    def enqueue(*args, **kwargs):
        calls.append((args, kwargs))
        return "queued"

    monkeypatch.setattr(
        "reference_generation.enqueue_reference_generation", enqueue,
    )
    return calls


def test_external_import_with_new_audio_marks_manual_review_and_enqueues(db, queued):
    user = _user(db)
    parent_sha = "a" * 64
    new_sha = "b" * 64
    parent = _parent(db, user, audio_sha=parent_sha)
    job = import_operator_draft(
        db,
        actor_user_id=user.id,
        user_id=user.id,
        tenant_id=user.tenant_id,
        artist="Babasónicos",
        song_title="Escamas",
        filename="escamas-v5.wav",
        segments=_segments(),
        audio_sha256=new_sha,
        audio_revision=1,
        parent_job=parent,
        copied_quality={"decision": "review_required"},
        source="external_import",
        enqueue=True,
        commit=False,
    )
    hypothesis = job.transcription_quality["reference_hypothesis"]
    assert hypothesis["availability"] == "unavailable"
    assert hypothesis["reference_text"] == ""
    assert hypothesis["audio_sha256"] == new_sha
    assert hypothesis["audio_revision"] == 1
    assert job.transcription_quality["manual_full_review_required"] is True
    assert "Letra del padre" not in hypothesis["reference_text"]
    assert validate_binding(
        hypothesis, audio_sha256=new_sha, audio_revision=1,
    ) == (True, "ok")
    assert validate_binding(
        parent.transcription_quality["reference_hypothesis"],
        audio_sha256=new_sha, audio_revision=1,
    )[0] is False
    document = db.query(EditorDocument).filter_by(job_id=job.job_id).one()
    assert document.machine_evidence is None
    audit = db.query(AuditLog).filter_by(action="job.operator_draft_imported").one()
    assert audit.detail["source"] == "external_import"
    assert audit.detail["reference_outcome"] == "unavailable"
    assert audit.detail["audio_sha256"] == new_sha
    # The caller still owns the transaction. Publishing now would let a
    # worker miss the uncommitted row and never retry.
    assert queued == []
    assert ensure_job_reference(job, enqueue=True) == OUTCOME_ALREADY_BOUND
    assert queued == []


def test_external_import_with_identical_audio_copies_the_reference(db, queued):
    user = _user(db)
    audio_sha = "c" * 64
    parent = _parent(db, user, audio_sha=audio_sha, text="Misma toma")
    job = import_operator_draft(
        db,
        actor_user_id=user.id,
        user_id=user.id,
        tenant_id=user.tenant_id,
        artist="Babasónicos",
        filename="escamas-copia.wav",
        segments=_segments(),
        audio_sha256=audio_sha,
        audio_revision=1,
        parent_job=parent,
        copied_quality={"decision": "review_required"},
        source="external_import",
        enqueue=True,
        commit=False,
    )
    hypothesis = job.transcription_quality["reference_hypothesis"]
    assert hypothesis["reference_text"] == "Misma toma"
    assert hypothesis["audio_sha256"] == audio_sha
    assert "manual_full_review_required" not in (job.transcription_quality or {})
    audit = db.query(AuditLog).filter_by(action="job.operator_draft_imported").one()
    assert audit.detail["reference_outcome"] == "copied"
    assert queued == []
    assert ensure_job_reference(job, donor=parent.transcription_quality["reference_hypothesis"], enqueue=True) == OUTCOME_ALREADY_BOUND
    assert queued == []


def test_external_import_publishes_reference_only_after_commit(db, monkeypatch):
    from database import EditorVersion, SessionLocal

    seen = []

    def enqueue(job_id, **kwargs):
        probe = SessionLocal()
        try:
            row = probe.query(Job).filter_by(job_id=job_id).one_or_none()
            seen.append(row is not None and row.input_audio_sha256 == kwargs["audio_sha256"])
        finally:
            probe.close()
        return "queued"

    monkeypatch.setattr("reference_generation.enqueue_reference_generation", enqueue)
    user = _user(db)
    parent = _parent(db, user, audio_sha="a" * 64)
    new_sha = "d" * 64
    job = None
    try:
        job = import_operator_draft(
            db,
            actor_user_id=user.id,
            user_id=user.id,
            tenant_id=user.tenant_id,
            artist="Babasónicos",
            song_title="Escamas",
            filename="escamas-v5.wav",
            segments=_segments(),
            audio_sha256=new_sha,
            audio_revision=1,
            parent_job=parent,
            copied_quality={"decision": "review_required"},
            source="external_import",
            enqueue=True,
            commit=True,
        )
        assert seen == [True]
        assert ensure_job_reference(job, enqueue=True) == OUTCOME_ALREADY_BOUND
        assert seen == [True]
    finally:
        ids = [parent.job_id]
        if job is not None:
            ids.append(job.job_id)
        db.query(EditorVersion).filter(EditorVersion.job_id.in_(ids)).delete(
            synchronize_session=False,
        )
        db.query(EditorDocument).filter(EditorDocument.job_id.in_(ids)).delete(
            synchronize_session=False,
        )
        db.query(AuditLog).filter(
            AuditLog.action == "job.operator_draft_imported",
        ).delete(synchronize_session=False)
        db.query(Job).filter(Job.job_id.in_(ids)).delete(synchronize_session=False)
        db.commit()


def test_rolled_back_import_does_not_publish_reference(db, queued):
    user = _user(db)
    _parent(db, user, audio_sha="e" * 64)
    import_operator_draft(
        db,
        actor_user_id=user.id,
        user_id=user.id,
        tenant_id=user.tenant_id,
        artist="Babasónicos",
        filename="escamas-rollback.wav",
        segments=_segments(),
        audio_sha256="f" * 64,
        audio_revision=1,
        source="external_import",
        enqueue=True,
        commit=False,
    )
    db.rollback()
    db.commit()
    assert queued == []
