"""Public attribution is categorical. Never persist referrers or query strings."""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy import text

from database import SalesLead

EntryPage = Literal[
    "/", "/en", "/pt", "/sellos", "/labels", "/gravadoras",
    "/guias/sincronizar-letra", "/guides/sync-lyrics", "/guias/sincronizar-letra-pt",
    "/casos/primera-luz", "/cases/first-light", "/casos/primeira-luz",
    "/privacidad", "/status",
]


class Attribution(BaseModel):
    entry_page: EntryPage | None = None
    language: Literal["es", "en", "pt"] | None = None
    source: Literal["google", "bing", "chatgpt", "copilot", "perplexity", "other", "unknown"] = "unknown"


class PublicInteraction(BaseModel):
    action: Literal["view", "draft_prepared", "copy_brief", "open_email"]
    page: EntryPage
    source: Literal["google", "bing", "chatgpt", "copilot", "perplexity", "other", "unknown"] = "unknown"


def count_interaction(db, event):
    db.execute(text("""
        INSERT INTO marketing_counts (day, action, page, source, total)
        VALUES (:day, :action, :page, :source, 1)
        ON CONFLICT (day, action, page, source)
        DO UPDATE SET total = marketing_counts.total + 1
    """), {**event.model_dump(), "day": datetime.now(timezone.utc).date()})
    db.commit()


class CreateLeadRequest(Attribution):
    name: str = Field(..., max_length=255)
    email: str = Field(..., max_length=255)
    company: str = Field(default="", max_length=255)
    volume: str = Field(default="", max_length=100)
    message: str = Field(default="", max_length=5000)
    modality: Literal["studio", "platform"] | None = None
    idempotency_key: UUID | None = None


def persist_lead(db, body, ip_address):
    """Return the row and whether this transaction owns its notification."""
    name, email = body.name.strip(), body.email.strip()
    if not name or "@" not in email:
        raise HTTPException(400, "Name and a valid email are required")
    key = str(body.idempotency_key) if body.idempotency_key else None
    fields = dict(name=name, email=email, company=body.company.strip() or None,
                  volume=body.volume.strip() or None, message=body.message.strip() or None,
                  entry_page=body.entry_page, language=body.language, source=body.source,
                  modality=body.modality)
    lead = SalesLead(**fields, idempotency_key=key, ip_address=ip_address)
    db.add(lead)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if not key:
            raise
        existing = db.query(SalesLead).filter_by(idempotency_key=key).one_or_none()
        if existing is None:
            raise
        if any(getattr(existing, k) != value for k, value in fields.items()):
            raise HTTPException(409, "Attempt already used for a different inquiry")
        return existing, False
    return lead, True
