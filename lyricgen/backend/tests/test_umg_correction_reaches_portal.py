"""La corrección tiene que llegar al portal que lee UMG, y el cierre tiene
que nombrar ese corte.

Cubre los tres huecos vistos en producción el 30 de noviembre de 2026:

- campaign_bulk escribía delivery.create en la tabla local (el lookup no
  encontraba la entrega del portal y creaba otra).
- La revisión humana cerraba contra el fingerprint publicado viejo aunque
  ya había un render nuevo con otro fingerprint.
- El portal ofrecía Aprobar si stale_since estaba vacío, aunque el
  snapshot publicado no era el render vigente.
"""
from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from database import (
    AuditLog, Delivery, DeliveryBatchItem, DeliveryChangeRequest, SessionLocal, User,
)
from delivery_freshness import client_correction_unpublished, render_fingerprint
from delivery_snapshots import portal_key
from tests.conftest import auth
from tests.test_art_track_campaigns import (
    _campaign_for, _run_bulk_delivery, _seed_campaign_job,
)
from tests.test_change_request_review_api import (
    _human_publication_body, _published_without_ticking, manual_request,
)
from tests.test_deliveries import (
    PORTAL_TOKEN, _edit_the_render, _portal_approval_body, _portal_token_env,
    _publication_copy_succeeds, all_r2_files_present, approved_job,
)


@contextmanager
def _portal_database(url: str):
    import database
    saved = (
        database.DELIVERIES_DATABASE_URL,
        database.deliveries_engine,
        database.DeliveriesSessionLocal,
        database._deliveries_url_bound,
        os.environ.get("DELIVERIES_DATABASE_URL"),
    )
    os.environ["DELIVERIES_DATABASE_URL"] = url
    database._deliveries_url_bound = "force-rebind"
    database.ensure_deliveries_binding()
    temporary = database.deliveries_engine
    try:
        yield temporary
    finally:
        database.DELIVERIES_DATABASE_URL = saved[0]
        database.deliveries_engine = saved[1]
        database.DeliveriesSessionLocal = saved[2]
        database._deliveries_url_bound = saved[3]
        if saved[4] is None:
            os.environ.pop("DELIVERIES_DATABASE_URL", None)
        else:
            os.environ["DELIVERIES_DATABASE_URL"] = saved[4]
        if temporary is not None and temporary is not saved[1] and temporary is not database.engine:
            temporary.dispose()


def _listed(client, delivery_id):
    items = client.get("/api/deliveries/items", headers={"X-Portal-Token": PORTAL_TOKEN}).json()
    return next(
        version for song in items["songs"] for version in song["versions"]
        if version["delivery_id"] == delivery_id
    )


def test_campaign_bulk_updates_the_portal_row_and_does_not_insert_locally(
    client, admin_token, monkeypatch, tmp_path,
):
    import art_track_campaigns as atc
    import database

    monkeypatch.setenv("BATCH_CAMPAIGN_ENABLED", "1")
    campaign = _campaign_for(client, admin_token, "Portal externo")
    job_id = _seed_campaign_job(campaign, s3_keys={
        "video": "t/j/lyric_video.mp4", "short": "t/j/short.mp4",
        "thumbnail": "t/j/thumbnail.jpg",
    })
    operation = _run_bulk_delivery(client, admin_token, campaign.id, "portal-db-" + uuid.uuid4().hex[:8])
    portal_url = "sqlite:///" + str(tmp_path / "portal.db")
    with _portal_database(portal_url):
        database.Base.metadata.create_all(database.deliveries_engine)
        with database.DeliveriesSessionLocal() as portal:
            existing = Delivery(
                job_id=job_id, label="Campaña", file_types=["video", "short", "thumbnail"],
                artist_snapshot="Artist", song_title_snapshot="Song", tenant_snapshot=campaign.tenant_id,
                portal_id="chile", added_by_user_id=1, added_at=datetime.now(timezone.utc),
                published_revision=2, published_render_fingerprint="0" * 64,
                published_file_keys={"video": "old/lyric_video.mp4"},
                file_sizes={"video": 10, "_latest_render_fingerprint": "f" * 64},
                content_updated_at=datetime.now(timezone.utc) - timedelta(days=30),
            )
            portal.add(existing)
            portal.commit()
            existing_id = existing.id
        with (
            patch.object(atc.storage, "is_enabled", return_value=True),
            patch.object(atc.storage, "object_exists", return_value=True),
            patch("delivery_snapshots.copy_snapshot", return_value={"video": "pinned/video.mp4", "short": "pinned/short.mp4", "thumbnail": "pinned/thumb.jpg"}),
        ):
            atc.process_delivery_batch(operation)
        with database.DeliveriesSessionLocal() as portal:
            row = portal.get(Delivery, existing_id)
            assert row is not None
            assert row.job_id == job_id
            assert row.published_revision == 3
            assert row.published_render_fingerprint != "0" * 64
            assert row.file_sizes["_latest_render_fingerprint"] == row.published_render_fingerprint
            assert row.file_sizes["video"] == 10
            assert client_correction_unpublished(None, row) is False
            assert portal.query(Delivery).filter(Delivery.job_id == job_id).count() == 1
        with SessionLocal() as local:
            assert local.query(Delivery).filter(Delivery.job_id == job_id).count() == 0
            item = local.query(DeliveryBatchItem).filter_by(delivery_batch_id=operation).one()
            assert item.status == "sent"
            assert item.delivery_id == existing_id
            audit = (
                local.query(AuditLog)
                .filter(AuditLog.action == "delivery.update")
                .order_by(AuditLog.id.desc())
                .first()
            )
            assert audit.detail["source"] == "campaign_bulk"
            assert audit.detail["delivery_id"] == existing_id
            assert audit.detail["deliveries_database"] == "portal"
            assert audit.detail["revision"] == 3
            destination = item.receipt["destination"]
            assert destination["mode"] == "external"
            assert destination["host"] == "sqlite"
            assert destination["database"].endswith(".db")
            assert audit.detail["deliveries_destination"] == destination
            assert "://" not in str(destination)


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_campaign_bulk_fails_instead_of_falling_back_to_the_local_database(
    client, admin_token, monkeypatch, environment,
):
    import art_track_campaigns as atc

    monkeypatch.setenv("BATCH_CAMPAIGN_ENABLED", "1")
    monkeypatch.setenv("ENVIRONMENT", environment)
    monkeypatch.setenv("REQUIRE_EXTERNAL_DELIVERIES_DB", "1")
    monkeypatch.delenv("DELIVERIES_ADDED_BY_USER_ID", raising=False)
    monkeypatch.delenv("DELIVERIES_DATABASE_URL", raising=False)
    campaign = _campaign_for(client, admin_token, "Sin portal")
    job_id = _seed_campaign_job(campaign, s3_keys={
        "video": "t/j/lyric_video.mp4", "short": "t/j/short.mp4",
        "thumbnail": "t/j/thumbnail.jpg",
    })
    operation = _run_bulk_delivery(client, admin_token, campaign.id, "no-portal-" + uuid.uuid4().hex[:8])
    with (
        patch.object(atc.storage, "is_enabled", return_value=True),
        patch.object(atc.storage, "object_exists", return_value=True),
    ):
        atc.process_delivery_batch(operation)
    with SessionLocal() as local:
        assert local.query(Delivery).filter(Delivery.job_id == job_id).count() == 0
        item = local.query(DeliveryBatchItem).filter_by(delivery_batch_id=operation).one()
        assert item.status == "failed"
        assert item.error_code == "portal_deliveries_database_unconfigured"


def test_production_api_with_added_by_and_no_url_publishes_locally(
    client, admin_token, monkeypatch,
):
    """genly-prd-ovh-api: ADDED_BY_USER_ID, sin URL y sin el flag.

    Prod es una sola base. El mapeo de autor no puede rechazar campaign_bulk.
    """
    import art_track_campaigns as atc

    monkeypatch.setenv("BATCH_CAMPAIGN_ENABLED", "1")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DELIVERIES_ADDED_BY_USER_ID", "62")
    monkeypatch.delenv("DELIVERIES_DATABASE_URL", raising=False)
    monkeypatch.delenv("REQUIRE_EXTERNAL_DELIVERIES_DB", raising=False)
    campaign = _campaign_for(client, admin_token, "Prod una base")
    job_id = _seed_campaign_job(campaign, s3_keys={
        "video": "t/j/lyric_video.mp4", "short": "t/j/short.mp4",
        "thumbnail": "t/j/thumbnail.jpg",
    })
    operation = _run_bulk_delivery(
        client, admin_token, campaign.id, "prd-ovh-api-" + uuid.uuid4().hex,
    )
    with (
        patch.object(atc.storage, "is_enabled", return_value=True),
        patch.object(atc.storage, "object_exists", return_value=True),
        patch("delivery_snapshots.copy_snapshot", return_value={
            "video": "pinned/video.mp4", "short": "pinned/short.mp4",
            "thumbnail": "pinned/thumb.jpg",
        }),
    ):
        result = atc.process_delivery_batch(operation)
    assert result["sent"] == 1
    assert result["failed"] == 0
    with SessionLocal() as local:
        row = local.query(Delivery).filter(Delivery.job_id == job_id).one()
        assert row.published_revision == 1
        item = local.query(DeliveryBatchItem).filter_by(delivery_batch_id=operation).one()
        assert item.status == "sent"
        assert item.error_code is None
        assert item.delivery_id == row.id
        assert item.receipt["destination"]["mode"] == "local"


def test_human_review_cannot_close_against_an_older_fingerprint(
    client, admin_token, manual_request, db,
):
    job, document, request, delivery = _published_without_ticking(
        client, admin_token, manual_request, db,
    )
    body = _human_publication_body(client, admin_token, request)
    body["publication_review_reason"] = "."
    published = delivery.published_render_fingerprint
    now = datetime.now(timezone.utc)
    job.edit_count = (job.edit_count or 0) + 1
    job.status = "done"
    job.completed_at = now
    job.render_params = {
        **(job.render_params or {}),
        "_rendered_segments_revision": document.revision,
        "_rendered_at": now.isoformat(),
    }
    delivery.stale_since = None
    delivery.stale_reason = None
    db.commit()
    assert render_fingerprint(job) != published
    listed = client.get(
        f"/admin/change-requests?status=all&change_request_id={request.id}&limit=1",
        headers=auth(admin_token),
    ).json()["items"][0]
    assert listed["publication"]["render_matches_editor"] is True
    assert listed["published_review"] is None
    response = client.post(
        f"/admin/change-requests/{request.id}/confirm-publication",
        headers=auth(admin_token), json=body,
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "publication_render_mismatch"
    db.expire_all()
    assert request.resolved_at is None
    assert delivery.published_render_fingerprint == published


def test_portal_hides_approve_when_the_snapshot_is_not_the_current_render(
    client, admin_token, approved_job, db, all_r2_files_present,
):
    published = client.post(
        f"/admin/deliveries/from-job/{approved_job.job_id}",
        headers=auth(admin_token), json={},
    )
    assert published.status_code == 200, published.text
    delivery_id = published.json()["delivery_id"]
    row = db.get(Delivery, delivery_id)
    assert row.published_file_keys
    old_keys = dict(row.published_file_keys)
    _edit_the_render(db, approved_job)
    row = db.get(Delivery, delivery_id)
    row.stale_since = None
    row.stale_reason = None
    db.commit()
    assert render_fingerprint(approved_job) != row.published_render_fingerprint

    version = _listed(client, delivery_id)
    assert version["publication_pending"] is True
    assert version["updating"] is False
    approve = client.post(
        f"/api/deliveries/{delivery_id}/approve",
        headers={"X-Portal-Token": PORTAL_TOKEN},
        json=_portal_approval_body(db, delivery_id),
    )
    assert approve.status_code == 409, approve.text
    db.expire_all()
    assert db.get(Delivery, delivery_id).approved_at is None
    assert db.get(Delivery, delivery_id).published_file_keys == old_keys


def test_correction_is_served_and_then_the_request_can_close(
    client, admin_token, manual_request, db, all_r2_files_present,
):
    job, document, request, delivery = _published_without_ticking(
        client, admin_token, manual_request, db,
    )
    old_key = portal_key(delivery, "video")
    old_revision = delivery.published_revision
    _edit_the_render(db, job)
    delivery = db.get(Delivery, request.delivery_id)
    delivery.stale_since = None
    delivery.stale_reason = None
    db.commit()

    version = _listed(client, delivery.id)
    assert version["publication_pending"] is True
    blocked = client.post(
        f"/admin/change-requests/{request.id}/confirm-publication",
        headers=auth(admin_token),
        json={
            "reviewed_render_fingerprint": render_fingerprint(job),
            "reviewed_editor_revision": document.revision,
            "confirmed_items": 1,
        },
    )
    assert blocked.status_code == 409, blocked.text
    db.expire_all()
    assert request.resolved_at is None

    delivery.file_sizes = {"video": 20, "_latest_render_fingerprint": "f" * 64}
    db.commit()
    again = client.post(
        f"/admin/deliveries/from-job/{job.job_id}",
        headers=auth(admin_token), json={},
    )
    assert again.status_code == 200, again.text
    db.expire_all()
    delivery = db.get(Delivery, request.delivery_id)
    assert delivery.published_revision == old_revision + 1
    assert delivery.published_render_fingerprint == render_fingerprint(job)
    assert delivery.file_sizes["_latest_render_fingerprint"] == delivery.published_render_fingerprint
    assert delivery.file_sizes["video"] == 20
    assert client_correction_unpublished(None, delivery) is False
    served = portal_key(delivery, "video")
    assert served == delivery.published_file_keys["video"]
    assert served != old_key
    assert _listed(client, delivery.id)["publication_pending"] is False

    me = client.get("/auth/me", headers=auth(admin_token)).json()
    closed = client.post(
        f"/admin/change-requests/{request.id}/confirm-publication",
        headers=auth(admin_token),
        json={
            "reviewed_render_fingerprint": render_fingerprint(job),
            "reviewed_editor_revision": document.revision,
            "confirmed_items": 1,
        },
    )
    assert closed.status_code == 200, closed.text
    db.expire_all()
    request = db.get(DeliveryChangeRequest, request.id)
    assert request.resolution_source == "publication"
    assert request.resolved_by_revision == delivery.published_revision
    note = request.resolution_note
    resolved_at = request.resolved_at
    mapped_user = User(
        username=f"portal-{uuid.uuid4().hex[:8]}",
        email=f"mapped-{uuid.uuid4().hex[:8]}@epical.digital",
        hashed_password="x", role="admin", tenant_id="default", is_active=True,
    )
    db.add(mapped_user)
    db.commit()
    request.resolved_by_user_id = mapped_user.id
    db.commit()

    listed = client.get(
        f"/admin/change-requests?status=all&change_request_id={request.id}&limit=1",
        headers=auth(admin_token),
    ).json()["items"][0]
    assert listed["resolved_by"] == (me["email"] or me["username"])
    assert listed["resolved_by"] != mapped_user.email
    assert listed["resolved_by_actor_id"] == me["id"]
    assert listed["resolved_by_portal_user"] == mapped_user.username
    assert listed["closed_over_unpublished_render"] is False
    db.expire_all()
    assert db.get(DeliveryChangeRequest, request.id).resolved_by_user_id == mapped_user.id
    assert db.get(DeliveryChangeRequest, request.id).resolution_note == note

    job.edit_count = (job.edit_count or 0) + 1
    db.commit()
    flagged = client.get(
        f"/admin/change-requests?status=resolved&change_request_id={request.id}&limit=1",
        headers=auth(admin_token),
    ).json()["items"][0]
    assert flagged["closed_over_unpublished_render"] is True
    db.expire_all()
    kept = db.get(DeliveryChangeRequest, request.id)
    assert kept.resolved_at == resolved_at
    assert kept.resolution_note == note
    assert kept.resolved_by_revision == delivery.published_revision


def test_recorded_fingerprint_hides_approve_when_the_portal_cannot_see_the_job():
    delivery = SimpleNamespace(
        published_file_keys={"video": "published/old.mp4"},
        published_render_fingerprint="a" * 64,
        file_sizes={"_latest_render_fingerprint": "b" * 64},
        stale_since=None,
        stale_reason=None,
    )
    assert client_correction_unpublished(None, delivery) is True
    delivery.file_sizes = {"_latest_render_fingerprint": "a" * 64}
    assert client_correction_unpublished(None, delivery) is False
    delivery.published_file_keys = None
    delivery.file_sizes = {"_latest_render_fingerprint": "b" * 64}
    assert client_correction_unpublished(None, delivery) is False


def test_external_portal_is_a_flag_not_the_environment_name(monkeypatch):
    import database

    monkeypatch.delenv("REQUIRE_EXTERNAL_DELIVERIES_DB", raising=False)
    monkeypatch.delenv("DELIVERIES_ADDED_BY_USER_ID", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "staging")
    assert database.portal_deliveries_required() is False
    monkeypatch.setenv("ENVIRONMENT", "production")
    assert database.portal_deliveries_required() is False
    monkeypatch.setenv("REQUIRE_EXTERNAL_DELIVERIES_DB", "1")
    assert database.portal_deliveries_required() is True
    monkeypatch.delenv("REQUIRE_EXTERNAL_DELIVERIES_DB")
    monkeypatch.setenv("DELIVERIES_ADDED_BY_USER_ID", "62")
    assert database.portal_deliveries_required() is False


def test_destination_identity_omits_credentials(monkeypatch):
    import database

    url = "postgresql://portal_user:s3cret@db.internal:5432/genly_prd"
    # No llama a ensure: normalizar la URL abriría un engine contra ese host.
    monkeypatch.setattr(database, "DELIVERIES_DATABASE_URL", url)
    monkeypatch.setattr(database, "ensure_deliveries_binding", lambda: None)
    destination = database.deliveries_destination()
    assert destination == {"mode": "external", "host": "db.internal", "database": "genly_prd"}
    assert "s3cret" not in str(destination)
    assert "portal_user" not in str(destination)


def test_workers_name_a_missing_external_database(monkeypatch):
    import database

    monkeypatch.setenv("REQUIRE_EXTERNAL_DELIVERIES_DB", "1")
    monkeypatch.delenv("DELIVERIES_DATABASE_URL", raising=False)
    monkeypatch.delenv("DELIVERIES_ADDED_BY_USER_ID", raising=False)
    saved = (database.DELIVERIES_DATABASE_URL, database._deliveries_url_bound)
    database.DELIVERIES_DATABASE_URL = ""
    database._deliveries_url_bound = ""
    try:
        assert database.warn_deliveries_destination(
            ["campaign_control", "transcription_batch"]) == "portal_deliveries_database_unconfigured"
        assert database.warn_deliveries_destination(["enterprise", "default"]) == "freshness_writes_skipped"
        assert database.warn_deliveries_destination(["batch_render"]) == "freshness_writes_skipped"
        assert database.warn_deliveries_destination(["transcription_quality"]) == "freshness_writes_skipped"
        monkeypatch.delenv("REQUIRE_EXTERNAL_DELIVERIES_DB")
        assert database.warn_deliveries_destination(["campaign_control"]) is None
    finally:
        database.DELIVERIES_DATABASE_URL, database._deliveries_url_bound = saved


def test_freshness_writers_skip_the_local_table_when_an_external_portal_is_required(
    db, approved_job, monkeypatch,
):
    from delivery_freshness import mark_deliveries_stale, note_latest_render

    row = Delivery(
        job_id=approved_job.job_id, label="Portal", file_types=["video"],
        artist_snapshot="Artist", song_title_snapshot="Song", tenant_snapshot=approved_job.tenant_id,
        portal_id="chile", added_by_user_id=1, added_at=datetime.now(timezone.utc),
        published_revision=1, published_render_fingerprint="a" * 64,
        published_file_keys={"video": "published/old.mp4"},
    )
    db.add(row)
    db.commit()
    monkeypatch.setenv("REQUIRE_EXTERNAL_DELIVERIES_DB", "1")
    monkeypatch.delenv("DELIVERIES_DATABASE_URL", raising=False)
    assert mark_deliveries_stale(approved_job.job_id) == 0
    assert note_latest_render(approved_job.job_id) == 0
    db.expire_all()
    assert db.get(Delivery, row.id).stale_since is None
    monkeypatch.delenv("REQUIRE_EXTERNAL_DELIVERIES_DB")
    assert mark_deliveries_stale(approved_job.job_id) == 1
    db.expire_all()
    assert db.get(Delivery, row.id).stale_since is not None


def test_a_failed_campaign_retries_only_against_the_external_database(
    client, admin_token, monkeypatch, tmp_path,
):
    """El worker sin URL falla. Con la URL, el reintento actualiza la fila
    del portal y repetirlo no crea otra ni sube la revisión."""
    import art_track_campaigns as atc
    import database

    monkeypatch.setenv("BATCH_CAMPAIGN_ENABLED", "1")
    monkeypatch.setenv("REQUIRE_EXTERNAL_DELIVERIES_DB", "1")
    monkeypatch.delenv("DELIVERIES_DATABASE_URL", raising=False)
    campaign = _campaign_for(client, admin_token, "Reintento")
    job_id = _seed_campaign_job(campaign, s3_keys={
        "video": "t/j/lyric_video.mp4", "short": "t/j/short.mp4",
        "thumbnail": "t/j/thumbnail.jpg",
    })
    operation = _run_bulk_delivery(client, admin_token, campaign.id, "retry-ext-" + uuid.uuid4().hex)
    with (
        patch.object(atc.storage, "is_enabled", return_value=True),
        patch.object(atc.storage, "object_exists", return_value=True),
    ):
        atc.process_delivery_batch(operation)
    with SessionLocal() as local:
        assert local.query(Delivery).filter(Delivery.job_id == job_id).count() == 0
        item = local.query(DeliveryBatchItem).filter_by(delivery_batch_id=operation).one()
        assert item.status == "failed"
        assert item.error_code == "portal_deliveries_database_unconfigured"

    portal_url = "sqlite:///" + str(tmp_path / "portal.db")
    with _portal_database(portal_url):
        database.Base.metadata.create_all(database.deliveries_engine)
        with database.DeliveriesSessionLocal() as portal:
            existing = Delivery(
                job_id=job_id, label="Campaña", file_types=["video", "short", "thumbnail"],
                artist_snapshot="Artist", song_title_snapshot="Song", tenant_snapshot=campaign.tenant_id,
                portal_id="chile", added_by_user_id=1, added_at=datetime.now(timezone.utc),
                published_revision=2, published_render_fingerprint="0" * 64,
                published_file_keys={"video": "old/lyric_video.mp4"},
            )
            portal.add(existing)
            portal.commit()
            existing_id = existing.id
        with (
            patch.object(atc.storage, "is_enabled", return_value=True),
            patch.object(atc.storage, "object_exists", return_value=True),
            patch("delivery_snapshots.copy_snapshot", return_value={"video": "pinned/video.mp4", "short": "pinned/short.mp4", "thumbnail": "pinned/thumb.jpg"}),
        ):
            atc.process_delivery_batch(operation)
            with database.DeliveriesSessionLocal() as portal:
                first = portal.get(Delivery, existing_id)
                revision = first.published_revision
                fingerprint = first.published_render_fingerprint
            assert revision == 3
            with SessionLocal() as local:
                item = local.query(DeliveryBatchItem).filter_by(delivery_batch_id=operation).one()
                item.status = "failed"
                local.commit()
            atc.process_delivery_batch(operation)
            atc.process_delivery_batch(operation)
        with database.DeliveriesSessionLocal() as portal:
            row = portal.get(Delivery, existing_id)
            assert portal.query(Delivery).filter(Delivery.job_id == job_id).count() == 1
            assert row.published_revision == revision
            assert row.published_render_fingerprint == fingerprint
        with SessionLocal() as local:
            assert local.query(Delivery).filter(Delivery.job_id == job_id).count() == 0
            item = local.query(DeliveryBatchItem).filter_by(delivery_batch_id=operation).one()
            assert item.status == "sent"
            assert item.receipt["destination"]["mode"] == "external"
            assert item.receipt["destination"]["host"] == "sqlite"
