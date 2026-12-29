"""Durable high-volume campaign ingestion and orchestration.

The local uploader only moves bytes. This module owns campaign state,
tenant scoping, bounded promotion into the existing transcription pipeline,
and per-tab review claims. No background generation happens here.
"""

from __future__ import annotations

from campaign_search import matches_search, matches_song

import hashlib
from collections import Counter
import logging
import math
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from types import SimpleNamespace
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, load_only

from auth import get_current_user, has_art_track_access
from campaign_review_access import granted_campaign_ids, has_reviewer_grant
from database import (
    AuditLog,
    BatchCampaign,
    BatchCampaignItem,
    BatchUploadSession,
    EditorDocument,
    Job,
    ProductEvent,
    SessionLocal,
    User,
    get_db,
)
from jobs import create_job
from machine_evidence import MachineSnapshotMissing
import storage
import umg_metadata


router = APIRouter(prefix="/batch", tags=["batch-campaigns"])
logger = logging.getLogger(__name__)

CAMPAIGN_STATUSES = frozenset({"active", "paused", "completed", "cancelled"})
ITEM_LIMIT = int(os.environ.get("BATCH_CAMPAIGN_ITEM_LIMIT", "1000"))
ART_TRACK_ITEM_LIMIT = min(int(os.environ.get("BATCH_ART_TRACK_ITEM_LIMIT", "500")), 500)
TRANSCRIPTION_WINDOW = int(os.environ.get("BATCH_TRANSCRIPTION_WINDOW", "30"))
# The conservative platform default remains 50.  Large campaigns must opt in
# explicitly through stage1_pipeline.lyrics_ready_limit; this avoids silently
# widening every tenant while still allowing the 300-song August queue.
LYRICS_READY_LIMIT = int(os.environ.get("BATCH_LYRICS_READY_LIMIT", "50"))
SEPARATION_WINDOW = int(os.environ.get("BATCH_SEPARATION_WINDOW", "300"))
RENDER_WINDOW = int(os.environ.get("BATCH_RENDER_WINDOW", "10"))
FINAL_REVIEW_LIMIT = int(os.environ.get("BATCH_FINAL_REVIEW_LIMIT", "50"))
PART_SIZE = int(os.environ.get("MULTIPART_PART_SIZE_BYTES", str(8 * 1024 * 1024)))
MULTIPART_THRESHOLD = int(os.environ.get("MULTIPART_THRESHOLD_BYTES", str(16 * 1024 * 1024)))
PAIR_TTL_MINUTES = int(os.environ.get("BATCH_PAIR_CODE_TTL_MINUTES", "10"))
UPLOAD_TOKEN_HOURS = int(os.environ.get("BATCH_UPLOAD_TOKEN_HOURS", "12"))
RECONCILE_SECONDS = int(os.environ.get("BATCH_RECONCILE_SECONDS", "30"))
MAX_AUDIO_BYTES = int(os.environ.get("BATCH_MAX_AUDIO_BYTES", str(500 * 1024 * 1024)))
MAX_AUDIO_DURATION = float(os.environ.get("BATCH_MAX_AUDIO_DURATION", "3600"))

_ACTIVE_TRANSCRIPTION = frozenset({"awaiting_upload", "transcribing_queued", "transcribing"})
_ACTIVE_SEPARATION = frozenset({"separation_queued", "separating"})
_ACTIVE_RENDER = frozenset({"queued", "processing", "editing", "background_generating", "rendering"})
_POST_RENDER_REVIEW = frozenset({"pending_review", "done", "rejected"})
_FAILURE = frozenset({"error", "transcription_failed", "validation_failed", "rejected"})
_DISCARDABLE = _FAILURE | {"transcribed", "transcribed_pending"}
_SAFE_SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_PENDING_REVIEW_STATES = frozenset({"pending", "processing", "ready", "reviewing", "failed"})
_APPROVED_REVIEW_STATES = frozenset({"approved", "exported"})
_ALL_REVIEW_STATES = _PENDING_REVIEW_STATES | _APPROVED_REVIEW_STATES | {"discarded"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _allows_song_review(campaign: BatchCampaign, job: Job) -> bool:
    # Completion closes the initial batch, but delivered songs can still need
    # corrections. Keep pause/cancel authoritative and never restart the feeder.
    return campaign.status == "active" or (
        campaign.status == "completed" and job.status in _POST_RENDER_REVIEW
    )


def art_track_feature_enabled() -> bool:
    raw = os.environ.get("BATCH_ART_TRACK_ENABLED")
    if raw is None:
        return feature_enabled()
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def _latest_semaforo_verdicts(
    db: Session,
    job_ids: list[str],
) -> dict[str, dict[str, Any]]:
    wanted = set(job_ids)
    if not wanted:
        return {}
    verdict_job = AuditLog.detail["job_id"].as_string()
    ranked = db.query(
        verdict_job.label("job_id"),
        AuditLog.detail.label("detail"),
        func.row_number().over(
            partition_by=verdict_job, order_by=AuditLog.id.desc(),
        ).label("verdict_rank"),
    ).filter(
        AuditLog.action.in_(("semaforo.verdict.v2", "semaforo.verdict.v1")),
        verdict_job.in_(wanted),
    ).subquery()
    # Return one row per requested job instead of materializing the entire
    # history of all campaigns in every API process.
    return {
        row.job_id: dict(row.detail or {})
        for row in db.query(ranked.c.job_id, ranked.c.detail).filter(
            ranked.c.verdict_rank == 1,
        ).all()
    }


def _delivery_rank(
    item: BatchCampaignItem,
    verdict: dict[str, Any] | None,
) -> tuple[int, int, float, int]:
    title = f"{item.title or ''} {item.filename or ''}".lower()
    is_live = "live" in title or "en vivo" in title
    color = str((verdict or {}).get("color") or "red").lower()
    color_rank = {"green": 0, "yellow": 1, "red": 2}.get(color, 2)
    signal_rank = _number((verdict or {}).get("rank_key"), 9_999.0)
    return (1 if is_live else 0, color_rank, signal_rank, int(item.ordinal or 0))


def feature_enabled() -> bool:
    return os.environ.get("BATCH_CAMPAIGN_ENABLED", "0").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _scope_enabled(user: dict) -> bool:
    if user.get("role") == "admin":
        return feature_enabled()
    allowed = {
        value.strip().lower()
        for value in os.environ.get("BATCH_CAMPAIGN_SCOPES", "").split(",")
        if value.strip()
    }
    scopes = {
        str(user.get("tenant_id") or "").strip().lower(),
        str(user.get("billing_group") or "").strip().lower(),
    }
    return feature_enabled() and bool((scopes - {""}) & allowed)


def _require_scope(user: dict) -> None:
    """Tenant feature gate. Creating a campaign stays behind this check."""
    if not _scope_enabled(user):
        raise HTTPException(status_code=404, detail="Batch campaigns are not enabled.")


def _require_scope_or_grant(user: dict) -> None:
    """A grant opens authorized campaigns, never campaign creation."""
    if _scope_enabled(user):
        return
    # A cross-tenant reviewer grant is enough to open the granted campaign
    # even when the reviewer's own tenant is outside BATCH_CAMPAIGN_SCOPES.
    if feature_enabled() and user.get("id"):
        from database import SessionLocal
        with SessionLocal() as scope_db:
            if granted_campaign_ids(scope_db, user["id"]):
                return
    raise HTTPException(status_code=404, detail="Batch campaigns are not enabled.")


def _campaign_or_404(db: Session, campaign_id: str, user: dict) -> BatchCampaign:
    campaign = db.query(BatchCampaign).filter(BatchCampaign.id == campaign_id).first()
    if campaign is None or (
        user.get("role") != "admin"
        and campaign.tenant_id != user["tenant_id"]
        and not has_reviewer_grant(db, campaign_id, user["id"])
    ):
        raise HTTPException(status_code=404, detail="Campaign not found.")
    return campaign


def _require_manager(campaign: BatchCampaign, user: dict) -> None:
    if user.get("role") != "admin" and campaign.created_by != user.get("id"):
        raise HTTPException(status_code=403, detail="Only the campaign owner can change it.")


def _hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


_SOURCE_REFERENCE_KEY = "source_reference"


def _validated_source_reference(
    incoming: ManifestItem,
) -> dict[str, Any] | None:
    """Return the durable per-item source contract or reject it atomically."""
    reference = incoming.source_reference
    if reference is None:
        return None
    payload = reference.model_dump(mode="json")
    payload["text"] = str(payload.get("text") or "").strip()
    payload["text_sha256"] = str(payload.get("text_sha256") or "").lower()
    payload["source_audio_sha256"] = str(
        payload.get("source_audio_sha256") or ""
    ).lower()
    payload["source_asset_id"] = str(payload.get("source_asset_id") or "").strip()
    payload["row_numbers"] = sorted(set(int(row) for row in payload.get("row_numbers") or []))

    if payload["source_asset_id"] != str(incoming.client_id or ""):
        raise HTTPException(status_code=422, detail={"code": "source_reference_asset_mismatch"})
    if payload["source_audio_sha256"] != incoming.sha256.lower():
        raise HTTPException(status_code=422, detail={"code": "source_reference_audio_mismatch"})

    if payload["status"] == "absent":
        if payload["source_kind"] != "none" or payload["text"] or payload["row_numbers"]:
            raise HTTPException(
                status_code=422,
                detail={"code": "invalid_absent_source_reference"},
            )
        if payload["association_basis"] != "none" or not str(
            payload.get("absence_reason") or ""
        ).strip():
            raise HTTPException(
                status_code=422,
                detail={"code": "absent_source_reference_requires_reason"},
            )
        return payload

    parsed = urlparse(str(payload.get("source_url") or ""))
    digest = hashlib.sha256(payload["text"].encode("utf-8")).hexdigest()
    if (
        payload["source_kind"] != "google_sheet"
        or parsed.scheme != "https"
        or parsed.netloc.lower() != "docs.google.com"
        or not payload["source_document_id"]
        or not parsed.path.startswith(f"/spreadsheets/d/{payload['source_document_id']}/")
        or not payload["sheet_name"]
        or not payload["row_numbers"]
        or any(row < 1 for row in payload["row_numbers"])
        or not payload["artist"]
        or not payload["track"]
        or not payload["text"]
        or not re.fullmatch(r"[0-9a-f]{64}", payload["text_sha256"])
        or payload["text_sha256"] != digest
        or payload["association_basis"] == "none"
    ):
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_candidate_source_reference"},
        )
    if payload["source_asset_id"] != str(incoming.client_id or ""):
        raise HTTPException(
            status_code=422,
            detail={"code": "source_reference_asset_mismatch"},
        )
    if payload["source_audio_sha256"] != incoming.sha256.lower():
        raise HTTPException(
            status_code=422,
            detail={"code": "source_reference_audio_mismatch"},
        )
    return payload


def _stored_source_reference(item: BatchCampaignItem | None) -> dict[str, Any] | None:
    if item is None:
        return None
    value = dict(item.render_overrides or {}).get(_SOURCE_REFERENCE_KEY)
    return dict(value) if isinstance(value, dict) else None


def _public_render_overrides(item: BatchCampaignItem | None) -> dict[str, Any]:
    """Keep raw catalogue text out of generic cards and render parameters."""
    overrides = dict(item.render_overrides or {}) if item else {}
    overrides.pop(_SOURCE_REFERENCE_KEY, None)
    return overrides


def _source_reference_payload(
    item: BatchCampaignItem | None,
    job: Job | None = None,
    *,
    include_text: bool,
) -> dict[str, Any] | None:
    stored = _stored_source_reference(item)
    if stored is None:
        return None
    quality = dict(job.transcription_quality or {}) if job else {}
    outcome = quality.get("catalog_reference")
    result = {
        key: value for key, value in stored.items()
        if key != "text" or include_text
    }
    if isinstance(outcome, dict):
        result["audio_validation"] = dict(outcome)
    return result


def _phase(upload_state: str, job_status: str | None, metadata_error: str | None = None) -> str:
    if job_status in _ACTIVE_SEPARATION:
        return "separating"
    if job_status == "separation_ready":
        return "separation_ready"
    if job_status == "discarded":
        return "discarded"
    if job_status in _ACTIVE_TRANSCRIPTION:
        return "transcribing"
    if job_status in {"transcribed_pending", "transcribed"}:
        return "lyrics_ready"
    if job_status == "lyrics_approved":
        return "lyrics_approved"
    if job_status in _ACTIVE_RENDER:
        return "rendering"
    if job_status == "pending_review":
        return "final_review"
    if job_status == "done":
        return "done"
    if job_status in _FAILURE or upload_state == "error" or metadata_error in {
        "invalid_size", "invalid_duration", "promotion_failed",
    }:
        return "failed"
    if upload_state == "uploaded":
        return "waiting_processing"
    if upload_state == "uploading":
        return "uploading"
    return "waiting_upload"


def _campaign_rows(db: Session, campaign_id: str) -> list[tuple[BatchCampaignItem, Job | None]]:
    return db.query(BatchCampaignItem, Job).outerjoin(
        Job, Job.campaign_item_id == BatchCampaignItem.id,
    ).filter(BatchCampaignItem.campaign_id == campaign_id).order_by(
        BatchCampaignItem.ordinal.asc(),
    ).all()


def _summary_payload(campaign, counters, registered_count, reviewer_summary):
    return {
        "id": campaign.id,
        "reviewer_campaign_status": reviewer_summary,
        "name": campaign.name,
        "status": campaign.status,
        "created_by": campaign.created_by,
        "expected_count": campaign.expected_count,
        "kind": campaign.kind or "lyric_video",
        "destination_portal": campaign.destination_portal,
        "preset_version": campaign.preset_version,
        "registered_count": registered_count,
        "default_render_params": campaign.default_render_params or {},
        "counters": counters,
        "created_at": campaign.created_at.isoformat() if campaign.created_at else None,
        "updated_at": campaign.updated_at.isoformat() if campaign.updated_at else None,
        "completed_at": campaign.completed_at.isoformat() if campaign.completed_at else None,
    }


def _summaries(db: Session, campaigns: list[BatchCampaign]) -> dict[str, dict[str, Any]]:
    """Legacy phase counters in one small query, independent of catalog size.

    Group the raw inputs, then reuse _phase so its precedence stays identical
    for errors, missing jobs and in-flight statuses. Pipeline counts have a
    different lineage/publication contract and remain separate.
    """
    if not campaigns:
        return {}
    counters = {campaign.id: {key: 0 for key in (
        "waiting_upload", "uploading", "waiting_processing", "transcribing",
        "separating", "separation_ready", "lyrics_ready", "lyrics_approved",
        "rendering", "final_review", "done", "failed", "discarded",
    )} for campaign in campaigns}
    totals = dict.fromkeys(counters, 0)
    grouped = db.query(
        BatchCampaignItem.campaign_id, BatchCampaignItem.upload_state,
        BatchCampaignItem.metadata_error, Job.status, func.count().label("item_count"),
    ).outerjoin(Job, Job.campaign_item_id == BatchCampaignItem.id).filter(
        BatchCampaignItem.campaign_id.in_(list(counters)),
    ).group_by(
        BatchCampaignItem.campaign_id, BatchCampaignItem.upload_state,
        BatchCampaignItem.metadata_error, Job.status,
    ).all()
    for row in grouped:
        counters[row.campaign_id][_phase(row.upload_state, row.status, row.metadata_error)] += row.item_count
        totals[row.campaign_id] += row.item_count
    from reviewer_assist_scope import display_enabled
    from reviewer_campaign_product import campaign_payload
    result = {}
    for campaign in campaigns:
        reviewer_summary = None
        if display_enabled(campaign.id):
            # The single explicitly enabled roster still needs source-bound
            # receipts. Load only the fields needed for freshness validation.
            receipt_rows = db.execute(select(
                BatchCampaignItem.id, Job.job_id, Job.campaign_id,
                Job.input_audio_sha256, Job.audio_revision,
                Job.transcription_quality["reviewer_campaign_status"].label("receipt"),
            ).outerjoin(Job, Job.campaign_item_id == BatchCampaignItem.id).where(
                BatchCampaignItem.campaign_id == campaign.id,
            )).all()
            pairs = [(row.id, SimpleNamespace(
                job_id=row.job_id, campaign_id=row.campaign_id,
                input_audio_sha256=row.input_audio_sha256, audio_revision=row.audio_revision,
                transcription_quality=({"reviewer_campaign_status": row.receipt} if row.receipt is not None else {}),
            ) if row.job_id else None) for row in receipt_rows]
            reviewer_summary, _ = campaign_payload(db, campaign.id, pairs)
        result[campaign.id] = _summary_payload(
            campaign, counters[campaign.id], totals[campaign.id], reviewer_summary,
        )
    return result


def _summary(db: Session, campaign: BatchCampaign) -> dict[str, Any]:
    return _summaries(db, [campaign])[campaign.id]


class CampaignCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    expected_count: int = Field(default=0, ge=0, le=ITEM_LIMIT)
    default_render_params: dict[str, Any] = Field(default_factory=dict)
    kind: str = Field(default="lyric_video", pattern="^(lyric_video|art_track)$")
    destination_portal: str | None = Field(default=None, pattern="^(argentina|chile|files)$")


class CampaignPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    status: str | None = None
    default_render_params: dict[str, Any] | None = None
    destination_portal: str | None = Field(default=None, pattern="^(argentina|chile|files)$")


class SourceReferenceInput(BaseModel):
    """Tenant-private lyric source bound to one exact uploaded recording.

    ``candidate`` means metadata established a conservative association but
    the worker must still attest and align the text against the audio before
    it may affect the editable transcription. ``absent`` is persisted too so
    the reviewer can distinguish an intentional audio-only row from a lost
    spreadsheet field.
    """

    status: Literal["candidate", "absent"]
    source_kind: Literal["google_sheet", "none"]
    source_url: str = Field(default="", max_length=2048)
    source_document_id: str = Field(default="", max_length=200)
    sheet_name: str = Field(default="", max_length=200)
    row_numbers: list[int] = Field(default_factory=list, max_length=10)
    artist: str = Field(default="", max_length=255)
    track: str = Field(default="", max_length=500)
    text: str = Field(default="", max_length=50000)
    text_sha256: str = Field(default="", max_length=64)
    association_basis: Literal[
        "exact_normalized",
        "duplicate_identical_rows",
        "artist_alias",
        "title_typo",
        "none",
    ]
    source_asset_id: str = Field(default="", max_length=100)
    source_audio_sha256: str = Field(default="", max_length=64)
    absence_reason: str = Field(default="", max_length=255)


class ManifestItem(BaseModel):
    client_id: str | None = Field(default=None, max_length=100)
    filename: str = Field(..., min_length=1, max_length=500)
    title: str | None = Field(default=None, max_length=500)
    artist: str | None = Field(default=None, max_length=255)
    technical_code: str | None = Field(default=None, max_length=64)
    size_bytes: int = Field(..., gt=0)
    duration_seconds: float | None = Field(default=None, ge=0)
    sha256: str = Field(..., min_length=64, max_length=64)
    metadata_error: str | None = Field(default=None, max_length=255)
    source_reference: SourceReferenceInput | None = None


class ManifestRequest(BaseModel):
    items: list[ManifestItem] = Field(..., min_length=1, max_length=100)


class PairExchange(BaseModel):
    campaign_id: str = Field(..., min_length=12, max_length=12)
    code: str = Field(..., min_length=8, max_length=32)


class UploadComplete(BaseModel):
    parts: list[dict[str, Any]] = Field(default_factory=list, max_length=10000)


class ItemPatch(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    artist: str | None = Field(default=None, max_length=255)
    technical_code: str | None = Field(default=None, max_length=64)
    render_overrides: dict[str, Any] | None = None


class RetryItemResponse(BaseModel):
    job_id: str | None = None
    status: str


class LyricsApprovalRequest(BaseModel):
    editor_revision: int = Field(..., ge=0)
    editor_version_id: str | None = Field(default=None, max_length=36)
    confirmed_line_ids: list[str] = Field(..., min_length=1, max_length=2000)
    review_scope: Literal["song"] = "song"
    lyrics_confirmed: bool
    timings_confirmed: bool
    heard_against_audio: bool


@router.get("/campaigns/access")
def campaign_access(current_user: dict = Depends(get_current_user)):
    return {
        "enabled": _scope_enabled(current_user),
        "item_limit": ITEM_LIMIT,
        "source_reference_schema": 1,
    }


@router.post("/campaigns")
def create_campaign(
    body: CampaignCreate,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_scope(current_user)
    if "creative_plan" in body.default_render_params:
        raise HTTPException(422, detail="Registrá el acuerdo desde Estilo y fondos para conservar su autor e historial")
    if body.kind == "art_track":
        if not art_track_feature_enabled():
            raise HTTPException(status_code=404, detail="Art-track campaigns are not enabled.")
        if not has_art_track_access(current_user):
            raise HTTPException(status_code=403, detail="Art Track is not enabled for this account.")
        if body.expected_count > ART_TRACK_ITEM_LIMIT:
            raise HTTPException(status_code=422, detail=f"Art-track campaigns accept at most {ART_TRACK_ITEM_LIMIT} audios.")
    campaign = BatchCampaign(
        id=uuid.uuid4().hex[:12],
        tenant_id=current_user["tenant_id"],
        created_by=current_user["id"],
        name=body.name.strip(),
        expected_count=body.expected_count,
        status="active",
        default_render_params=body.default_render_params or {},
        kind=body.kind,
        destination_portal=body.destination_portal,
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(campaign)
    db.commit()
    return _summary(db, campaign)


@router.get("/campaigns")
def list_campaigns(
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_scope_or_grant(current_user)
    query = db.query(BatchCampaign)
    if current_user.get("role") != "admin":
        query = query.filter(or_(
            BatchCampaign.tenant_id == current_user["tenant_id"],
            BatchCampaign.id.in_(granted_campaign_ids(db, current_user["id"])),
        ))
    rows = query.order_by(BatchCampaign.created_at.desc()).limit(100).all()
    from campaign_pipeline import pipeline_counts_bulk
    pipelines = pipeline_counts_bulk(db, rows)
    from campaign_change_requests import feature_enabled as changes_enabled
    summaries = _summaries(db, rows)
    return {"items": [
        {**summaries[row.id], "pipeline": pipelines.get(row.id)} for row in rows
    ], "can_view_accounts": current_user.get("role") == "admin",
        "features": {"change_requests_inbox": changes_enabled()}}


@router.get("/campaigns/{campaign_id}")
def get_campaign(
    campaign_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_scope_or_grant(current_user)
    return _summary(db, _campaign_or_404(db, campaign_id, current_user))


@router.patch("/campaigns/{campaign_id}")
def patch_campaign(
    campaign_id: str,
    body: CampaignPatch,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_scope_or_grant(current_user)
    campaign = _campaign_or_404(db, campaign_id, current_user)
    _require_manager(campaign, current_user)
    campaign = db.query(BatchCampaign).filter_by(id=campaign_id).populate_existing().with_for_update().one()
    if body.default_render_params is not None:
        from campaign_creative import KEY, RENDER_KEYS
        previous = campaign.default_render_params or {}
        incoming = body.default_render_params
        if incoming.get(KEY) != previous.get(KEY) or (previous.get(KEY) and any(incoming.get(k) != previous.get(k) for k in RENDER_KEYS)):
            raise HTTPException(409, detail="Usá Estilo y fondos para cambiar la configuración creativa")
    if body.name is not None:
        campaign.name = body.name.strip()
    if body.default_render_params is not None:
        campaign.default_render_params = body.default_render_params
    if body.destination_portal is not None:
        if campaign.destination_portal and campaign.destination_portal != body.destination_portal:
            raise HTTPException(status_code=409, detail="Campaign destination cannot change after it is set.")
        campaign.destination_portal = body.destination_portal
    if body.status is not None:
        if body.status not in CAMPAIGN_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid campaign status.")
        if campaign.status == "cancelled" and body.status != "cancelled":
            raise HTTPException(status_code=409, detail="Cancelled campaigns cannot be resumed.")
        campaign.status = body.status
        if body.status == "completed" and campaign.completed_at is None:
            campaign.completed_at = _now()
    campaign.updated_at = _now()
    db.commit()
    if campaign.status == "active":
        ensure_campaign_reconciler_scheduled()
    return _summary(db, campaign)


@router.get("/campaigns/{campaign_id}/items")
def list_campaign_items(
    campaign_id: str,
    phase: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_scope_or_grant(current_user)
    _campaign_or_404(db, campaign_id, current_user)
    rows = _campaign_rows(db, campaign_id)
    from reviewer_campaign_product import campaign_payload
    reviewer_summary, reviewer_rows = campaign_payload(db, campaign_id, rows)
    serialized = []
    for item, job in rows:
        item_phase = _phase(item.upload_state, job.status if job else None, item.metadata_error)
        if phase and item_phase != phase:
            continue
        serialized.append({
            "id": item.id,
            "ordinal": item.ordinal,
            "filename": item.filename,
            "title": item.title,
            "artist": item.artist,
            "technical_code": item.technical_code,
            "size_bytes": item.size_bytes,
            "duration_seconds": item.duration_seconds,
            "sha256": item.sha256,
            "metadata_error": item.metadata_error,
            "upload_state": item.upload_state,
            "upload_error": item.upload_error,
            "phase": item_phase,
            "job_id": job.job_id if job else None,
            "job_status": job.status if job else None,
            "reviewer_campaign_status": reviewer_rows.get(job.job_id) if job else None,
            "render_overrides": _public_render_overrides(item),
            "source_reference": _source_reference_payload(
                item, job, include_text=False,
            ),
        })
    total = len(serialized)
    start = (page - 1) * limit
    return {
        "items": serialized[start:start + limit],
        "reviewer_campaign_status": reviewer_summary,
        "page": page,
        "limit": limit,
        "total": total,
        "pages": max(1, math.ceil(total / limit)),
    }


@router.patch("/campaigns/{campaign_id}/items/{item_id}")
def patch_campaign_item(
    campaign_id: str,
    item_id: str,
    body: ItemPatch,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_scope_or_grant(current_user)
    campaign = _campaign_or_404(db, campaign_id, current_user)
    _require_manager(campaign, current_user)
    db.query(BatchCampaign).filter_by(id=campaign_id).with_for_update().one()
    item = db.query(BatchCampaignItem).filter(
        BatchCampaignItem.id == item_id,
        BatchCampaignItem.campaign_id == campaign.id,
    ).first()
    if item is None:
        raise HTTPException(status_code=404, detail="Campaign item not found.")
    for attr in ("title", "artist", "technical_code"):
        value = getattr(body, attr)
        if value is not None:
            normalized = value.strip() or None
            if attr == "technical_code" and normalized:
                normalized = normalized.upper()
            setattr(item, attr, normalized)
    if (body.title is not None or body.artist is not None) and item.artist and item.title:
        canonical = umg_metadata.normalize_for_db(db, item.artist, item.title)
        item.artist, item.title = canonical.artist, canonical.title
    if body.render_overrides is not None:
        if "creative_assignment" in (item.render_overrides or {}) or "creative_assignment" in body.render_overrides:
            raise HTTPException(409, detail="Usá Estilo y fondos para cambiar una asignación registrada")
        public_overrides = dict(body.render_overrides)
        if _SOURCE_REFERENCE_KEY in public_overrides:
            raise HTTPException(
                status_code=422,
                detail={"code": "source_reference_requires_manifest_contract"},
            )
        stored_reference = _stored_source_reference(item)
        if stored_reference is not None:
            public_overrides[_SOURCE_REFERENCE_KEY] = stored_reference
        item.render_overrides = public_overrides
    if item.size_bytes <= 0 or item.size_bytes > MAX_AUDIO_BYTES:
        item.metadata_error = "invalid_size"
    elif item.duration_seconds is not None and (
        item.duration_seconds <= 0 or item.duration_seconds > MAX_AUDIO_DURATION
    ):
        item.metadata_error = "invalid_duration"
    else:
        item.metadata_error = None if item.title and item.artist and item.technical_code else "missing_metadata"
    item.updated_at = _now()
    db.commit()
    return {"ok": True, "metadata_error": item.metadata_error}


class DiscardRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


@router.post("/campaigns/{campaign_id}/items/{item_id}/discard")
def discard_campaign_item(
    campaign_id: str, item_id: str, body: DiscardRequest,
    current_user: dict = Depends(get_current_user), db: Session = Depends(get_db),
):
    return _set_item_discard(db, campaign_id, item_id, current_user, body.reason.strip())


@router.post("/campaigns/{campaign_id}/items/{item_id}/restore")
def restore_campaign_item(
    campaign_id: str, item_id: str,
    current_user: dict = Depends(get_current_user), db: Session = Depends(get_db),
):
    return _set_item_discard(db, campaign_id, item_id, current_user, None)


def _set_item_discard(db, campaign_id, item_id, user, reason):
    _require_scope_or_grant(user)
    campaign = _campaign_or_404(db, campaign_id, user)
    if user.get("role") != "admin" and campaign.tenant_id != user["tenant_id"]:
        raise HTTPException(status_code=403, detail="Reviewers cannot discard campaign items.")
    job = db.query(Job).filter(
        Job.campaign_id == campaign.id, Job.campaign_item_id == item_id,
        Job.tenant_id == campaign.tenant_id,
    ).with_for_update().first()
    item = db.query(BatchCampaignItem).filter(
        BatchCampaignItem.id == item_id, BatchCampaignItem.campaign_id == campaign.id,
    ).with_for_update().first()
    if not item or not job:
        raise HTTPException(404, "La canción todavía no está disponible para descartar.")
    record = dict(item.discard_record or {})
    if reason is not None:
        if len(reason) < 3:
            raise HTTPException(422, "Indicá el motivo del descarte.")
        if job.status == "discarded":
            return {"ok": True, "discard": record, "deduplicated": True}
        if job.status not in _DISCARDABLE:
            raise HTTPException(409, "Solo se pueden descartar canciones pendientes de revisión o fallidas.")
        document = db.query(EditorDocument).filter(EditorDocument.job_id == job.job_id).with_for_update().first()
        if document and document.lock_user_id not in {None, user["id"]} and _aware(document.lock_expires_at) and _aware(document.lock_expires_at) > _now():
            raise HTTPException(409, "Otra persona está revisando esta canción. Esperá a que termine.")
        actor = db.query(User).filter(User.id == user["id"]).first()
        record = {"reason": reason, "at": _now().isoformat(), "by": user["id"],
                  "by_name": (actor.full_name or actor.username or actor.email) if actor else str(user["id"]),
                  "previous_status": job.status, "title": item.title or item.filename,
                  "artist": item.artist, "job_id": job.job_id}
        job.status = "discarded"
        if document:
            document.lock_user_id = None
            document.lock_session_id = None
            document.lock_expires_at = None
        action = "batch.song_discarded"
    else:
        if job.status != "discarded":
            raise HTTPException(409, "La canción no está descartada.")
        previous = record.get("previous_status")
        if previous not in _DISCARDABLE:
            raise HTTPException(409, "No se pudo determinar el estado anterior de la canción.")
        job.status = previous
        record.update(restored_at=_now().isoformat(), restored_by=user["id"])
        action = "batch.song_restored"
    item.discard_record = record
    db.add(AuditLog(user_id=user["id"], action=action, detail={
        "campaign_id": campaign.id, "item_id": item.id, **record,
    }))
    db.commit()
    return {"ok": True, "status": job.status, "discard": record}


@router.post("/campaigns/{campaign_id}/upload-session")
def create_upload_session(
    campaign_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_scope_or_grant(current_user)
    campaign = _campaign_or_404(db, campaign_id, current_user)
    _require_manager(campaign, current_user)
    # 48 bits, short enough to type but impractical to brute-force during
    # the ten-minute exchange window. The account JWT never leaves the tab.
    code = secrets.token_hex(6).upper()
    session = BatchUploadSession(
        id=str(uuid.uuid4()),
        campaign_id=campaign.id,
        tenant_id=campaign.tenant_id,
        created_by=current_user["id"],
        code_hash=_hash_secret(code),
        code_expires_at=_now() + timedelta(minutes=PAIR_TTL_MINUTES),
        created_at=_now(),
    )
    db.add(session)
    db.commit()
    return {
        "campaign_id": campaign.id,
        "pairing_code": code,
        "expires_in": PAIR_TTL_MINUTES * 60,
    }


@router.post("/upload-sessions/exchange")
def exchange_upload_session(body: PairExchange, db: Session = Depends(get_db)):
    now = _now()
    session = db.query(BatchUploadSession).filter(
        BatchUploadSession.campaign_id == body.campaign_id,
        BatchUploadSession.code_hash == _hash_secret(body.code.strip().upper()),
    ).with_for_update().first()
    if (
        session is None
        or session.revoked_at is not None
        or _aware(session.code_expires_at) <= now
        or session.claimed_at is not None
    ):
        raise HTTPException(status_code=401, detail="Pairing code is invalid or expired.")
    token = secrets.token_urlsafe(32)
    session.token_hash = _hash_secret(token)
    session.token_expires_at = now + timedelta(hours=UPLOAD_TOKEN_HOURS)
    session.claimed_at = now
    db.commit()
    return {"upload_token": token, "expires_in": UPLOAD_TOKEN_HOURS * 3600}


def _upload_session_or_401(
    db: Session,
    token: str | None,
    campaign_id: str | None = None,
) -> BatchUploadSession:
    if not token:
        raise HTTPException(status_code=401, detail="Missing batch upload token.")
    session = db.query(BatchUploadSession).filter(
        BatchUploadSession.token_hash == _hash_secret(token),
    ).first()
    if (
        session is None
        or session.revoked_at is not None
        or not session.token_expires_at
        or _aware(session.token_expires_at) <= _now()
        or (campaign_id and session.campaign_id != campaign_id)
    ):
        raise HTTPException(status_code=401, detail="Batch upload token is invalid or expired.")
    return session


@router.get("/upload-sessions/me")
def inspect_upload_session(
    x_batch_upload_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    """Read-only runner preflight and forced-expiry recovery target."""
    session = _upload_session_or_401(db, x_batch_upload_token)
    return {
        "campaign_id": session.campaign_id,
        "tenant_id": session.tenant_id,
        "expires_at": _aware(session.token_expires_at).isoformat(),
        "renewable": True,
    }


@router.post("/campaigns/{campaign_id}/manifest")
def register_manifest(
    campaign_id: str,
    body: ManifestRequest,
    x_batch_upload_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    session = _upload_session_or_401(db, x_batch_upload_token, campaign_id)
    campaign = db.query(BatchCampaign).filter(BatchCampaign.id == campaign_id).first()
    if campaign is None or campaign.status == "cancelled":
        raise HTTPException(status_code=409, detail="Campaign is unavailable.")
    validated_references = [
        _validated_source_reference(item) for item in body.items
    ]
    existing_count = db.query(func.count(BatchCampaignItem.id)).filter(
        BatchCampaignItem.campaign_id == campaign_id,
    ).scalar() or 0
    existing_by_sha = {
        row.sha256: row for row in db.query(BatchCampaignItem).filter(
            BatchCampaignItem.campaign_id == campaign_id,
            BatchCampaignItem.sha256.in_([item.sha256.lower() for item in body.items]),
        ).all()
    }
    incoming_codes = {
        (item.technical_code or "").strip().upper()
        for item in body.items if (item.technical_code or "").strip()
    }
    existing_by_code = {
        row.technical_code: row for row in db.query(BatchCampaignItem).filter(
            BatchCampaignItem.campaign_id == campaign_id,
            BatchCampaignItem.technical_code.in_(incoming_codes),
        ).all()
    } if incoming_codes else {}
    seen_hashes = set(existing_by_sha)
    seen_codes = set(existing_by_code)
    new_count = 0
    for item in body.items:
        digest = item.sha256.lower()
        code = (item.technical_code or "").strip().upper()
        if digest not in seen_hashes and (not code or code not in seen_codes):
            new_count += 1
            seen_hashes.add(digest)
            if code:
                seen_codes.add(code)
    if existing_count + new_count > ITEM_LIMIT:
        raise HTTPException(status_code=413, detail=f"Campaign limit is {ITEM_LIMIT} items.")
    results = []
    next_ordinal = int(existing_count)
    for incoming, source_reference in zip(body.items, validated_references):
        digest = incoming.sha256.lower()
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise HTTPException(status_code=400, detail=f"Invalid SHA-256 for {incoming.filename}.")
        code = (incoming.technical_code or "").strip().upper() or None
        sha_row = existing_by_sha.get(digest)
        code_row = existing_by_code.get(code) if code else None
        row = sha_row or code_row
        duplicate = row is not None
        duplicate_reason = "sha256" if sha_row is not None else (
            "technical_code" if code_row is not None else None
        )
        if row is None:
            next_ordinal += 1
            title = (incoming.title or "").strip() or None
            artist = (incoming.artist or "").strip() or None
            if artist and title:
                # Nombre como lo pide UMG desde el registro: es lo que ve el
                # operador, lo que dibuja la tarjeta y lo que llega al portal.
                canonical = umg_metadata.normalize_for_db(db, artist, title)
                artist, title = canonical.artist, canonical.title
            metadata_error = incoming.metadata_error
            if incoming.size_bytes > MAX_AUDIO_BYTES:
                metadata_error = "invalid_size"
            elif incoming.duration_seconds is not None and (
                incoming.duration_seconds <= 0
                or incoming.duration_seconds > MAX_AUDIO_DURATION
            ):
                metadata_error = "invalid_duration"
            if not title or not artist or not code:
                metadata_error = metadata_error or "missing_metadata"
            row = BatchCampaignItem(
                id=str(uuid.uuid4()),
                campaign_id=campaign.id,
                tenant_id=session.tenant_id,
                ordinal=next_ordinal,
                filename=incoming.filename,
                title=title,
                artist=artist,
                technical_code=code,
                size_bytes=incoming.size_bytes,
                duration_seconds=incoming.duration_seconds,
                sha256=digest,
                metadata_error=metadata_error,
                upload_state="registered",
                render_overrides=(
                    {_SOURCE_REFERENCE_KEY: source_reference}
                    if source_reference is not None else {}
                ),
                created_at=_now(),
                updated_at=_now(),
            )
            db.add(row)
            db.flush()
            existing_by_sha[digest] = row
            if code:
                existing_by_code[code] = row
        elif source_reference is not None:
            if row.sha256 != digest:
                raise HTTPException(status_code=409, detail={"code": "source_reference_existing_audio_mismatch"})
            stored_reference = _stored_source_reference(row)
            if stored_reference is None:
                linked_job = db.query(Job.id).filter(
                    Job.campaign_item_id == row.id,
                ).first()
                if linked_job is not None:
                    raise HTTPException(
                        status_code=409,
                        detail={"code": "source_reference_already_processing"},
                    )
                overrides = dict(row.render_overrides or {})
                overrides[_SOURCE_REFERENCE_KEY] = source_reference
                row.render_overrides = overrides
                row.updated_at = _now()
            elif stored_reference != source_reference:
                raise HTTPException(
                    status_code=409,
                    detail={"code": "source_reference_conflict"},
                )
        results.append({
            "client_id": incoming.client_id,
            "item_id": row.id,
            "state": row.upload_state,
            "duplicate": duplicate,
            "duplicate_reason": duplicate_reason,
        })
    campaign.expected_count = max(campaign.expected_count or 0, existing_count + new_count)
    campaign.updated_at = _now()
    db.commit()
    return {"items": results, "registered_count": existing_count + new_count}


def _campaign_object_key(item: BatchCampaignItem) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", item.filename).strip("._") or "audio.wav"
    return f"campaign-inputs/{item.tenant_id}/{item.campaign_id}/{item.id}/{safe}"


@router.post("/uploads/{item_id}/ticket")
def campaign_upload_ticket(
    item_id: str,
    x_batch_upload_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    session = _upload_session_or_401(db, x_batch_upload_token)
    item = db.query(BatchCampaignItem).filter(
        BatchCampaignItem.id == item_id,
        BatchCampaignItem.campaign_id == session.campaign_id,
        BatchCampaignItem.tenant_id == session.tenant_id,
    ).with_for_update().first()
    if item is None:
        raise HTTPException(status_code=404, detail="Campaign item not found.")
    if item.metadata_error in {"invalid_size", "invalid_duration"}:
        raise HTTPException(status_code=422, detail=item.metadata_error)
    if item.upload_state == "uploaded":
        return {"complete": True, "key": item.upload_key}
    key = item.upload_key or _campaign_object_key(item)
    content_type = "audio/wav" if item.filename.lower().endswith(".wav") else "audio/mpeg"
    item.upload_key = key
    item.upload_state = "uploading"
    item.upload_attempts = int(item.upload_attempts or 0) + 1
    item.upload_error = None
    use_multipart = item.size_bytes >= MULTIPART_THRESHOLD
    response: dict[str, Any] = {
        "complete": False,
        "use_multipart": use_multipart,
        "part_size": PART_SIZE,
        "key": key,
        "content_type": content_type,
    }
    if use_multipart:
        upload_id = item.multipart_upload_id
        uploaded_parts = None
        if upload_id:
            uploaded_parts = storage.multipart_list_parts(key, upload_id)
            if uploaded_parts is None:
                storage.multipart_abort(key, upload_id)
                upload_id = None
                item.multipart_upload_id = None
        if not upload_id:
            started = storage.multipart_init_object_key(key, content_type=content_type)
            if not started:
                raise HTTPException(status_code=503, detail="Could not start multipart upload.")
            upload_id = started["upload_id"]
            item.multipart_upload_id = upload_id
            uploaded_parts = []
        count = math.ceil(item.size_bytes / PART_SIZE)
        response["upload_id"] = upload_id
        response["uploaded_parts"] = uploaded_parts
        response["parts"] = [
            {
                "part_number": number,
                "url": storage.multipart_presign_part(
                    key, upload_id, number, expiry_seconds=3600,
                ),
            }
            for number in range(1, count + 1)
        ]
    else:
        signed = storage.presign_put_object_key(
            key, content_type=content_type, expiry_seconds=900,
        )
        if not signed:
            raise HTTPException(status_code=503, detail="Could not sign upload URL.")
        response["upload_url"] = signed["url"]
    db.commit()
    return response


@router.post("/uploads/{item_id}/complete")
def campaign_upload_complete(
    item_id: str,
    body: UploadComplete,
    x_batch_upload_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    session = _upload_session_or_401(db, x_batch_upload_token)
    item = db.query(BatchCampaignItem).filter(
        BatchCampaignItem.id == item_id,
        BatchCampaignItem.campaign_id == session.campaign_id,
        BatchCampaignItem.tenant_id == session.tenant_id,
    ).with_for_update().first()
    if item is None:
        raise HTTPException(status_code=404, detail="Campaign item not found.")
    if item.upload_state == "uploaded":
        return {"ok": True, "deduplicated": True}
    if not item.upload_key:
        raise HTTPException(status_code=409, detail="Upload ticket was not created.")
    if item.multipart_upload_id:
        normalized = []
        for part in body.parts:
            number = int(part.get("part_number") or part.get("PartNumber") or 0)
            etag = str(part.get("etag") or part.get("ETag") or "").strip('"')
            if number < 1 or not etag:
                raise HTTPException(status_code=400, detail="Invalid multipart completion payload.")
            normalized.append({"PartNumber": number, "ETag": etag})
        if not normalized:
            raise HTTPException(status_code=400, detail="Multipart completion requires parts.")
        storage.multipart_complete(item.upload_key, item.multipart_upload_id, normalized)
    real_size = storage.head_object_size(item.upload_key)
    if real_size is None or int(real_size) != int(item.size_bytes):
        item.upload_state = "error"
        item.upload_error = "uploaded_size_mismatch"
        db.commit()
        raise HTTPException(status_code=409, detail="Uploaded file size does not match manifest.")
    item.upload_state = "uploaded"
    item.multipart_upload_id = None
    item.upload_error = None
    item.uploaded_at = _now()
    item.updated_at = _now()
    db.commit()
    ensure_campaign_reconciler_scheduled()
    return {"ok": True, "size_bytes": real_size}


@router.post("/campaigns/{campaign_id}/next")
def claim_next_review(
    campaign_id: str,
    skip_job_id: str | None = Query(default=None, min_length=12, max_length=12),
    x_editor_session: str | None = Header(default=None),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
    search: str | None = None,
    version: str | None = None,
    artist: str | None = None,
    reviewed_by: str | None = None,
):
    _require_scope_or_grant(current_user)
    campaign = _campaign_or_404(db, campaign_id, current_user)
    if campaign.status != "active":
        raise HTTPException(status_code=409, detail="Campaign is not reviewable.")
    session_id = (x_editor_session or "").strip()
    if not _SAFE_SESSION_RE.fullmatch(session_id):
        raise HTTPException(status_code=400, detail="A valid editor session is required.")
    now = _now()
    existing = db.query(Job, EditorDocument).join(
        EditorDocument, EditorDocument.job_id == Job.job_id,
    ).filter(
        Job.campaign_id == campaign.id,
        Job.tenant_id == campaign.tenant_id,
        Job.status.in_(("transcribed_pending", "transcribed")),
        EditorDocument.lock_user_id == current_user["id"],
        EditorDocument.lock_session_id == session_id,
        EditorDocument.lock_expires_at > now,
        *([Job.job_id != skip_job_id] if skip_job_id else []),
    ).first()
    if existing:
        job, _ = existing
        item = db.query(BatchCampaignItem).filter(BatchCampaignItem.id == job.campaign_item_id).first()
        live = bool(item and ("live" in f"{item.title or ''} {item.filename or ''}".lower() or "en vivo" in f"{item.title or ''} {item.filename or ''}".lower()))
        from campaign_review_history import saved_review_history
        history = saved_review_history(db, [job.job_id]) if reviewed_by == "me" else {}
        if item and matches_song(search, item, job) and matches_search(artist, item.artist, job.artist) and (
            version not in {"studio", "live"} or live == (version == "live")
        ) and (reviewed_by != "me" or history.get(job.job_id, {}).get("user_id") == current_user["id"]):
            return {"job_id": job.job_id, "deduplicated": True}

    candidate_pairs = db.query(Job, BatchCampaignItem).join(
        BatchCampaignItem, BatchCampaignItem.id == Job.campaign_item_id,
    ).outerjoin(EditorDocument, EditorDocument.job_id == Job.job_id).filter(
        Job.campaign_id == campaign.id,
        Job.tenant_id == campaign.tenant_id,
        Job.status.in_(("transcribed_pending", "transcribed")),
        *([Job.job_id != skip_job_id] if skip_job_id else []),
        or_(
            EditorDocument.job_id.is_(None),
            EditorDocument.lock_expires_at.is_(None),
            EditorDocument.lock_expires_at <= now,
        ),
    ).all()
    candidate_pairs = [pair for pair in candidate_pairs
                       if matches_song(search, pair[1], pair[0])
                       and matches_search(artist, pair[1].artist, pair[0].artist)]
    if version in {"studio", "live"}:
        candidate_pairs = [
            pair for pair in candidate_pairs
            if ("live" in f"{pair[1].title or ''} {pair[1].filename or ''}".lower()
                or "en vivo" in f"{pair[1].title or ''} {pair[1].filename or ''}".lower()) == (version == "live")
        ]
    if reviewed_by == "me":
        from campaign_review_history import saved_review_history
        history = saved_review_history(db, [job.job_id for job, _ in candidate_pairs])
        candidate_pairs = [pair for pair in candidate_pairs if history.get(pair[0].job_id, {}).get("user_id") == current_user["id"]]
    verdicts = _latest_semaforo_verdicts(
        db, [job.job_id for job, _item in candidate_pairs],
    )
    active_minutes = _review_minutes_by_job(
        db, [job.job_id for job, _item in candidate_pairs],
    )
    candidate_pairs.sort(
        key=lambda pair: _pair_review_effort_key(pair, active_minutes),
    )
    if not candidate_pairs:
        return {"job_id": None, "empty": True}
    from editor import acquire_lock, get_or_create_document
    for job, item in candidate_pairs:
        document = get_or_create_document(
            db, job.job_id, job.tenant_id, job.segments_json or [],
        )
        lock = acquire_lock(db, document, current_user["id"], session_id=session_id)
        if lock.get("acquired"):
            db.commit()
            return {
                "job_id": job.job_id,
                "open_path": f"/review/{job.job_id}",
                "default_render_params": campaign.default_render_params or {},
                "render_overrides": _public_render_overrides(item),
            }
    db.rollback()
    return {"job_id": None, "empty": True}


def _review_line_ids(segments: list[dict[str, Any]]) -> list[str]:
    def identity_text(value):
        if isinstance(value, str):
            # Exactly the ECMAScript whitespace set used by reviewLineIds.
            return value.strip(" \t\n\v\f\r\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff")
        if (isinstance(value, (int, float)) and not isinstance(value, bool)
                and abs(value) <= 2**53 - 1 and math.isfinite(value) and value == int(value)):
            return str(int(value))
        return ""

    # Match frontend reviewLineIds: identities attest occurrences in this
    # exact revision, not a repair of stored segment metadata. Old split/copy
    # operations can leave repeated IDs; reserve all literal IDs before
    # allocating positional keys so even literal index:N/#suffix IDs are safe.
    candidates = [identity_text(segment.get("segment_id"))
                  or identity_text(segment.get("id")) or f"index:{index}"
                  for index, segment in enumerate(segments)]
    counts = Counter(candidates)
    reserved = set(candidates)
    line_ids: list[str] = []
    for index, value in enumerate(candidates):
        if counts[value] > 1:
            base = value = f"index:{index}"
            suffix = 1
            while value in reserved or value in line_ids:
                value = f"{base}#{suffix}"
                suffix += 1
        if value in line_ids:
            raise HTTPException(
                status_code=409,
                detail={"code": "review_line_identity_missing"},
            )
        line_ids.append(value)
    if not line_ids:
        raise HTTPException(status_code=409, detail={"code": "review_has_no_lines"})
    return line_ids


def require_prebackground_approval(job: Job) -> dict[str, Any]:
    """Fail closed unless the exact audio/editor revision was human-approved."""
    quality = dict(job.transcription_quality or {})
    hypothesis = quality.get("reference_hypothesis")
    from reference_hypothesis import validate_binding
    reference_ok, reference_reason = validate_binding(
        hypothesis,
        audio_sha256=str(job.input_audio_sha256 or ""),
        audio_revision=int(job.audio_revision or 0),
    )
    if not reference_ok:
        raise HTTPException(
            status_code=409,
            detail={"code": reference_reason, "stage": "lyrics_and_timing"},
        )
    approval = quality.get("pre_background_approval")
    if not isinstance(approval, dict):
        raise HTTPException(
            status_code=409,
            detail={"code": "lyrics_and_timing_approval_missing"},
        )
    from transcription_quality import segments_hash
    expected_hash = segments_hash(job.segments_json or [])
    if (
        int(approval.get("audio_revision") if approval.get("audio_revision") is not None else -1) != int(job.audio_revision or 0)
        or str(approval.get("audio_sha256") or "") != str(job.input_audio_sha256 or "")
        or int(approval.get("editor_revision") if approval.get("editor_revision") is not None else -1) != int(job.segments_revision or 0)
        or str(approval.get("segments_sha256") or "") != expected_hash
        or approval.get("lyrics_confirmed") is not True
        or approval.get("timings_confirmed") is not True
        or approval.get("heard_against_audio") is not True
    ):
        raise HTTPException(
            status_code=409,
            detail={"code": "lyrics_and_timing_approval_stale"},
        )
    return approval


@router.post("/campaigns/{campaign_id}/jobs/{job_id}/approve-lyrics")
def approve_campaign_lyrics(
    campaign_id: str,
    job_id: str,
    body: LyricsApprovalRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Bind one explicit song-level approval to the exact editor snapshot."""
    _require_scope_or_grant(current_user)
    campaign = _campaign_or_404(db, campaign_id, current_user)
    job = db.query(Job).filter(
        Job.job_id == job_id,
        Job.campaign_id == campaign.id,
        # `_campaign_or_404` already enforces tenant isolation for ordinary
        # reviewers and deliberately lets platform admins open a campaign
        # across tenants. Re-applying the actor's tenant here made that admin
        # access read-only by accident: editor/autosave worked, but approval
        # returned a misleading 404. Bind the job to the campaign tenant.
        Job.tenant_id == campaign.tenant_id,
    ).with_for_update().first()
    if job is None:
        raise HTTPException(status_code=404, detail="Campaign job not found.")
    if not _allows_song_review(campaign, job):
        raise HTTPException(status_code=409, detail="Campaign is not reviewable.")
    if not (
        body.lyrics_confirmed
        and body.timings_confirmed
        and body.heard_against_audio
    ):
        raise HTTPException(
            status_code=422,
            detail={"code": "complete_human_review_required"},
        )
    quality = dict(job.transcription_quality or {})
    existing = quality.get("pre_background_approval") or {}
    post_render_statuses = _POST_RENDER_REVIEW
    preserves_rendered_status = job.status in post_render_statuses
    if job.status == "lyrics_approved" or preserves_rendered_status:
        try:
            require_prebackground_approval(job)
        except HTTPException:
            pass
        else:
            if int(existing.get("editor_revision") if existing.get("editor_revision") is not None else -1) == body.editor_revision:
                return {
                    "job_id": job_id, "status": job.status,
                    "approved_version_id": existing.get("editor_version_id"),
                    "deduplicated": True,
                }
    if job.status not in {"transcribed_pending", "transcribed", *post_render_statuses}:
        raise HTTPException(
            status_code=409,
            detail={"code": "job_not_awaiting_lyrics_review", "status": job.status},
        )
    # A historical quality-replay race could replace transcription_quality
    # after the worker attached the durable reference. The immutable private
    # machine snapshot still owns the original full-audio hypothesis. Recover
    # only from that validated, audio-bound source; never from edited lyrics or
    # an external catalogue. The repair commits atomically with the approval.
    if not quality.get("reference_hypothesis"):
        document_for_recovery = db.query(EditorDocument).filter(
            EditorDocument.job_id == job.job_id,
            EditorDocument.tenant_id == job.tenant_id,
        ).with_for_update().first()
        recovered_reference = None
        recovery_reason = "reference_recovery_machine_evidence_missing"
        recovery_source = "editor_document.machine_evidence"
        recovery_source_job_id = job.job_id
        if document_for_recovery is not None:
            from reference_hypothesis import recover_from_machine_evidence
            recovered_reference, recovery_reason = recover_from_machine_evidence(
                document_for_recovery.machine_evidence,
                original_segments=list(document_for_recovery.original_segments or []),
                audio_sha256=str(job.input_audio_sha256 or ""),
                audio_revision=int(job.audio_revision or 0),
            )
            # Historical variants have no machine snapshot of their own. A
            # post-render human approval may reuse the parent's immutable
            # full-audio evidence only for the exact same tenant/audio/revision.
            # Never replace invalid child evidence or inherit edited lyrics,
            # a parent's human approval, or its mutable quality reference.
            if (
                recovered_reference is None
                and job.parent_job_id
                and preserves_rendered_status
                and not job.machine_snapshot_required
                and document_for_recovery.machine_evidence is None
            ):
                parent = db.query(Job).filter(
                    Job.job_id == job.parent_job_id,
                    Job.job_id != job.job_id,
                    Job.tenant_id == job.tenant_id,
                    Job.input_audio_sha256 == job.input_audio_sha256,
                    Job.audio_revision == job.audio_revision,
                ).first()
                parent_document = (
                    db.query(EditorDocument).filter(
                        EditorDocument.job_id == parent.job_id,
                        EditorDocument.tenant_id == job.tenant_id,
                    ).first() if parent is not None else None
                )
                if parent_document is not None:
                    recovered_reference, recovery_reason = recover_from_machine_evidence(
                        parent_document.machine_evidence,
                        original_segments=list(parent_document.original_segments or []),
                        audio_sha256=str(job.input_audio_sha256 or ""),
                        audio_revision=int(job.audio_revision or 0),
                    )
                    recovery_source = "parent_editor_document.machine_evidence"
                    recovery_source_job_id = parent.job_id
        if recovered_reference is not None:
            quality["reference_hypothesis"] = recovered_reference
            quality.pop("reference_hypothesis_unavailable", None)
            quality.pop("manual_full_review_required", None)
            job.transcription_quality = quality
            db.add(AuditLog(
                user_id=current_user["id"],
                action="batch.reference_hypothesis_recovered",
                detail={
                    "campaign_id": campaign.id,
                    "job_id": job.job_id,
                    "audio_revision": int(job.audio_revision or 0),
                    "segments_revision": int(job.segments_revision or 0),
                    "reference_sha256": recovered_reference["reference_sha256"],
                    "source": recovery_source,
                    "source_job_id": recovery_source_job_id,
                },
            ))
        elif (
            document_for_recovery is None
            or document_for_recovery.machine_evidence is None
        ):
            # No immutable evidence to recover. Bind the same unavailable
            # marker the transcription worker writes, to THIS sha/revision,
            # and let the human review every line. Do not enqueue generation
            # here: approval is about to attest the marker, and a late
            # hypothesis must not replace a review already in this request.
            from reference_hypothesis import autofill_unavailable_reference
            quality, wrote = autofill_unavailable_reference(
                quality,
                audio_sha256=str(job.input_audio_sha256 or ""),
                audio_revision=int(job.audio_revision or 0),
            )
            if wrote:
                job.transcription_quality = quality
                db.add(AuditLog(
                    user_id=current_user["id"],
                    action="batch.reference_hypothesis_autofilled_unavailable",
                    detail={
                        "campaign_id": campaign.id,
                        "job_id": job.job_id,
                        "audio_sha256": str(job.input_audio_sha256 or ""),
                        "audio_revision": int(job.audio_revision or 0),
                        "segments_revision": int(job.segments_revision or 0),
                        "reference_sha256": quality["reference_hypothesis"]["reference_sha256"],
                        "manual_full_review_required": True,
                        "source": "build_unavailable",
                    },
                ))
            else:
                logger.warning(
                    "Batch reference autofill refused job=%s reason=%s",
                    job.job_id, recovery_reason,
                )
        else:
            # Evidence exists but is not a recoverable full-audio hypothesis.
            # Leave it fail-closed; do not paint over a bad snapshot.
            logger.warning(
                "Batch reference recovery refused job=%s reason=%s",
                job.job_id, recovery_reason,
            )
    # Server-side language/discrepancy gate (same contract as /approve and the
    # reload serializers). Recomputed from persisted segments + reference so an
    # old client cannot approve output that diverges from its own audio-derived
    # reference — e.g. a chorus decoded in the wrong language. Released only by
    # an explicit, revision-scoped human resolution (POST
    # /jobs/{job_id}/language-resolution). Never rewrites the lyrics; the human
    # review checkboxes above are necessary but not sufficient when the text
    # does not match the reference.
    from language_review import review_payload as _language_review_payload
    from language_review import advisory as _language_staging_advisory
    _language_review = _language_review_payload(
        job.segments_json, job.transcription_quality, job.segments_revision,
    )
    if (
        _language_review["needs_language_review"]
        and not _language_review["language_review_resolved"]
        and not _language_staging_advisory()
    ):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "language_review_unresolved",
                "message": (
                    "La letra no coincide con el idioma/contenido de la "
                    "referencia. Revisá los versos marcados y confirmá el "
                    "idioma antes de aprobar."
                ),
                "language_review": {
                    "output_reference_divergence":
                        _language_review["output_reference_divergence"],
                    "output_reference_divergence_ratio":
                        _language_review["output_reference_divergence_ratio"],
                    "output_reference_unexplained_indices":
                        _language_review["output_reference_unexplained_indices"],
                    "language_conflict": _language_review["language_conflict"],
                    "detected_languages": _language_review["detected_languages"],
                    "reference_languages": _language_review["reference_languages"],
                    "segments_revision": int(job.segments_revision or 0),
                },
            },
        )
    require_prebackground_reference = quality.get("reference_hypothesis")
    from reference_hypothesis import validate_binding
    reference_ok, reference_reason = validate_binding(
        require_prebackground_reference,
        audio_sha256=str(job.input_audio_sha256 or ""),
        audio_revision=int(job.audio_revision or 0),
    )
    if not reference_ok:
        raise HTTPException(status_code=409, detail={"code": reference_reason})
    from editor import approve_document
    from lyric_review import LyricReviewPending, conflict_detail as lyric_review_conflict
    try:
        document, version = approve_document(
            db,
            job,
            current_user["id"],
            editor_revision=body.editor_revision,
            editor_version_id=body.editor_version_id,
        )
    except LookupError:
        raise HTTPException(status_code=409, detail="editor_version_not_found") from None
    except LyricReviewPending as exc:
        raise HTTPException(status_code=409, detail=lyric_review_conflict(exc)) from None
    except MachineSnapshotMissing:
        raise HTTPException(
            status_code=409,
            detail={"code": "machine_snapshot_missing"},
        ) from None
    except RuntimeError:
        raise HTTPException(status_code=409, detail="editor_revision_conflict") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    expected_ids = _review_line_ids(list(document.current_segments or []))
    submitted_ids = [str(value) for value in body.confirmed_line_ids]
    if submitted_ids != expected_ids:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "review_lines_incomplete_or_stale",
                "expected_count": len(expected_ids),
                "confirmed_count": len(submitted_ids),
            },
        )
    from transcription_quality import segments_hash
    approval = {
        "schema": "batch-pre-background-approval-v1",
        "review_scope": body.review_scope,
        "audio_sha256": str(job.input_audio_sha256 or ""),
        "audio_revision": int(job.audio_revision or 0),
        "editor_revision": int(document.revision or 0),
        "editor_version_id": version.id,
        "segments_sha256": segments_hash(list(document.current_segments or [])),
        "confirmed_line_count": len(expected_ids),
        "lyrics_confirmed": True,
        "timings_confirmed": True,
        "heard_against_audio": True,
        "reviewer_user_id": current_user["id"],
        "approved_at": _now().isoformat(),
    }
    reference = dict(quality["reference_hypothesis"])
    reference["review_status"] = "human_line_review_approved"
    reference["reviewed_editor_revision"] = int(document.revision or 0)
    quality["reference_hypothesis"] = reference
    quality["pre_background_approval"] = approval
    job.transcription_quality = quality
    # Before the first render, approval advances the campaign item to the
    # generation gate. During a post-render correction the video must remain
    # in its current review state until /edit atomically queues the new render;
    # otherwise a network failure between both requests makes the existing
    # video disappear from final review as a misleading `lyrics_approved` row.
    if not preserves_rendered_status:
        job.status = "lyrics_approved"
        job.current_step = "lyrics_and_timing_approved"
        job.progress = 100
    db.add(AuditLog(
        user_id=current_user["id"],
        action="batch.lyrics_and_timing_approved",
        detail={
            "campaign_id": campaign.id,
            "job_id": job_id,
            "audio_sha256": approval["audio_sha256"],
            "audio_revision": approval["audio_revision"],
            "editor_revision": approval["editor_revision"],
            "editor_version_id": approval["editor_version_id"],
            "segments_sha256": approval["segments_sha256"],
            "confirmed_line_count": approval["confirmed_line_count"],
            "post_render_reapproval": preserves_rendered_status,
            "preserved_status": job.status if preserves_rendered_status else None,
        },
    ))
    db.add(ProductEvent(
        tenant_id=str(job.tenant_id), user_id=current_user["id"],
        job_id=job_id, name="batch_lyrics_and_timing_approved",
        occurred_at=_now(), properties={
            "campaign_id": campaign.id,
            "editor_revision": approval["editor_revision"],
            "confirmed_line_count": approval["confirmed_line_count"],
        },
    ))
    # Commit the capture intent with approval. A Redis outage must not lose
    # the correction nor roll back a completed human review.
    from transactional_outbox import create_outbox_event, dispatch_outbox_event
    event = create_outbox_event(db, job_id=job_id, event_type='correction.enqueue',
        dedupe_key=f'campaign-correction:{job_id}:{version.id}',
        payload={'approved_version_id': version.id, 'approved_revision': document.revision,
                 'audio_sha256': approval['audio_sha256'], 'audio_revision': approval['audio_revision']})
    event_id, version_id = event.id, version.id
    db.commit()
    try:
        dispatch_outbox_event(event_id)
    except Exception as exc:
        # Approval is already committed; the durable outbox owns retries.
        import logging
        logging.getLogger(__name__).warning('Correction outbox delivery pending: %s', type(exc).__name__)
    return {
        "job_id": job_id, "status": job.status,
        "approved_version_id": version_id, "deduplicated": False,
    }


def _queue_state(stage: str, job: Job | None, document: EditorDocument | None) -> str:
    if job is None:
        return "pending"
    if job.status == "discarded":
        return "discarded"
    now = _now()
    locked = bool(
        document and document.lock_user_id
        and _aware(document.lock_expires_at)
        and _aware(document.lock_expires_at) > now
    )
    if stage == "lyrics":
        if job.status in _ACTIVE_TRANSCRIPTION or job.status in {"awaiting_upload"}:
            return "processing"
        if job.status in {"transcribed_pending", "transcribed"}:
            return "reviewing" if locked else "ready"
        if job.status in {"lyrics_approved", "queued", "processing", "rendering", "pending_review", "done"}:
            return "approved"
    else:
        if job.status in _ACTIVE_RENDER or job.status == "lyrics_approved":
            return "processing"
        if job.status == "pending_review":
            return "reviewing" if locked else "ready"
        if job.status == "done":
            return "exported" if job.video_url or job.s3_keys else "approved"
    return "failed" if job.status in _FAILURE else "pending"


def _review_reference_available(job: Job | None) -> tuple[bool, dict[str, Any]]:
    """Validate the bound reference without treating a missing one as bad text."""
    quality = dict(job.transcription_quality or {}) if job else {}
    reference = dict(quality.get("reference_hypothesis") or {})
    if not job or not reference:
        return False, reference
    from reference_hypothesis import validate_binding
    available, _reason = validate_binding(
        reference,
        audio_sha256=str(job.input_audio_sha256 or ""),
        audio_revision=int(job.audio_revision or 0),
    )
    return bool(
        available
        and reference.get("availability") != "unavailable"
        and reference.get("review_status") != "manual_full_review_required"
        and int(reference.get("line_count") or 0) > 0
    ), reference


def _timing_evidence(quality: dict[str, Any]) -> list[dict[str, Any]]:
    """Expose only safe, concrete windows; never turn a score into confidence."""
    result: list[dict[str, Any]] = []
    for index, window in enumerate(quality.get("unsafe_windows") or []):
        if not isinstance(window, dict):
            continue
        start = _number(window.get("start"), math.nan)
        end = _number(window.get("end"), math.nan)
        if not math.isfinite(start) or not math.isfinite(end) or end <= start:
            continue
        reasons = [
            str(reason).strip() for reason in (window.get("reasons") or [])
            if str(reason).strip()
        ]
        row: dict[str, Any] = {
            "id": str(window.get("id") or f"window-{index + 1}"),
            "start": round(start, 3),
            "end": round(end, 3),
            "reasons": list(dict.fromkeys(reasons)),
        }
        segment_indices = [
            int(value) for value in (window.get("segment_indices") or [])
            if isinstance(value, int) and value >= 0
        ]
        if segment_indices:
            row["segment_indices"] = segment_indices
        result.append(row)
    return result


def _review_inputs(item: BatchCampaignItem, job: Job | None) -> dict[str, Any]:
    quality = dict(job.transcription_quality or {}) if job else {}
    reference_available, reference = _review_reference_available(job)
    segments = list(job.segments_json or []) if job else []
    lyric_line_count = sum(
        1 for segment in segments
        if isinstance(segment, dict) and str(segment.get("text") or "").strip()
    )
    timing_windows = _timing_evidence(quality)
    raw_windows = [window for window in (quality.get("unsafe_windows") or []) if isinstance(window, dict)]
    return {
        "quality": quality,
        "reference": reference,
        "reference_available": reference_available,
        "metadata_review_required": bool(
            item.metadata_error
            and item.metadata_error not in {"invalid_size", "invalid_duration"}
        ),
        "lyric_line_count": lyric_line_count,
        "empty_transcription": bool(job and lyric_line_count == 0),
        "doubt_count": len(raw_windows),
        "timing_windows": timing_windows,
    }


def _review_minutes_by_job(
    db: Session,
    job_ids: list[str],
    *,
    since: datetime | None = None,
    activity_events=None,
) -> dict[str, float]:
    if not job_ids:
        return {}
    from campaign_review_history import review_activity
    events = review_activity(db, job_ids) if activity_events is None else activity_events
    if since is not None:
        events = [event for event in events
                  if event.created_at and _aware(event.created_at) >= _aware(since)]
    stamps: dict[tuple[str, int | None], list[datetime]] = {}
    for event in events:
        when = _aware(event.occurred_at or event.created_at)
        if when is not None:
            stamps.setdefault((str(event.job_id), event.user_id), []).append(when)
    seconds_by_job: dict[str, float] = {}
    for (job_id, _user_id), values in stamps.items():
        seconds = sum(
            gap for gap in (
                (right - left).total_seconds()
                for left, right in zip(values, values[1:])
            ) if 0 < gap <= 25.0
        )
        seconds_by_job[job_id] = seconds_by_job.get(job_id, 0.0) + (
            seconds if seconds > 0 else 15.0
        )
    return {
        job_id: round(seconds / 60.0, 2)
        for job_id, seconds in seconds_by_job.items()
    }


def _review_minutes_today(db: Session, job_ids: list[str], *, activity_events=None) -> dict[str, Any]:
    now = _now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    from campaign_review_history import review_activity
    events = review_activity(db, job_ids) if activity_events is None else activity_events
    telemetry_events = [event for event in events
                        if event.created_at and _aware(event.created_at) >= today]
    minutes_by_job = _review_minutes_by_job(
        db, job_ids, since=today, activity_events=telemetry_events,
    )
    minutes = list(minutes_by_job.values())
    session_keys = set()
    for event in telemetry_events:
        session_id = str(event.session_id or "").strip()
        session_keys.add((str(event.job_id), session_id or f"user:{event.user_id or 'unknown'}"))
    observed_jobs = {str(event.job_id) for event in telemetry_events}
    return {
        "average": round(sum(minutes) / len(minutes), 2) if minutes else None,
        "total": round(sum(minutes), 2),
        "songs": len(minutes),
        "source": "editor_activity_heartbeat_v1",
        "window_start": today.isoformat(),
        "window_end": now.isoformat(),
        "pause_gap_seconds": 25,
        "single_heartbeat_seconds": 15,
        "songs_with_telemetry": len(observed_jobs),
        "songs_without_telemetry": max(0, len(set(job_ids)) - len(observed_jobs)),
        "sessions_with_telemetry": len(session_keys),
        "sessions_without_telemetry": max(0, len(set(job_ids)) - len(session_keys)),
        "pause_treatment": "sólo intervalos entre latidos de 0<gap<=25s; pausas mayores quedan fuera; un único latido suma 15s; sin latidos no entra al promedio",
    }


_REFERENCE_LINK_KINDS = frozenset({
    "fan_site", "aggregator", "official_artist_site", "official_channel",
})


_REVIEW_REASON_LABELS = {
    "missing_reference": "Texto: referencia no disponible (no indica error de letra)",
    "empty_transcription": "Texto: no hay líneas transcritas",
    "metadata_review": "Operativo: metadata pendiente de revisión",
    "quality_manual_review": "Texto: revisión completa requerida",
    "quality_timing_review": "Timing: revisión completa requerida",
    "timing_windows_pending": "Timing: revisar intervalos localizados",
    "timing_general_review": "Timing: requiere revisión acústica general (sin intervalo localizado)",
    "timing_analysis_pending": "Timing: análisis acústico pendiente",
    "job_not_ready": "Operativo: el audio todavía no está listo",
}


def _review_reason(code: str, domain: str, *, count: int | None = None) -> dict[str, Any]:
    """Build a reviewer-facing reason without implying calibrated confidence."""
    reason = {
        "code": str(code),
        "domain": str(domain),
        "label": _REVIEW_REASON_LABELS.get(str(code), str(code)),
    }
    if count is not None:
        reason["count"] = int(count)
    return reason


def _review_classification(
    *,
    job: Job | None,
    quality: dict[str, Any],
    reference_available: bool,
    metadata_review_required: bool,
    empty_transcription: bool,
    doubt_count: int,
    timing_windows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return deterministic review work scopes, never a calibrated score.

    Text and timing are intentionally separate: a missing text reference does
    not certify a timing defect, and an acoustic doubt window does not imply a
    lyric error.  The labels describe the work a human should do, not model
    confidence or approval quality.
    """
    if job is None:
        reason = _review_reason("job_not_ready", "operational")
        return {
            "review_priority": "blocked",
            "review_priority_label": "Bloqueada: audio no listo",
            "review_priority_rank": 0,
            "review_reasons": [reason],
            "timing_evidence": [],
            "timing_localization": "none",
            "review_domains": {
                "text": {"status": "not_ready", "reasons": []},
                "timing": {"status": "not_ready", "reasons": []},
                "operational": {"status": "blocked", "reasons": [reason]},
            },
        }

    text_reasons: list[dict[str, Any]] = []
    timing_reasons: list[dict[str, Any]] = []
    operational_reasons: list[dict[str, Any]] = []
    if not reference_available:
        text_reasons.append(_review_reason("missing_reference", "text"))
    if empty_transcription:
        text_reasons.append(_review_reason("empty_transcription", "text"))
    if metadata_review_required:
        operational_reasons.append(_review_reason("metadata_review", "operational"))
    if quality.get("manual_full_review_required"):
        text_reasons.append(_review_reason("quality_manual_review", "text"))
        timing_reasons.append(_review_reason("quality_timing_review", "timing"))
    if doubt_count:
        if timing_windows:
            timing_reasons.append(_review_reason(
                "timing_windows_pending", "timing", count=len(timing_windows),
            ))
        else:
            timing_reasons.append(_review_reason(
                "timing_general_review", "timing", count=doubt_count,
            ))
    analysis_status = str(quality.get("analysis_status") or "").lower()
    if analysis_status not in {"complete", "completed", "succeeded", "pass"}:
        timing_reasons.append(_review_reason("timing_analysis_pending", "timing"))

    manual_full = bool(text_reasons or operational_reasons)
    timing_targeted = bool(timing_reasons)
    if manual_full:
        priority, priority_label, rank = "manual_full", "Revisión extensa", 2
    elif timing_targeted:
        priority, priority_label, rank = "timing_targeted", "Revisión focalizada", 1
    else:
        priority, priority_label, rank = "standard", "Revisión breve sugerida", 0
    return {
        "review_priority": priority,
        "review_priority_label": priority_label,
        "review_priority_rank": rank,
        "review_reasons": text_reasons + timing_reasons + operational_reasons,
        "timing_evidence": list(timing_windows or []),
        "timing_localization": "localized" if timing_windows else (
            "general" if timing_reasons else "none"
        ),
        "review_domains": {
            "text": {
                "status": "manual_full" if text_reasons else "standard",
                "reasons": text_reasons,
            },
            "timing": {
                "status": "targeted" if timing_targeted else "standard",
                "reasons": timing_reasons,
            },
            "operational": {
                "status": "manual" if operational_reasons else "clear",
                "reasons": operational_reasons,
            },
        },
    }


def _review_effort_key(
    classification: dict[str, Any],
    *,
    doubt_count: int,
    active_minutes: float | None,
    active_minutes_observed: bool,
    duration_seconds: float | None,
    ordinal: int,
) -> tuple[int, int, int, int, float, float, int]:
    """Stable lowest-work-first ordering, not a confidence score."""
    priority_rank = {"standard": 0, "timing_targeted": 1, "manual_full": 2, "blocked": 3}.get(
        classification.get("review_priority"), 3,
    )
    reason_count = len(classification.get("review_reasons") or [])
    localized_rank = 0 if classification.get("timing_localization") == "localized" else 1
    telemetry_rank = 0 if active_minutes_observed else 1
    observed_minutes = float(active_minutes or 0.0) if active_minutes_observed else float("inf")
    duration = _number(duration_seconds, float("inf"))
    return (
        priority_rank, reason_count, localized_rank, telemetry_rank,
        observed_minutes, duration, int(ordinal or 0),
    )


def _review_effort_band(priority: str) -> str:
    return {
        "standard": "breve_sugerida",
        "timing_targeted": "focalizada",
        "manual_full": "extensa",
        "blocked": "bloqueada",
    }.get(priority, "bloqueada")


def _pair_review_effort_key(
    pair: tuple[Job, BatchCampaignItem],
    active_minutes: dict[str, float],
) -> tuple[int, int, int, int, float, float, int]:
    job, item = pair
    evidence = _review_inputs(item, job)
    classification = _review_classification(
        job=job,
        quality=evidence["quality"],
        reference_available=evidence["reference_available"],
        metadata_review_required=evidence["metadata_review_required"],
        empty_transcription=evidence["empty_transcription"],
        doubt_count=evidence["doubt_count"],
        timing_windows=evidence["timing_windows"],
    )
    return _review_effort_key(
        classification,
        doubt_count=evidence["doubt_count"],
        active_minutes=active_minutes.get(job.job_id),
        active_minutes_observed=job.job_id in active_minutes,
        duration_seconds=item.duration_seconds,
        ordinal=item.ordinal,
    )


def _review_reference_links(overrides: dict[str, Any]) -> list[dict[str, str]]:
    """Expose inert reviewer pointers; never retrieve or process their text."""
    rows = overrides.get("review_reference_links") or []
    result: list[dict[str, str]] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        kind = str(row.get("kind") or "").strip().lower()
        url = str(row.get("url") or "").strip()
        parsed = urlparse(url)
        if kind in _REFERENCE_LINK_KINDS and parsed.scheme == "https" and parsed.netloc:
            result.append({"kind": kind, "url": url})
    return result[:10]


_REVIEW_JOB_COLUMNS = (
    Job.job_id, Job.campaign_id, Job.artist, Job.song_title, Job.status,
    Job.input_audio_sha256, Job.audio_revision, Job.segments_json,
    Job.approved_by, Job.approved_at, Job.video_url, Job.s3_keys,
)
_REVIEW_QUALITY_KEYS = (
    "reference_hypothesis", "unsafe_windows", "manual_full_review_required",
    "analysis_status", "catalog_reference", "reviewer_campaign_status",
)


def _review_queue_rows(db: Session, campaign_id: str):
    """Read-only queue projections; never load render params or quality traces.

    Segments are retained because line counting must preserve Python's exact
    handling of whitespace and historical malformed entries. Only the quality
    fields consumed by classification/reference/receipt code cross the wire.
    Use detached namespaces so partial quality data cannot overwrite a Job.
    """
    quality = [Job.transcription_quality[key].label("quality_" + key)
               for key in _REVIEW_QUALITY_KEYS]
    rows = db.execute(select(BatchCampaignItem, *_REVIEW_JOB_COLUMNS, *quality).outerjoin(
        Job, Job.campaign_item_id == BatchCampaignItem.id,
    ).where(BatchCampaignItem.campaign_id == campaign_id).order_by(
        BatchCampaignItem.ordinal.asc(),
    )).all()
    result = []
    for row in rows:
        item = row[0]
        job = None
        if row.job_id is not None:
            values = {column.key: getattr(row, column.key) for column in _REVIEW_JOB_COLUMNS}
            values["transcription_quality"] = {
                key: getattr(row, "quality_" + key) for key in _REVIEW_QUALITY_KEYS
                if getattr(row, "quality_" + key) is not None
            }
            job = SimpleNamespace(**values)
        result.append((item, job))
    return result


@router.get("/campaigns/{campaign_id}/review-queue")
def review_queue(
    campaign_id: str,
    stage: str = Query(default="lyrics", pattern="^(lyrics|final)$"),
    order: str = Query(default="effort", pattern="^(calendar|delivery|effort|learning)$"),
    scope: str = Query(default="pending", pattern="^(pending|approved|all|discarded|drafts)$"),
    state: str | None = None,
    version: str | None = Query(default=None, pattern="^(studio|live)$"),
    background_mode: str | None = None,
    artist: str | None = None,
    search: str | None = None,
    reviewed_by: str | None = Query(default=None, pattern="^(me|all)$"),
    audit_preapproved: bool = False,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=1000),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Operational queue for pre-background and post-render review."""
    _require_scope_or_grant(current_user)
    campaign = _campaign_or_404(db, campaign_id, current_user)
    pairs = _review_queue_rows(db, campaign.id)
    job_ids = [job.job_id for _, job in pairs if job is not None]
    from reviewer_assist_scope import display_enabled
    document_columns = [
        EditorDocument.job_id, EditorDocument.revision, EditorDocument.lock_user_id,
        EditorDocument.lock_expires_at, EditorDocument.updated_by, EditorDocument.updated_at,
    ]
    if display_enabled(campaign.id):
        document_columns.append(EditorDocument.current_segments)
    documents = {
        row.job_id: row for row in db.query(EditorDocument).options(load_only(
            *document_columns,
        )).filter(
            EditorDocument.job_id.in_(job_ids)
        ).all()
    } if job_ids else {}
    from reviewer_campaign_product import campaign_payload
    reviewer_summary, reviewer_rows = campaign_payload(db, campaign.id, pairs, documents)
    from campaign_review_history import saved_review_history, review_activity
    activity_events = review_activity(db, job_ids)
    review_history = saved_review_history(
        db, job_ids, activity_events=activity_events,
    ) if stage == "lyrics" else {}
    reviewer_ids = {entry["user_id"] for entry in review_history.values()}
    reviewer_ids.update({
        int(row.lock_user_id) for row in documents.values()
        if row.lock_user_id is not None
    })
    reviewer_ids.update(
        int(row.updated_by) for row in documents.values()
        if row.updated_by is not None
    )
    reviewer_ids.update(
        int(job.approved_by) for _item, job in pairs
        if job is not None and job.approved_by is not None
    )
    reviewers = {
        row.id: (row.full_name or row.username or row.email or f"user-{row.id}")
        for row in db.query(User).filter(User.id.in_(reviewer_ids)).all()
    } if reviewer_ids else {}
    verdicts = _latest_semaforo_verdicts(db, job_ids)
    queue_config = dict((campaign.default_render_params or {}).get("review_queue") or {})
    calibration_target = max(
        50, min(80, int(_number(queue_config.get("calibration_target"), 50))),
    )
    confidence_gate_passed = bool(queue_config.get("confidence_gate_passed"))
    active_minutes = _review_minutes_by_job(db, job_ids, activity_events=activity_events)
    effective_scope = state if state in _ALL_REVIEW_STATES else scope
    draft_ids = {
        job.job_id for _, job in pairs
        if job and (document := documents.get(job.job_id))
        and job.job_id in review_history
        and _queue_state("lyrics", job, document) in {"ready", "reviewing"}
    } if stage == "lyrics" else set()
    allowed_states = {state} if state in _ALL_REVIEW_STATES else (
        _PENDING_REVIEW_STATES if effective_scope == "pending" else
        _APPROVED_REVIEW_STATES if effective_scope == "approved" else
        {"discarded"} if effective_scope == "discarded" else
        _ALL_REVIEW_STATES
    )
    rows: list[dict[str, Any]] = []
    for item, job in pairs:
        document = documents.get(job.job_id) if job else None
        history = review_history.get(job.job_id) if job else None
        if stage == "final" and document and document.updated_by is not None:
            history = {"user_id": document.updated_by, "at": document.updated_at}
        queue_state = _queue_state(stage, job, document)
        if scope == "drafts" and (not job or job.job_id not in draft_ids):
            continue
        title_version = "live" if (
            "live" in str(item.title or "").lower()
            or "en vivo" in str(item.title or "").lower()
            or "live" in str(item.filename or "").lower()
        ) else "studio"
        overrides = dict(item.render_overrides or {})
        bg_mode = str(
            overrides.get("background_mode")
            or (campaign.default_render_params or {}).get("background_mode")
            or "generated"
        )
        if queue_state not in allowed_states:
            continue
        if version and title_version != version:
            continue
        if background_mode and bg_mode != background_mode:
            continue
        if not matches_search(artist, item.artist, job.artist if job else ""):
            continue
        if not matches_song(search, item, job):
            continue
        if reviewed_by == "me":
            if effective_scope == "approved":
                if not job or job.approved_by != current_user.get("id"):
                    continue
            elif stage == "final":
                if not document or current_user.get("id") not in {
                    document.updated_by, document.lock_user_id,
                }:
                    continue
            elif not history or history["user_id"] != current_user.get("id"):
                continue
        verdict = verdicts.get(job.job_id, {}) if job else {}
        color = str(verdict.get("color") or "red").lower()
        color_rank = {"green": 0, "yellow": 1, "red": 2}.get(color, 2)
        evidence = _review_inputs(item, job)
        quality = evidence["quality"]
        reference = evidence["reference"]
        reference_available = evidence["reference_available"]
        metadata_review_required = evidence["metadata_review_required"]
        lyric_line_count = evidence["lyric_line_count"]
        empty_transcription = evidence["empty_transcription"]
        doubt_count = evidence["doubt_count"]
        classification = _review_classification(
            job=job,
            quality=quality,
            reference_available=reference_available,
            metadata_review_required=metadata_review_required,
            empty_transcription=empty_transcription,
            doubt_count=doubt_count,
            timing_windows=evidence["timing_windows"],
        )
        review_reasons = classification["review_reasons"]
        manual_reasons = [
            reason["code"] for reason in review_reasons
            if reason["code"] in {
                "missing_reference", "empty_transcription", "metadata_review",
                "quality_manual_review",
            }
        ]
        manual_full_review = classification["review_priority"] == "manual_full"
        rows.append({
            "item_id": item.id, "technical_code": item.technical_code, "filename": item.filename,
            "discard": item.discard_record,
            "can_discard": bool(job and job.status in _DISCARDABLE),
            "is_draft": bool(job and job.job_id in draft_ids),
            "reviewer_campaign_status": reviewer_rows.get(job.job_id) if job else None,
            "job_id": job.job_id if job else None,
            "ordinal": item.ordinal,
            "artist": item.artist or "",
            "title": item.title or item.filename,
            "version": title_version,
            "background_mode": bg_mode if stage == "final" else None,
            "metadata_review_required": metadata_review_required,
            "lyric_line_count": lyric_line_count,
            "doubt_count": doubt_count,
            "review_group": "manual" if manual_full_review else "standard",
            "manual_reasons": manual_reasons,
            "review_priority": classification["review_priority"],
            "review_priority_label": classification["review_priority_label"],
            "review_reasons": review_reasons,
            "review_domains": classification["review_domains"],
            "timing_evidence": classification["timing_evidence"],
            "timing_localization": classification["timing_localization"],
            "review_effort": {
                "band": _review_effort_band(classification["review_priority"]),
                "basis": [reason["code"] for reason in review_reasons],
                "calibrated": False,
            },
            "duration_seconds": item.duration_seconds,
            "active_minutes": active_minutes.get(job.job_id, 0.0) if job else 0.0,
            "active_minutes_observed": bool(job and job.job_id in active_minutes),
            "state": queue_state,
            "reviewer_user_id": document.lock_user_id if document else None,
            "reviewer_name": (
                reviewers.get(document.lock_user_id) if document else None
            ),
            "reviewer_is_current_user": bool(
                document and document.lock_user_id == current_user.get("id")
            ),
            "reviewer_lock_active": bool(
                document and document.lock_user_id is not None
                and _aware(document.lock_expires_at) and _aware(document.lock_expires_at) > _now()
            ),
            "last_reviewed_by": history["user_id"] if history else None,
            "last_reviewed_name": reviewers.get(history["user_id"]) if history else None,
            "last_reviewed_at": history["at"].isoformat() if history and history["at"] else None,
            "resume_available": bool(
                queue_state in _PENDING_REVIEW_STATES and history
                and history["user_id"] == current_user.get("id")
            ),
            "approval": {
                "user_id": job.approved_by if job else None,
                "name": reviewers.get(job.approved_by) if job and job.approved_by else None,
                "at": job.approved_at.isoformat() if job and job.approved_at else None,
            },
            "priority": "",
            "semaforo": verdict.get("color") if confidence_gate_passed else None,
            "semaforo_hidden": not confidence_gate_passed,
            "_semaforo_rank": color_rank,
            "_delivery_rank": _number(verdict.get("rank_key"), 9_999.0),
            "_review_priority_rank": classification["review_priority_rank"],
            "disagreement": _number(
                (verdict.get("inputs") or {}).get("disagreement")
                if isinstance(verdict.get("inputs"), dict)
                else verdict.get("disagreement") or verdict.get("score"),
            ),
            "reference": {
                "available": reference_available,
                "provider": (reference.get("source") or {}).get("provider"),
                "source_kind": (reference.get("source") or {}).get("kind"),
                "status": reference.get("review_status"),
                "line_count": reference.get("line_count"),
                "manual_full_review_required": manual_full_review,
                "external_links": _review_reference_links(overrides),
                "catalog": _source_reference_payload(
                    item, job, include_text=False,
                ),
            },
            "open_path": (
                f"/review/{job.job_id}" if stage == "lyrics" and job
                else f"/videos/{job.job_id}" if job else None
            ),
        })
    if audit_preapproved:
        rows = [
            row for row in rows
            if confidence_gate_passed
            and str(row.get("semaforo") or "").lower() == "green"
            and row["state"] in {"approved", "exported"}
        ]
    counter_rows = list(rows)
    if scope == "drafts":
        rows.sort(key=lambda row: (row["last_reviewed_at"] or "", -row["ordinal"]), reverse=True)
    elif order == "calendar":
        rows.sort(key=lambda row: row["ordinal"])
    elif order == "learning":
        rows.sort(key=lambda row: (-row["disagreement"], row["ordinal"]))
        rows = rows[:max(1, math.ceil(len(rows) * 0.20))]
    else:
        rows.sort(key=lambda row: (
            _review_effort_key(
                {"review_priority": row["review_priority"], "review_reasons": row["review_reasons"],
                 "timing_localization": row["timing_localization"]},
                doubt_count=row["doubt_count"],
                active_minutes=row["active_minutes"],
                active_minutes_observed=row["active_minutes_observed"],
                duration_seconds=row["duration_seconds"],
                ordinal=row["ordinal"],
            ),
        ))
    # One priority column only. During blind calibration it exposes merely
    # the queue position (the ordering itself is required) and never a color
    # or three-bucket proxy. After the confidence gate the same column shows
    # the actual semaforo label.
    for position, row in enumerate(rows, start=1):
        row["priority"] = (
            str(row.get("semaforo") or "red")
            if confidence_gate_passed else str(position)
        )
    counters = {key: 0 for key in (
        "pending", "processing", "ready", "reviewing", "approved",
        "approved_today", "exported", "failed",
    )}
    classification_counts = {
        "manual_full": 0,
        "timing_targeted": 0,
        "standard": 0,
        "blocked": 0,
    }
    for row in counter_rows:
        counters[row["state"]] = counters.get(row["state"], 0) + 1
        classification_counts[row["review_priority"]] = (
            classification_counts.get(row["review_priority"], 0) + 1
        )
    today = _now().replace(hour=0, minute=0, second=0, microsecond=0)
    if stage == "lyrics":
        # Count only campaign jobs from the already materialized rows to
        # avoid JSON-path dialect drift between SQLite and PostgreSQL.
        approved_today_ids = {
            str(row[0] or "")
            for row in db.query(AuditLog.detail["job_id"].as_string()).filter(
                AuditLog.action == "batch.lyrics_and_timing_approved",
                AuditLog.created_at >= today,
                AuditLog.detail["job_id"].as_string().in_(job_ids),
            ).all()
        }
        counters["approved_today"] = len(approved_today_ids.intersection(
            {row["job_id"] for row in counter_rows if row.get("job_id")}
        ))
    else:
        counters["approved_today"] = sum(
            bool(row.get("job_id") and row["job_id"] in {
                job.job_id for _, job in pairs
                if job and _aware(job.approved_at) and _aware(job.approved_at) >= today
            })
            for row in counter_rows
        )
    campaign_state_counts = {key: 0 for key in _ALL_REVIEW_STATES}
    for item, job in pairs:
        campaign_state_counts[_queue_state(stage, job, documents.get(job.job_id) if job else None)] += 1
    campaign_approved_today = len(approved_today_ids.intersection(set(job_ids))) if stage == "lyrics" else sum(
        bool(job and _aware(job.approved_at) and _aware(job.approved_at) >= today)
        for _, job in pairs
    )
    total = len(rows)
    start = (page - 1) * limit
    background_split = ({
        "fixed": sum(row["background_mode"] in {"fixed", "as_is", "library"} for row in counter_rows),
        "generated": sum(row["background_mode"] not in {"fixed", "as_is", "library"} for row in counter_rows),
    } if stage == "final" else None)
    return {
        "campaign_id": campaign.id,
        "stage": stage,
        "campaign": {
            "id": campaign.id, "name": campaign.name, "status": campaign.status,
            "kind": campaign.kind or "lyric_video", "registered_count": len(pairs),
            "expected_count": campaign.expected_count,
            "default_render_params": campaign.default_render_params or {},
            "reviewer_campaign_status": reviewer_summary,
        },
        "reviewer_campaign_status": reviewer_summary,
        "order": "recent" if scope == "drafts" else "effort" if order == "delivery" else order,
        "scope": {
            "key": effective_scope if state not in _ALL_REVIEW_STATES else "state",
            "label": {
                "pending": "Pendientes",
                "approved": "Aprobadas",
                "all": "Toda la campaña",
                "drafts": "Borradores",
                "discarded": "Descartadas",
            }.get(effective_scope, f"Estado: {effective_scope}"),
            "total": total,
            "states": sorted(allowed_states),
        },
        "campaign_totals": {
            "songs": len(pairs),
            "approved": campaign_state_counts.get("approved", 0) + campaign_state_counts.get("exported", 0),
            "discarded": campaign_state_counts.get("discarded", 0),
            "drafts": len(draft_ids),
            "approved_today": campaign_approved_today,
        },
        "items": [
            {key: value for key, value in row.items() if not key.startswith("_")}
            for row in rows[start:start + limit]
        ],
        "total": total,
        "page": page,
        "pages": max(1, math.ceil(total / limit)),
        "counters": counters,
        "classification_counts": classification_counts,
        "classification": {
            "schema": "operational_review_priority_v1",
            "calibrated": False,
            "basis": "human_work_scope_rules",
        },
        "background_split": background_split,
        "review_minutes_today": _review_minutes_today(db, job_ids, activity_events=activity_events),
        "confidence": {
            "gate_passed": confidence_gate_passed,
            "calibration_target": calibration_target,
            "colors_visible": confidence_gate_passed,
            "preapproved_audit_available": confidence_gate_passed,
        },
    }


_PORTAL_FILTERS = frozenset({
    "sent", "unsent", "outdated", "resend_ready", "resend_review", "changes",
})
_CLASSIFICATION_FILTERS = frozenset({"standard", "timing_targeted", "manual_full"})


def _review_priority(item: BatchCampaignItem, job: Job) -> str:
    evidence = _review_inputs(item, job)
    return _review_classification(
        job=job,
        quality=evidence["quality"],
        reference_available=evidence["reference_available"],
        metadata_review_required=evidence["metadata_review_required"],
        empty_transcription=evidence["empty_transcription"],
        doubt_count=evidence["doubt_count"],
        timing_windows=evidence["timing_windows"],
    )["review_priority"]


def _portal_index(db: Session, campaign: BatchCampaign, pairs):
    """Portal rows for these songs, including variant cuts.

    None when the portal DB cannot be read. A change request often stays on
    the published cut while the job in review is a newer (or the same) one,
    which is how the campaign list counts "Con cambios solicitados".
    """
    from campaign_creative import portal_history

    principal_item = {job.job_id: item.id for job, item in pairs if item.id}
    item_of = dict(principal_item)
    if principal_item:
        root = select(
            Job.job_id.label("job_id"),
            Job.job_id.label("root_id"),
        ).where(
            Job.job_id.in_(list(principal_item)),
            Job.tenant_id == campaign.tenant_id,
            Job.pilot_id.is_(None),
        ).cte(recursive=True)
        child = select(Job.job_id, root.c.root_id).join(
            root, Job.parent_job_id == root.c.job_id,
        ).where(
            Job.tenant_id == campaign.tenant_id,
            Job.pilot_id.is_(None),
            or_(Job.campaign_id.is_(None), Job.campaign_id == campaign.id),
        )
        lineage = root.union(child)
        for job_id, root_id in db.execute(select(lineage.c.job_id, lineage.c.root_id)).all():
            item_id = principal_item.get(root_id)
            if item_id:
                item_of[job_id] = item_id
    try:
        history = portal_history(list(item_of), campaign.tenant_id)
    except Exception:
        return None
    pending_items: set[str] = set()
    sent_items: set[str] = set()
    for job_id, item_id in item_of.items():
        row = history.get(job_id) or {}
        if int(row.get("pending_change_requests") or 0) > 0:
            pending_items.add(item_id)
        if row.get("umg_portals"):
            sent_items.add(item_id)
    return {
        "history": history,
        "pending_items": pending_items,
        "sent_items": sent_items,
        "outdated_items": _outdated_items(db, campaign, item_of, history),
    }


def _publication_outdated(job: Job, publication: dict) -> bool:
    """Same freshness rule as the campaign list, including pre-fingerprint rows.

    A delivery published before render fingerprints existed has an empty list.
    Comparing fingerprints alone would call that cut current after it was
    corrected. The list falls back to "overwritten after the portal last
    received it".
    """
    fingerprints = publication.get("published_fingerprints") or []
    if fingerprints:
        try:
            import delivery_freshness
            current = delivery_freshness.render_fingerprint(job)
        except Exception:
            current = None
        return bool(current and any(fingerprint != current for fingerprint in fingerprints))
    if job.status not in ("done", "pending_review"):
        return False
    from change_request_workflow import latest_overwrite, timestamp
    baseline = timestamp(publication.get("published_baseline_at"))
    overwritten = latest_overwrite(job)
    return bool(baseline is not None and overwritten is not None and overwritten > baseline)


def _outdated_items(db: Session, campaign: BatchCampaign, item_of: dict, history: dict) -> set[str]:
    published_ids = [job_id for job_id in item_of if history.get(job_id)]
    if not published_ids:
        return set()
    jobs = db.query(Job).options(load_only(
        Job.job_id, Job.status, Job.previous_versions, Job.edit_count, Job.completed_at,
        raiseload=True,
    )).filter(
        Job.job_id.in_(published_ids),
        Job.tenant_id == campaign.tenant_id,
    ).all()
    outdated: set[str] = set()
    for job in jobs:
        item_id = item_of.get(job.job_id)
        if item_id and _publication_outdated(job, history.get(job.job_id) or {}):
            outdated.add(item_id)
    return outdated


def _job_matches_portal(job: Job, item: BatchCampaignItem, portal: str, index: dict) -> bool:
    own = (index["history"].get(job.job_id) or {})
    if portal == "changes":
        # The list counts every open request on the song, including one that
        # still hangs on the published cut while this review is a newer job.
        return item.id in index["pending_items"] or int(own.get("pending_change_requests") or 0) > 0
    if portal == "sent":
        return item.id in index["sent_items"] or bool(own.get("umg_portals"))
    if portal == "unsent":
        return item.id not in index["sent_items"] and not own.get("umg_portals")
    outdated = item.id in index["outdated_items"]
    if portal == "outdated":
        return outdated
    if portal == "resend_ready":
        return outdated and job.status == "done"
    if portal == "resend_review":
        return outdated and job.status != "done"
    return False


@router.post("/campaigns/{campaign_id}/review-queue/next")
def claim_next_stage_review(
    campaign_id: str,
    stage: str = Query(default="lyrics", pattern="^(lyrics|final)$"),
    skip_job_id: str | None = Query(default=None, min_length=12, max_length=12),
    search: str | None = None,
    version: str | None = Query(default=None, pattern="^(studio|live)$"),
    artist: str | None = None,
    reviewed_by: str | None = Query(default=None, pattern="^(me|all)$"),
    portal: str | None = None,
    cls: str | None = None,
    x_editor_session: str | None = Header(default=None),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if stage == "lyrics":
        return claim_next_review(
            campaign_id,
            skip_job_id,
            x_editor_session,
            current_user,
            db,
            search=search,
            version=version,
            artist=artist,
            reviewed_by=reviewed_by,
        )
    _require_scope_or_grant(current_user)
    campaign = _campaign_or_404(db, campaign_id, current_user)
    if campaign.status != "active":
        raise HTTPException(status_code=409, detail="Campaign is not reviewable.")
    session_id = (x_editor_session or "").strip()
    if not _SAFE_SESSION_RE.fullmatch(session_id):
        raise HTTPException(status_code=400, detail="A valid editor session is required.")
    now = _now()
    candidate_pairs = db.query(Job, BatchCampaignItem).join(
        BatchCampaignItem, BatchCampaignItem.id == Job.campaign_item_id,
    ).outerjoin(EditorDocument, EditorDocument.job_id == Job.job_id).filter(
        Job.campaign_id == campaign.id,
        Job.tenant_id == campaign.tenant_id,
        Job.status == "pending_review",
        or_(
            EditorDocument.job_id.is_(None),
            EditorDocument.lock_expires_at.is_(None),
            EditorDocument.lock_expires_at <= now,
        ),
    ).all()
    candidate_pairs = [pair for pair in candidate_pairs if pair[0].job_id != skip_job_id
                       and matches_song(search, pair[1], pair[0])
                       and matches_search(artist, pair[1].artist, pair[0].artist)]
    if version in {"studio", "live"}:
        candidate_pairs = [pair for pair in candidate_pairs if (
            "live" in f"{pair[1].title or ''} {pair[1].filename or ''}".lower()
            or "en vivo" in f"{pair[1].title or ''} {pair[1].filename or ''}".lower()
        ) == (version == "live")]
    if reviewed_by == "me":
        mine_ids = {row.job_id for row in db.query(EditorDocument).filter(
            EditorDocument.job_id.in_([job.job_id for job, _ in candidate_pairs]),
            or_(EditorDocument.updated_by == current_user["id"], EditorDocument.lock_user_id == current_user["id"]),
        ).all()}
        candidate_pairs = [pair for pair in candidate_pairs if pair[0].job_id in mine_ids]
    if portal and portal not in _PORTAL_FILTERS:
        raise HTTPException(status_code=422, detail="Unsupported portal filter.")
    if cls and cls not in _CLASSIFICATION_FILTERS:
        raise HTTPException(status_code=422, detail="Unsupported classification filter.")
    if cls:
        candidate_pairs = [
            pair for pair in candidate_pairs
            if _review_priority(pair[1], pair[0]) == cls
        ]
    if portal:
        # An unreadable portal must not advance into a song outside the filter.
        index = _portal_index(db, campaign, candidate_pairs)
        if index is None:
            db.rollback()
            return {"job_id": None, "empty": True}
        candidate_pairs = [
            pair for pair in candidate_pairs
            if _job_matches_portal(pair[0], pair[1], portal, index)
        ]
    # The campaign QC list is ordinal. Studio/live and the semáforo are
    # filters or lyric-queue signals, not the order of this screen.
    candidate_pairs.sort(
        key=lambda pair: (int(pair[1].ordinal or 0), pair[0].job_id),
    )
    from editor import acquire_lock, get_or_create_document
    for job, _item in candidate_pairs:
        document = get_or_create_document(db, job.job_id, job.tenant_id, job.segments_json or [])
        if acquire_lock(db, document, current_user["id"], session_id=session_id).get("acquired"):
            db.commit()
            return {"job_id": job.job_id, "open_path": f"/videos/{job.job_id}"}
    db.rollback()
    return {"job_id": None, "empty": True}


def _batch_transcription_kwargs(
    campaign: BatchCampaign,
    item: BatchCampaignItem,
    *,
    pipeline_stage: str = "full",
) -> dict[str, Any]:
    """Build one audio-first transcription request for every campaign path."""
    title = item.title or ""
    lowered_title = title.lower()
    source_reference = _stored_source_reference(item)
    return {
        # Empty means provider auto-LID.  The worker confirms the language on
        # the vocal stem and deliberately keeps mixed-language input unforced.
        "language": "",
        "artist": item.artist or "",
        "title": title,
        "filename": item.filename,
        "tenant_id": campaign.tenant_id,
        "live": "live" in lowered_title or "en vivo" in lowered_title,
        "anchor_lyrics": "",
        "reference_required": True,
        "workload_class": "batch",
        "pipeline_stage": pipeline_stage,
        # The full-audio Gemini hypothesis is independent evidence.  In the
        # full stage it runs alongside blind ASR and is joined before
        # attestation/reconciliation. Catalogue text never primes these passes.
        "parallel_audio_reference": True,
        # The worker receives this explicit, audio-bound contract. It is never
        # an ASR prompt: blind ASR and the independent complete-audio
        # hypothesis run first, then acoustic attestation may accept the
        # catalogue text for alignment. ``absent`` is transported as evidence
        # too, so a retry cannot silently turn a known missing source into an
        # unspecified state.
        **({"catalog_reference": source_reference} if source_reference is not None else {}),
    }


def _stage1_pipeline_settings(campaign: BatchCampaign) -> dict[str, Any]:
    raw = dict((campaign.default_render_params or {}).get("stage1_pipeline") or {})
    try:
        requested_ready_limit = int(raw.get("lyrics_ready_limit", LYRICS_READY_LIMIT))
    except (TypeError, ValueError):
        requested_ready_limit = LYRICS_READY_LIMIT
    try:
        requested_promotion_limit = int(raw.get("promotion_limit", ITEM_LIMIT))
    except (TypeError, ValueError):
        requested_promotion_limit = ITEM_LIMIT
    return {
        "prewarm_separation": bool(raw.get("prewarm_separation", False)),
        "lyrics_ready_limit": max(
            1, min(ITEM_LIMIT, requested_ready_limit),
        ),
        # A campaign can prove a real canary against its first N delivery-order
        # rows, then raise this limit without duplicating uploads or jobs.
        "promotion_limit": max(
            1, min(ITEM_LIMIT, requested_promotion_limit),
        ),
    }


def _processable_items_query(db: Session, campaign: BatchCampaign):
    """Uploaded audio eligible for stage 1, including manual metadata rows.

    Missing/conflicting metadata must make the row red for human review, not
    suppress transcription of an otherwise valid official audio asset.
    """
    return db.query(BatchCampaignItem).filter(
        BatchCampaignItem.campaign_id == campaign.id,
        BatchCampaignItem.upload_state == "uploaded",
        or_(
            BatchCampaignItem.metadata_error.is_(None),
            ~BatchCampaignItem.metadata_error.in_((
                "invalid_size", "invalid_duration", "promotion_failed",
            )),
        ),
    )


def _create_stage_event(
    db: Session,
    campaign: BatchCampaign,
    item: BatchCampaignItem,
    *,
    pipeline_stage: str,
) -> str:
    from transactional_outbox import create_transcription_outbox_event

    job_id = create_job(
        db,
        artist=item.artist or "Unknown",
        song_title=item.title or "",
        style="auto",
        filename=item.filename,
        user_id=campaign.created_by,
        tenant_id=campaign.tenant_id,
        delivery_profile="youtube",
        initial_status="awaiting_upload",
        input_r2_key=item.upload_key,
        workload_class="batch",
        campaign_id=campaign.id,
        campaign_item_id=item.id,
        commit=False,
    )
    job = db.query(Job).filter(Job.job_id == job_id).one()
    job.status = (
        "separation_queued" if pipeline_stage == "separation"
        else "transcribing_queued"
    )
    job.current_step = (
        "transcribe.separation_queued" if pipeline_stage == "separation"
        else "transcribe.prepare"
    )
    job.progress = 1
    job.last_progress_at = _now()
    audio_path = os.path.join(
        os.path.dirname(__file__), "..", "outputs", job_id, item.filename,
    )
    event = create_transcription_outbox_event(
        db,
        job=job,
        audio_path=audio_path,
        transcription_kwargs=_batch_transcription_kwargs(
            campaign, item, pipeline_stage=pipeline_stage,
        ),
    )
    return event.id


def _queue_full_stage_for_separated(
    db: Session,
    campaign: BatchCampaign,
    *,
    room: int,
) -> list[str]:
    from transactional_outbox import create_transcription_outbox_event

    pairs = db.query(Job, BatchCampaignItem).join(
        BatchCampaignItem, BatchCampaignItem.id == Job.campaign_item_id,
    ).filter(
        Job.campaign_id == campaign.id,
        Job.status == "separation_ready",
    ).order_by(BatchCampaignItem.ordinal.asc()).with_for_update(
        skip_locked=True,
    ).limit(room).all()
    event_ids: list[str] = []
    for job, item in pairs:
        try:
            event_id = None
            with db.begin_nested():
                audio_path = os.path.join(
                    os.path.dirname(__file__), "..", "outputs", job.job_id,
                    item.filename,
                )
                event = create_transcription_outbox_event(
                    db,
                    job=job,
                    audio_path=audio_path,
                    transcription_kwargs=_batch_transcription_kwargs(
                        campaign, item, pipeline_stage="full",
                    ),
                )
                job.status = "transcribing_queued"
                job.current_step = "transcribe.prepare"
                job.progress = max(21, int(job.progress or 0))
                job.last_progress_at = _now()
                event_id = event.id
            if event_id:
                event_ids.append(event_id)
        except Exception as exc:
            job.status = "transcription_failed"
            job.current_step = "error"
            job.error = "stage1_full_promotion_failed"
            job.error_category = type(exc).__name__[:100]
    if pairs:
        campaign.updated_at = _now()
        db.commit()
    return event_ids


def _promote_campaign(db: Session, campaign: BatchCampaign) -> list[str]:
    # Art tracks use the audio+cover path and must never enter the lyric
    # transcription feeder. Their renderer is promoted by the dedicated
    # reconciler in art_track_campaigns.py.
    if (campaign.kind or "lyric_video") == "art_track":
        return []
    stage1_settings = _stage1_pipeline_settings(campaign)
    active_trans = db.query(func.count(Job.id)).filter(
        Job.tenant_id == campaign.tenant_id,
        Job.workload_class == "batch",
        Job.status.in_(_ACTIVE_TRANSCRIPTION),
    ).scalar() or 0
    ready = db.query(func.count(Job.id)).filter(
        Job.tenant_id == campaign.tenant_id,
        Job.workload_class == "batch",
        Job.status.in_(("transcribed_pending", "transcribed", "lyrics_approved")),
    ).scalar() or 0
    transcription_room = min(
        max(0, TRANSCRIPTION_WINDOW - active_trans),
        # Reserve room for every active transcription to finish. Without
        # this, 30 active jobs could complete on top of 40 ready lyrics and
        # overshoot the configured review buffer.
        max(0, stage1_settings["lyrics_ready_limit"] - ready - active_trans),
    )
    linked = db.query(Job.campaign_item_id).filter(Job.campaign_id == campaign.id)
    processable = _processable_items_query(db, campaign).filter(
        BatchCampaignItem.ordinal <= stage1_settings["promotion_limit"],
    )

    if stage1_settings["prewarm_separation"]:
        # Phase A is a durable barrier: enqueue/cache every stem before Phase B
        # releases any full transcription. Failed separations are terminal red
        # rows but do not prevent the remaining songs from crossing the barrier.
        active_separation = db.query(func.count(Job.id)).filter(
            Job.campaign_id == campaign.id,
            Job.status.in_(_ACTIVE_SEPARATION),
        ).scalar() or 0
        separation_room = max(0, SEPARATION_WINDOW - active_separation)
        unlinked_count = processable.filter(~BatchCampaignItem.id.in_(linked)).count()
        if unlinked_count and separation_room:
            items = processable.filter(
                ~BatchCampaignItem.id.in_(linked),
            ).order_by(BatchCampaignItem.ordinal.asc()).with_for_update(
                skip_locked=True,
            ).limit(separation_room).all()
            event_ids: list[str] = []
            for item in items:
                try:
                    event_id = None
                    with db.begin_nested():
                        event_id = _create_stage_event(
                            db, campaign, item, pipeline_stage="separation",
                        )
                    if event_id:
                        event_ids.append(event_id)
                except Exception as exc:
                    item.metadata_error = "promotion_failed"
                    item.upload_error = type(exc).__name__[:100]
            if items:
                campaign.updated_at = _now()
                db.commit()
            return event_ids
        if unlinked_count or active_separation:
            return []
        if transcription_room <= 0:
            return []
        return _queue_full_stage_for_separated(
            db, campaign, room=transcription_room,
        )

    if transcription_room <= 0:
        return []
    items = processable.filter(
        ~BatchCampaignItem.id.in_(linked),
    ).order_by(BatchCampaignItem.ordinal.asc()).with_for_update(
        skip_locked=True,
    ).limit(transcription_room).all()
    event_ids: list[str] = []
    for item in items:
        try:
            event_id = None
            with db.begin_nested():
                event_id = _create_stage_event(
                    db, campaign, item, pipeline_stage="full",
                )
            if event_id:
                event_ids.append(event_id)
        except Exception as exc:
            # One corrupt/conflicting row is visible as red and cannot abort
            # creation or dispatch for the rest of the wave.
            item.metadata_error = "promotion_failed"
            item.upload_error = type(exc).__name__[:100]
    if items:
        campaign.updated_at = _now()
        db.commit()
    return event_ids


def reconcile_batch_campaigns() -> dict[str, int]:
    """RQ entry point: fill bounded transcription buffers and reschedule."""
    promoted = 0
    dispatched = 0
    event_ids: list[str] = []
    if not feature_enabled():
        return {"promoted": 0, "dispatched": 0}
    db = SessionLocal()
    try:
        campaigns = db.query(BatchCampaign).filter(
            BatchCampaign.status == "active",
        ).order_by(BatchCampaign.created_at.asc()).all()
        for campaign in campaigns:
            event_ids.extend(_promote_campaign(db, campaign))
            if (campaign.kind or "lyric_video") == "art_track":
                try:
                    from art_track_campaigns import reconcile_art_track_campaign
                    event_ids.extend(reconcile_art_track_campaign(db, campaign))
                except Exception:
                    # Art-track rollout is isolated from the mature lyric
                    # feeder; a schema/import issue must not stop lyrics.
                    pass
            rows = _campaign_rows(db, campaign.id)
            manifest_complete = bool(rows) and (
                not campaign.expected_count or len(rows) >= campaign.expected_count
            )
            if manifest_complete and all(
                job is not None and job.status == "done" for _, job in rows
            ):
                campaign.status = "completed"
                campaign.completed_at = _now()
                campaign.updated_at = _now()
                db.commit()
        promoted = len(event_ids)
        try:
            from art_track_campaigns import reconcile_stalled_delivery_batches
            reconcile_stalled_delivery_batches(db)
        except Exception:
            # A stuck portal send is recoverable by hand (retry endpoint); it
            # must never stop the transcription feeder above.
            db.rollback()
            logger.exception("[BATCH] stalled delivery sweep failed")
    finally:
        db.close()
    from transactional_outbox import dispatch_outbox_event
    for event_id in event_ids:
        if dispatch_outbox_event(event_id).get("status") == "dispatched":
            dispatched += 1
    return {"promoted": promoted, "dispatched": dispatched}


def enforce_render_capacity(db: Session, job: Job, *, correction: bool = False) -> None:
    """Keep campaign rendering bounded without consuming interactive quota."""
    if job.workload_class != "batch" or not job.campaign_id:
        return
    # Art-track campaigns intentionally have no lyrics, timing, reference
    # hypothesis, or editor approval.  They still use this function for the
    # shared render/review capacity gate, but applying the lyric approval gate
    # here makes every queued batch art track fail with
    # ``reference_hypothesis_missing`` before the renderer can start.
    if not bool((job.render_params or {}).get("art_track")):
        require_prebackground_approval(job)
    campaign = db.query(BatchCampaign).filter(
        BatchCampaign.id == job.campaign_id,
    ).with_for_update().first()
    if campaign is None or not _allows_song_review(campaign, job):
        raise HTTPException(status_code=409, detail="Campaign is not active.")
    final_review = db.query(func.count(Job.id)).filter(
        Job.tenant_id == campaign.tenant_id,
        Job.workload_class == "batch",
        Job.status == "pending_review",
        # Re-rendering one item already occupying the review buffer replaces
        # that same slot; it does not add an eleventh deliverable. Counting the
        # candidate itself made every correction impossible exactly when a
        # campaign reached FINAL_REVIEW_LIMIT.
        Job.job_id != job.job_id,
    ).scalar() or 0
    # The review backlog and the simultaneous-render window bound new
    # production. A spot correction of a video that already exists must stay
    # possible when either is full: otherwise operators have to wait out a
    # batch (or approve a bad cut) before they can repair delivered work.
    # Only server-side edit routes opt in, and only post-render states qualify.
    # Human approval and campaign state still apply.
    correcting_existing_video = correction and job.status in _POST_RENDER_REVIEW
    if final_review >= FINAL_REVIEW_LIMIT and not correcting_existing_video:
        raise HTTPException(
            status_code=429,
            detail={"code": "batch_final_review_full", "limit": FINAL_REVIEW_LIMIT},
        )
    # In-flight repairs sit in "editing". They do not occupy a render-window
    # slot, and approving another repair is not refused when the window of
    # new generations is already full. First renders still count and still stop.
    active_render = db.query(func.count(Job.id)).filter(
        Job.tenant_id == campaign.tenant_id,
        Job.workload_class == "batch",
        Job.status.in_(_ACTIVE_RENDER - {"editing"}),
        Job.job_id != job.job_id,
    ).scalar() or 0
    if active_render >= RENDER_WINDOW and not correcting_existing_video:
        raise HTTPException(
            status_code=429,
            detail={"code": "batch_render_window_full", "limit": RENDER_WINDOW},
        )


def context_for_job(db: Session, job: Job) -> dict[str, Any] | None:
    if job.workload_class != "batch" or not job.campaign_id:
        return None
    campaign = db.query(BatchCampaign).filter(
        BatchCampaign.id == job.campaign_id,
    ).first()
    item = db.query(BatchCampaignItem).filter(
        BatchCampaignItem.id == job.campaign_item_id,
    ).first() if job.campaign_item_id else None
    return {
        "campaign_id": job.campaign_id,
        "campaign_item_id": job.campaign_item_id,
        "campaign_status": campaign.status if campaign else None,
        "default_render_params": campaign.default_render_params if campaign else {},
        "render_overrides": _public_render_overrides(item),
        "review_reference_links": _review_reference_links(
            dict(item.render_overrides or {}) if item else {},
        ),
        "source_reference": _source_reference_payload(
            item, job, include_text=True,
        ),
    }


@router.post(
    "/campaigns/{campaign_id}/items/{item_id}/retry",
    response_model=RetryItemResponse,
)
def retry_campaign_item(
    campaign_id: str,
    item_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_scope_or_grant(current_user)
    campaign = _campaign_or_404(db, campaign_id, current_user)
    _require_manager(campaign, current_user)
    if campaign.status != "active":
        raise HTTPException(status_code=409, detail="Campaign is not active.")
    item = db.query(BatchCampaignItem).filter(
        BatchCampaignItem.id == item_id,
        BatchCampaignItem.campaign_id == campaign.id,
    ).with_for_update().first()
    if item is None:
        raise HTTPException(status_code=404, detail="Campaign item not found.")
    job = db.query(Job).filter(Job.campaign_item_id == item.id).with_for_update().first()
    if job is None:
        if item.upload_state != "error":
            raise HTTPException(status_code=409, detail="Item has no retryable failure.")
        item.upload_state = "registered"
        item.upload_error = None
        item.multipart_upload_id = None
        item.updated_at = _now()
        db.commit()
        return RetryItemResponse(status="registered")
    if job.status == "transcription_failed":
        from transactional_outbox import create_transcription_outbox_event
        job.status = "transcribing_queued"
        job.current_step = "transcribe.prepare"
        job.progress = 1
        job.error = None
        job.last_progress_at = _now()
        audio_path = os.path.join(
            os.path.dirname(__file__), "..", "outputs", job.job_id, item.filename,
        )
        event = create_transcription_outbox_event(
            db,
            job=job,
            audio_path=audio_path,
            transcription_kwargs=_batch_transcription_kwargs(campaign, item),
        )
        db.commit()
        from transactional_outbox import dispatch_outbox_event
        dispatch_outbox_event(event.id)
        return RetryItemResponse(job_id=job.job_id, status="transcribing_queued")
    if job.status in _FAILURE:
        # Rendering retries return to the approved-lyrics gate. This keeps
        # all campaign retries on the batch queue and prevents an automatic
        # background charge after a failure.
        try:
            require_prebackground_approval(job)
            job.status = "lyrics_approved"
            job.current_step = "lyrics_and_timing_approved"
        except HTTPException:
            job.status = "transcribed_pending"
            job.current_step = "editing"
        job.progress = 100
        job.error = None
        job.last_progress_at = _now()
        db.commit()
        return RetryItemResponse(job_id=job.job_id, status=job.status)
    raise HTTPException(status_code=409, detail=f"Job in {job.status!r} is not retryable.")


def run_campaign_reconciler() -> dict[str, int]:
    try:
        return reconcile_batch_campaigns()
    finally:
        ensure_campaign_reconciler_scheduled()


def ensure_campaign_reconciler_scheduled() -> bool:
    if not feature_enabled():
        return False
    try:
        from queue_jobs import _init_redis, rq_payload_metadata
        from rq import Queue
        redis, _, _ = _init_redis()
        if redis is None:
            return False
        bucket = int(time.time() // max(5, RECONCILE_SECONDS))
        queue = Queue("campaign_control", connection=redis)
        queue.enqueue_in(
            timedelta(seconds=RECONCILE_SECONDS),
            run_campaign_reconciler,
            job_id=f"campaign-reconcile:{bucket}",
            job_timeout=120,
            result_ttl=60,
            failure_ttl=3600,
            meta=rq_payload_metadata("campaign_control"),
        )
        return True
    except Exception:
        return False
