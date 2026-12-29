"""One explicit campaign grant opens its review, never the owner's workspace."""

import hashlib
import uuid
from datetime import datetime, timezone

from auth import create_user, start_login_session
from database import (
    AssetUsage, BackgroundAsset, BatchCampaign, BatchCampaignItem, BatchCampaignReviewer,
    EditorDocument, EditorVersion, Job, JobOutboxEvent, ProductEvent, SessionLocal, User,
)
from tests.conftest import auth


def test_cross_tenant_reviewer_can_correct_only_the_granted_campaign(client, monkeypatch):
    import main
    import storage
    import waveform_compute

    suffix = uuid.uuid4().hex[:8]
    owner_tenant = f"review-owner-{suffix}"
    reviewer_tenant = f"reviewer-{suffix}"
    monkeypatch.setenv("BATCH_CAMPAIGN_ENABLED", "1")
    monkeypatch.setenv("BATCH_CAMPAIGN_SCOPES", f"{owner_tenant},{reviewer_tenant}")
    monkeypatch.setattr(main, "_dispatch_editor_quality_outbox", lambda _id: None)
    monkeypatch.setattr(storage, "is_enabled", lambda: True)
    monkeypatch.setattr(storage, "object_exists", lambda _key: True)
    monkeypatch.setattr(storage, "generate_signed_url", lambda *_a, **_kw: "https://example.test/audio")
    monkeypatch.setattr(waveform_compute, "compute_and_cache_waveform", lambda *_a: {
        "peaks": [0.2, 0.5], "duration": 2,
    })

    campaign_id = uuid.uuid4().hex[:12]
    item_id = str(uuid.uuid4())
    job_id = uuid.uuid4().hex[:12]
    other_job_id = uuid.uuid4().hex[:12]
    segments = [{"start": 0, "end": 1, "text": "verso inicial"}]
    with SessionLocal() as db:
        owner = create_user(db, f"review_owner_{suffix}", "testpass12345", tenant_id=owner_tenant)
        reviewer = create_user(db, f"review_user_{suffix}", "testpass12345", tenant_id=reviewer_tenant)
        outsider = create_user(db, f"review_other_{suffix}", "testpass12345", tenant_id=f"outside-{suffix}")
        reviewer_token = start_login_session(db, reviewer)
        outsider_token = start_login_session(db, outsider)
        db.add(BatchCampaign(
            id=campaign_id, tenant_id=owner_tenant, created_by=owner.id,
            name="Review only", kind="lyric_video", status="active", expected_count=1,
        ))
        db.add(BatchCampaignItem(
            id=item_id, campaign_id=campaign_id, tenant_id=owner_tenant,
            ordinal=1, filename="song.wav", title="Song", artist="Artist",
            technical_code=f"T{suffix}", size_bytes=100, duration_seconds=2,
            sha256=hashlib.sha256(b"song").hexdigest(), upload_state="uploaded",
        ))
        db.add(Job(
            job_id=job_id, user_id=owner.id, tenant_id=owner_tenant,
            campaign_id=campaign_id, campaign_item_id=item_id, workload_class="batch",
            filename="song.wav", artist="Artist", song_title="Song",
            status="transcribed_pending", segments_json=segments,
            input_r2_key=f"inputs/{owner_tenant}/{job_id}/song.wav",
        ))
        db.add(Job(
            job_id=other_job_id, user_id=owner.id, tenant_id=owner_tenant,
            filename="private.wav", artist="Other", song_title="Private",
            status="transcribed_pending", segments_json=segments,
        ))
        db.add(BatchCampaignReviewer(campaign_id=campaign_id, user_id=reviewer.id))
        db.commit()
        reviewer_id = reviewer.id

    try:
        headers = auth(reviewer_token)
        outsider_headers = auth(outsider_token)
        listed = client.get("/batch/campaigns", headers=headers)
        assert listed.status_code == 200
        assert campaign_id in {row["id"] for row in listed.json()["items"]}
        pipeline = client.get(f"/batch/campaigns/{campaign_id}/pipeline", headers=headers)
        assert pipeline.status_code == 200
        assert pipeline.json()["can_manage"] is False
        assert job_id in {row["job_id"] for row in pipeline.json()["items"]}
        queue = client.get(f"/batch/campaigns/{campaign_id}/review-queue", headers=headers)
        assert queue.status_code == 200
        assert job_id in {row["job_id"] for row in queue.json()["items"]}
        assert client.get(f"/status/{job_id}", headers=headers).status_code == 200
        loaded = client.get(f"/editor/{job_id}", headers=headers)
        assert loaded.status_code == 200
        updated = [dict(segments[0], text="verso corregido")]
        saved = client.patch(f"/editor/{job_id}", headers=headers, json={
            "base_revision": loaded.json()["revision"],
            "segments": updated, "checkpoint": "draft",
        })
        assert saved.status_code == 200
        assert client.get(f"/jobs/{job_id}/source-audio-url", headers=headers).status_code == 200
        assert client.get(f"/jobs/{job_id}/waveform", headers=headers).status_code == 200
        claimed = client.post(f"/batch/campaigns/{campaign_id}/next", headers={
            **headers, "x-editor-session": "review-session-1234",
        })
        assert claimed.status_code == 200
        assert claimed.json()["job_id"] == job_id

        assert client.get(f"/status/{other_job_id}", headers=headers).status_code == 404
        assert client.get(f"/editor/{other_job_id}", headers=headers).status_code == 404
        assert other_job_id not in {row["job_id"] for row in client.get("/jobs", headers=headers).json()}
        assert client.get(f"/batch/campaigns/{campaign_id}", headers=outsider_headers).status_code == 404
        assert client.get(f"/status/{job_id}", headers=outsider_headers).status_code == 404
        assert client.patch(f"/batch/campaigns/{campaign_id}", headers=headers, json={
            "name": "not owner",
        }).status_code == 403
        assert client.post(f"/batch/campaigns/{campaign_id}/items/{item_id}/discard",
                           headers=headers, json={"reason": "not owner"}).status_code == 403

        with SessionLocal() as db:
            grant = db.query(BatchCampaignReviewer).filter_by(
                campaign_id=campaign_id, user_id=reviewer_id,
            ).one()
            grant.revoked_at = datetime.now(timezone.utc)
            db.commit()
        assert client.get(f"/batch/campaigns/{campaign_id}", headers=headers).status_code == 404
        assert client.get(f"/editor/{job_id}", headers=headers).status_code == 404
        assert client.get(f"/status/{job_id}", headers=headers).status_code == 404
        assert campaign_id not in {
            row["id"] for row in client.get("/batch/campaigns", headers=headers).json()["items"]
        }
    finally:
        with SessionLocal() as db:
            db.query(EditorVersion).filter(EditorVersion.job_id == job_id).delete()
            db.query(EditorDocument).filter(EditorDocument.job_id == job_id).delete()
            db.query(JobOutboxEvent).filter(JobOutboxEvent.job_id == job_id).delete()
            db.query(ProductEvent).filter(ProductEvent.job_id == job_id).delete()
            db.query(Job).filter(Job.job_id.in_([job_id, other_job_id])).delete(synchronize_session=False)
            db.query(BatchCampaignReviewer).filter_by(campaign_id=campaign_id).delete()
            db.query(BatchCampaignItem).filter_by(campaign_id=campaign_id).delete()
            db.query(BatchCampaign).filter_by(id=campaign_id).delete()
            db.commit()


def test_cross_tenant_reviewer_can_assign_generate_and_approve_granted_campaign(client, monkeypatch):
    import os
    from database import User
    from pipeline import OUTPUTS_DIR

    suffix = uuid.uuid4().hex[:8]
    owner_tenant = f"review-owner-{suffix}"
    reviewer_tenant = f"reviewer-{suffix}"
    monkeypatch.setenv("BATCH_CAMPAIGN_ENABLED", "1")
    monkeypatch.setenv("BATCH_CAMPAIGN_SCOPES", owner_tenant)
    monkeypatch.setattr("main.enqueue_pipeline", lambda **kw: "thread:fake")

    campaign_id = uuid.uuid4().hex[:12]
    item_id = str(uuid.uuid4())
    job_id = uuid.uuid4().hex[:12]
    other_job_id = uuid.uuid4().hex[:12]
    with SessionLocal() as db:
        owner = create_user(db, f"plan_owner_{suffix}", "testpass12345", tenant_id=owner_tenant)
        reviewer = create_user(db, f"plan_user_{suffix}", "testpass12345", tenant_id=reviewer_tenant)
        outsider = create_user(db, f"plan_other_{suffix}", "testpass12345", tenant_id=f"outside-{suffix}")
        reviewer.ai_authorized = False
        owner_token = start_login_session(db, owner)
        reviewer_token = start_login_session(db, reviewer)
        outsider_token = start_login_session(db, outsider)
        db.add(BatchCampaign(
            id=campaign_id, tenant_id=owner_tenant, created_by=owner.id,
            name="Review generate", kind="lyric_video", status="active", expected_count=1,
            destination_portal="argentina",
        ))
        db.add(BatchCampaignItem(
            id=item_id, campaign_id=campaign_id, tenant_id=owner_tenant,
            ordinal=1, filename="song.wav", title="Song", artist="Artist",
            technical_code=f"T{suffix}", size_bytes=100, duration_seconds=2,
            sha256=hashlib.sha256(b"song").hexdigest(), upload_state="uploaded",
        ))
        db.add(Job(
            job_id=job_id, user_id=owner.id, tenant_id=owner_tenant,
            campaign_id=campaign_id, campaign_item_id=item_id, workload_class="batch",
            filename="song.wav", artist="Artist", song_title="Song",
            status="lyrics_approved", segments_json=[{"start": 0, "end": 1, "text": "verso"}],
            input_r2_key=f"inputs/{owner_tenant}/{job_id}/song.wav",
        ))
        db.add(Job(
            job_id=other_job_id, user_id=owner.id, tenant_id=owner_tenant,
            filename="private.wav", artist="Other", song_title="Private",
            status="pending_review", segments_json=[{"start": 0, "end": 1, "text": "privado"}],
        ))
        db.add(BatchCampaignReviewer(campaign_id=campaign_id, user_id=reviewer.id))
        db.commit()
        reviewer_id = reviewer.id

    job_dir = os.path.join(OUTPUTS_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)
    with open(os.path.join(job_dir, "song.wav"), "wb") as handle:
        handle.write(b"\x00" * 512)

    try:
        headers = auth(reviewer_token)
        outsider_headers = auth(outsider_token)
        plan = client.get(f"/batch/delivery-plan?campaign_id={campaign_id}", headers=headers)
        assert plan.status_code == 200
        assert plan.json()["can_manage"] is True
        assigned = client.put(
            f"/batch/delivery-plan/campaigns/{campaign_id}/items/{item_id}",
            headers=headers, json={"revision": plan.json()["items"][0]["revision"], "type": "veo", "pinned": True},
        )
        assert assigned.status_code == 200, assigned.text
        generated = client.post("/generate", headers=headers, data={
            "job_id": job_id, "artist": "Artist", "song_title": "Song",
            "segments_json": '[{"start":0,"end":1,"text":"verso"}]',
            "base_revision": "0", "background_mode": "as_is",
        })
        assert generated.status_code != 404, generated.text
        assert generated.status_code != 403, generated.text
        assert "not authorized" not in generated.text.lower()
        assert generated.json().get("code") != "job_not_found"
        with SessionLocal() as db:
            job = db.query(Job).filter_by(job_id=job_id).one()
            job.status = "pending_review"
            db.commit()
        approved = client.post(f"/approve/{job_id}", headers=headers, json={})
        assert approved.status_code != 404, approved.text
        assert client.post(f"/approve/{other_job_id}", headers=headers, json={}).status_code == 404
        assert client.post("/generate", headers=outsider_headers, data={
            "job_id": job_id, "artist": "Artist", "song_title": "Song",
            "segments_json": "[]", "base_revision": "0",
        }).status_code == 404
        pipeline = client.get(f"/batch/campaigns/{campaign_id}/pipeline", headers=headers)
        assert pipeline.json()["can_manage"] is False
        assert pipeline.json()["can_review"] is True
        assert client.put(
            f"/batch/delivery-plan/campaigns/{campaign_id}/account",
            headers=headers, json={"portal_id": "argentina"},
        ).status_code == 403
    finally:
        with SessionLocal() as db:
            db.query(Job).filter(Job.job_id.in_([job_id, other_job_id])).delete(synchronize_session=False)
            db.query(BatchCampaignReviewer).filter_by(campaign_id=campaign_id).delete()
            db.query(BatchCampaignItem).filter_by(campaign_id=campaign_id).delete()
            db.query(BatchCampaign).filter_by(id=campaign_id).delete()
            db.query(User).filter(User.id == reviewer_id).first()
            db.commit()


def test_reviewer_grant_does_not_open_campaign_creation_outside_tenant_scope(client, monkeypatch):
    suffix = uuid.uuid4().hex[:8]
    owner_tenant = f"scope-owner-{suffix}"
    reviewer_tenant = f"scope-reviewer-{suffix}"
    monkeypatch.setenv("BATCH_CAMPAIGN_ENABLED", "1")
    monkeypatch.setenv("BATCH_CAMPAIGN_SCOPES", owner_tenant)

    campaign_id = uuid.uuid4().hex[:12]
    with SessionLocal() as db:
        owner = create_user(db, f"scope_owner_{suffix}", "testpass12345", tenant_id=owner_tenant)
        reviewer = create_user(db, f"scope_reviewer_{suffix}", "testpass12345", tenant_id=reviewer_tenant)
        reviewer_token = start_login_session(db, reviewer)
        db.add(BatchCampaign(
            id=campaign_id, tenant_id=owner_tenant, created_by=owner.id,
            name="Granted only", kind="lyric_video", status="active", expected_count=1,
        ))
        db.add(BatchCampaignReviewer(campaign_id=campaign_id, user_id=reviewer.id))
        db.commit()

    headers = auth(reviewer_token)
    try:
        opened = client.get(f"/batch/campaigns/{campaign_id}", headers=headers)
        assert opened.status_code == 200, opened.text
        created = client.post("/batch/campaigns", headers=headers, json={
            "name": "Should stay closed", "expected_count": 1, "kind": "lyric_video",
        })
        assert created.status_code == 404, created.text
        with SessionLocal() as db:
            assert db.query(BatchCampaign).filter_by(tenant_id=reviewer_tenant).count() == 0
    finally:
        with SessionLocal() as db:
            db.query(BatchCampaignReviewer).filter_by(campaign_id=campaign_id).delete()
            db.query(BatchCampaign).filter_by(id=campaign_id).delete()
            db.commit()


def test_granted_reviewer_can_generate_with_campaign_tenant_background(client, monkeypatch):
    import os
    from pipeline import OUTPUTS_DIR

    suffix = uuid.uuid4().hex[:8]
    owner_tenant = f"bg-owner-{suffix}"
    reviewer_tenant = f"bg-reviewer-{suffix}"
    other_tenant = f"bg-other-{suffix}"
    monkeypatch.setenv("BATCH_CAMPAIGN_ENABLED", "1")
    monkeypatch.setenv("BATCH_CAMPAIGN_SCOPES", owner_tenant)
    monkeypatch.setattr("main.enqueue_pipeline", lambda **kw: "thread:fake")
    monkeypatch.setattr("main._background_asset_is_available", lambda _asset: True)
    # The campaign approval gate runs before background resolution. This
    # case is about the asset tenant check, so let the request reach it.
    monkeypatch.setattr("batch_campaigns.require_prebackground_approval", lambda _job: {})

    campaign_id = uuid.uuid4().hex[:12]
    item_id = str(uuid.uuid4())
    job_id = uuid.uuid4().hex[:12]
    asset_ids = []
    with SessionLocal() as db:
        owner = create_user(db, f"bg_owner_{suffix}", "testpass12345", tenant_id=owner_tenant)
        reviewer = create_user(db, f"bg_reviewer_{suffix}", "testpass12345", tenant_id=reviewer_tenant)
        reviewer.ai_authorized = False
        reviewer_token = start_login_session(db, reviewer)
        campaign_asset = BackgroundAsset(
            name="Campaign library", filename=f"library/{owner_tenant}/campaign.mp4",
            file_type="mp4", owner_tenant_id=owner_tenant, is_active=True,
        )
        foreign_asset = BackgroundAsset(
            name="Other tenant library", filename=f"library/{other_tenant}/foreign.mp4",
            file_type="mp4", owner_tenant_id=other_tenant, is_active=True,
        )
        db.add_all([campaign_asset, foreign_asset])
        db.flush()
        asset_ids = [campaign_asset.id, foreign_asset.id]
        db.add(BatchCampaign(
            id=campaign_id, tenant_id=owner_tenant, created_by=owner.id,
            name="Review background", kind="lyric_video", status="active", expected_count=1,
        ))
        db.add(BatchCampaignItem(
            id=item_id, campaign_id=campaign_id, tenant_id=owner_tenant,
            ordinal=1, filename="song.wav", title="Song", artist="Artist",
            technical_code=f"B{suffix}", size_bytes=100, duration_seconds=2,
            sha256=hashlib.sha256(b"song").hexdigest(), upload_state="uploaded",
        ))
        db.add(Job(
            job_id=job_id, user_id=owner.id, tenant_id=owner_tenant,
            campaign_id=campaign_id, campaign_item_id=item_id, workload_class="batch",
            filename="song.wav", artist="Artist", song_title="Song",
            status="lyrics_approved", segments_json=[{"start": 0, "end": 1, "text": "verso"}],
            input_r2_key=f"inputs/{owner_tenant}/{job_id}/song.wav",
        ))
        db.add(BatchCampaignReviewer(campaign_id=campaign_id, user_id=reviewer.id))
        db.commit()
        campaign_asset_id, foreign_asset_id = asset_ids

    job_dir = os.path.join(OUTPUTS_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)
    with open(os.path.join(job_dir, "song.wav"), "wb") as handle:
        handle.write(b"\x00" * 512)

    headers = auth(reviewer_token)
    payload = {
        "job_id": job_id, "artist": "Artist", "song_title": "Song",
        "segments_json": '[{"start":0,"end":1,"text":"verso"}]',
        "base_revision": "0", "background_mode": "as_is",
    }
    try:
        generated = client.post("/generate", headers=headers, data={
            **payload, "background_id": str(campaign_asset_id),
        })
        assert generated.status_code == 200, generated.text
        with SessionLocal() as db:
            assert db.query(AssetUsage).filter_by(asset_id=campaign_asset_id, job_id=job_id).count() == 1
            job = db.query(Job).filter_by(job_id=job_id).one()
            job.status = "lyrics_approved"
            db.commit()
        blocked = client.post("/generate", headers=headers, data={
            **payload, "background_id": str(foreign_asset_id),
        })
        assert blocked.status_code == 404, blocked.text
        assert blocked.json()["detail"] == "Background not found."
        with SessionLocal() as db:
            assert db.query(AssetUsage).filter_by(asset_id=foreign_asset_id).count() == 0
    finally:
        with SessionLocal() as db:
            db.query(AssetUsage).filter(AssetUsage.asset_id.in_(asset_ids)).delete(synchronize_session=False)
            db.query(Job).filter_by(job_id=job_id).delete()
            db.query(BatchCampaignReviewer).filter_by(campaign_id=campaign_id).delete()
            db.query(BatchCampaignItem).filter_by(campaign_id=campaign_id).delete()
            db.query(BatchCampaign).filter_by(id=campaign_id).delete()
            db.query(BackgroundAsset).filter(BackgroundAsset.id.in_(asset_ids)).delete(synchronize_session=False)
            db.commit()
