"""Privacy-safe, append-only evidence for transcription shadow rollout.

The event deliberately stores hashes and counters, never lyric text or audio.
It can later be joined to ``editor_approved`` by job/revision and exported to
the attested benchmark ledger after an independent reviewer labels correctness.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from evidence_contracts import privacy_fingerprint


EVENT_NAME = "transcription_quality_shadow_decision"


def decision_identity(job_id: str, revision: int, segments_hash: str,
                      pipeline_release: str,
                      pipeline_config_fingerprint: str) -> dict:
    """Canonical rollout unit: one immutable lyric snapshot per candidate."""
    supplied = str(segments_hash or "")
    segments_fingerprint = (
        supplied if supplied.startswith("hmac-sha256:v1:")
        else privacy_fingerprint("shadow-segments-snapshot", supplied)
    )
    return {
        "job_id": str(job_id or ""), "revision": int(revision or 0),
        "segments_fingerprint": segments_fingerprint,
        "pipeline_release": str(pipeline_release or "unknown")[:64],
        "pipeline_config_fingerprint": str(
            pipeline_config_fingerprint or "unknown"
        )[:32],
    }


def decision_id(identity: dict) -> str:
    canonical = json.dumps(
        identity, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def build_shadow_event(job: Any, quality: dict, *,
                       evaluation_stage: str = "terminal",
                       occurred_at: datetime | None = None) -> dict:
    shadow = quality.get("shadow_decision") or {}
    identity = decision_identity(
        str(getattr(job, "job_id", "") or ""),
        int(quality.get("evaluated_revision") or 0),
        str(quality.get("segments_hash") or ""),
        str(quality.get("pipeline_release") or "unknown"),
        str(quality.get("pipeline_config_fingerprint") or "unknown"),
    )
    moment = occurred_at or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    properties = {
        **identity,
        "decision_id": decision_id(identity),
        "quality_fingerprint": privacy_fingerprint(
            "shadow-quality-decision",
            str(quality.get("quality_fingerprint") or ""),
        ),
        "policy_version": str(quality.get("policy_version") or "unknown")[:64],
        "evaluation_stage": (
            evaluation_stage if evaluation_stage in {"initial", "terminal"}
            else "initial"
        ),
        "eligible": bool(shadow.get("eligible")),
        "would_approve": bool(shadow.get("would_approve")),
        "machine_decision": str(quality.get("decision") or "unknown")[:32],
        "reason_codes": [
            str(value)[:80] for value in (shadow.get("reason_codes") or [])[:32]
        ],
        "timing_source": str(quality.get("timing_source") or "unknown")[:64],
        "api_cost_usd": (quality.get("quality_job") or {}).get("api_cost_usd"),
        "cost_complete": bool(
            (quality.get("quality_job") or {}).get("cost_complete", False)
        ),
    }
    return {"occurred_at": moment, "properties": properties}


GATE_EVENT_NAME = "quality_gate_shadow_v1"


def _redact(value: Any, *, depth: int = 0) -> Any:
    """Drop lyric text. Counts, booleans, and short machine codes stay."""
    if depth > 4:
        return None
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        # Lyric text and machine codes both stay out of the ledger as raw
        # strings. Reason codes are copied separately, above this blob.
        return {"chars": len(value), "sha256": hashlib.sha256(
            value.encode("utf-8")).hexdigest()[:16]}
    if isinstance(value, list):
        return {"count": len(value)}
    if isinstance(value, dict):
        redacted = {}
        for key, item in list(value.items())[:24]:
            if key in {"dropped_text", "phrase", "reference_vocalization",
                       "display_tokens", "word_tokens"}:
                redacted[str(key)[:40]] = _redact(item, depth=depth + 1)
                continue
            redacted[str(key)[:40]] = _redact(item, depth=depth + 1)
        return redacted
    return None


def build_quality_gate_event(job: Any, gate: dict, *,
                             occurred_at: datetime | None = None) -> dict:
    """Privacy-safe ledger row for a v1 song document. No lyric text."""
    moment = occurred_at or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    items = [item for item in (gate.get("items") or []) if isinstance(item, dict)]
    states: dict[str, int] = {}
    for item in items:
        state = str(item.get("state") or "ERROR")[:32]
        states[state] = states.get(state, 0) + 1
    properties = {
        "schema": str(gate.get("schema") or "")[:64],
        "song_state": str(gate.get("song_state") or "NOT_EVALUATED")[:32],
        "shadow": True,
        "mutates_output": False,
        "item_count": len(items),
        "states": states,
        "reason_codes": sorted({
            str(item.get("reason_code") or "")[:80] for item in items
        })[:32],
        "suppressed_count": int(gate.get("suppressed_count") or 0),
        "incremental_cost_usd": 0.0,
        "resolution_rate": gate.get("resolution_rate"),
        "editor_checkpoint": (
            str(gate.get("editor_checkpoint") or "")[:32] or None
        ),
        "editor_revision": gate.get("editor_revision"),
        "evidence": [
            _redact(item.get("evidence") or {}) for item in items[:8]
        ],
    }
    return {"occurred_at": moment, "properties": properties}


def record_quality_gate(db: Any, job: Any, gate: dict) -> bool:
    """Append one redacted gate ledger row. Never raises to the caller of persist."""
    if not isinstance(gate, dict) or not gate.get("items"):
        return False
    from database import ProductEvent

    event = build_quality_gate_event(job, gate)
    db.add(ProductEvent(
        tenant_id=str(getattr(job, "tenant_id", "") or "unknown")[:100],
        user_id=getattr(job, "user_id", None),
        job_id=str(getattr(job, "job_id", "") or "")[:12] or None,
        name=GATE_EVENT_NAME,
        occurred_at=event["occurred_at"],
        properties=event["properties"],
    ))
    return True


def record_shadow_decision(db: Any, job: Any, quality: dict,
                           *, previous_quality: dict | None = None,
                           evaluation_stage: str = "terminal") -> bool:
    """Append one machine decision unless this exact fingerprint was stored."""
    if not isinstance(quality, dict) or not isinstance(
        quality.get("shadow_decision"), dict,
    ):
        return False
    if (
        evaluation_stage != "terminal"
        and
        isinstance(previous_quality, dict)
        and previous_quality.get("quality_fingerprint")
        and previous_quality.get("quality_fingerprint")
        == quality.get("quality_fingerprint")
    ):
        return False
    from database import ProductEvent

    event = build_shadow_event(
        job, quality, evaluation_stage=evaluation_stage,
    )
    db.add(ProductEvent(
        tenant_id=str(getattr(job, "tenant_id", "") or "unknown")[:100],
        user_id=getattr(job, "user_id", None),
        job_id=str(getattr(job, "job_id", "") or "")[:12] or None,
        name=EVENT_NAME,
        occurred_at=event["occurred_at"],
        properties=event["properties"],
    ))
    return True
