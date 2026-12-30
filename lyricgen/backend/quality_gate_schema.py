"""Versioned shadow records for ``genly.quality_gate.v1``.

The record is observational. Infrastructure failures and missing evidence are
never stored as ``PASS``. A song inherits the worst state of its items.
"""
from __future__ import annotations

import os
from typing import Any, Iterable, Mapping

SCHEMA = "genly.quality_gate.v1"

STATES = ("PASS", "WARN", "REVIEW", "NOT_EVALUATED", "ERROR")
SEVERITIES = ("info", "warn", "review", "critical")

# Lower rank is worse. PASS is the only clean state, and it loses to every
# other state so a single unknown detector cannot certify the song.
_WORST_RANK = {
    "ERROR": 0,
    "REVIEW": 1,
    "WARN": 2,
    "NOT_EVALUATED": 3,
    "PASS": 4,
}
_SEVERITY_RANK = {"critical": 0, "review": 1, "warn": 2, "info": 3}

RECORD_FIELDS = (
    "schema", "job_id", "delivery_id", "asset_hash", "pipeline_version",
    "renderer_version", "detector_version", "gate", "category", "reason_code",
    "start_ms", "end_ms", "severity", "state", "evidence",
    "confidence_calibration_status", "recommended_action",
    "incremental_cost_usd", "processing_time_ms",
)


def top_n_limit() -> int:
    try:
        return max(1, min(20, int(os.getenv("QUALITY_GATE_TOP_N", "5"))))
    except (TypeError, ValueError):
        return 5


def resolution_rate(resolved: int, considered: int) -> float | None:
    """Share of considered windows that were actually resolved. ``None`` when
    nothing was considered, so an empty run is not a perfect rate."""
    try:
        considered_n = int(considered)
        resolved_n = int(resolved)
    except (TypeError, ValueError):
        return None
    if considered_n <= 0:
        return None
    return round(max(0.0, resolved_n) / considered_n, 4)


def coerce_state(state: str, *, evidence_missing: bool = False,
                 infrastructure_error: bool = False) -> str:
    """Hard invariant: missing evidence and infrastructure errors are never PASS."""
    if infrastructure_error:
        return "ERROR"
    if evidence_missing:
        return "NOT_EVALUATED"
    normalized = str(state or "").upper()
    if normalized not in _WORST_RANK:
        return "ERROR"
    return normalized


def rollup_state(states: Iterable[str]) -> str:
    """Song status is the worst item. An empty run is not a pass."""
    ranks = []
    for state in states:
        normalized = str(state or "").upper()
        ranks.append(_WORST_RANK.get(normalized, 0))
    if not ranks:
        return "NOT_EVALUATED"
    worst = min(ranks)
    for name, rank in _WORST_RANK.items():
        if rank == worst:
            return name
    return "ERROR"


def build_record(identity: Mapping[str, Any], *, detector_version: str,
                 category: str, reason_code: str, state: str,
                 severity: str = "info", start_ms: int | None = None,
                 end_ms: int | None = None, evidence: Mapping[str, Any] | None = None,
                 recommended_action: str = "none",
                 processing_time_ms: int = 0,
                 evidence_missing: bool = False,
                 infrastructure_error: bool = False) -> dict[str, Any]:
    """One shadow finding. Does not mutate lyrics, timings, or delivery state."""
    final_state = coerce_state(
        state, evidence_missing=evidence_missing,
        infrastructure_error=infrastructure_error,
    )
    if final_state == "ERROR":
        severity = "critical"
    elif final_state == "NOT_EVALUATED":
        severity = "info"
    elif severity not in _SEVERITY_RANK:
        severity = "info"
    start = _ms(start_ms)
    end = _ms(end_ms)
    if start is not None and end is not None and end < start:
        end = start
    return {
        "schema": SCHEMA,
        "job_id": _text(identity.get("job_id"), 64),
        "delivery_id": _delivery(identity.get("delivery_id")),
        "asset_hash": _text(identity.get("asset_hash"), 80) or None,
        "pipeline_version": _text(identity.get("pipeline_version"), 64) or "unknown",
        "renderer_version": _text(identity.get("renderer_version"), 64) or "unknown",
        "detector_version": _text(detector_version, 32),
        "gate": "A",
        "category": _text(category, 40),
        "reason_code": _text(reason_code, 80),
        "start_ms": start,
        "end_ms": end,
        "severity": severity,
        "state": final_state,
        "evidence": dict(evidence or {}),
        "confidence_calibration_status": _text(
            identity.get("confidence_calibration_status"), 80,
        ) or "uncalibrated",
        "recommended_action": _text(recommended_action, 120) or "none",
        "incremental_cost_usd": 0.0,
        "processing_time_ms": max(0, int(processing_time_ms or 0)),
    }


def cap_actionable(items: list[dict], *, limit: int | None = None) -> tuple[list[dict], int]:
    """Keep every non-alert row and the top-N REVIEW/WARN findings.

    Song rollup must be computed on the full list before this cap. Dropped
    rows are noise, not a change of state.
    """
    bound = top_n_limit() if limit is None else max(1, int(limit))
    alerts = [item for item in items if item.get("state") in {"REVIEW", "WARN"}]
    rest = [item for item in items if item.get("state") not in {"REVIEW", "WARN"}]
    alerts.sort(key=lambda item: (
        _SEVERITY_RANK.get(str(item.get("severity") or ""), 9),
        item.get("start_ms") if isinstance(item.get("start_ms"), int) else 10**12,
        str(item.get("reason_code") or ""),
    ))
    kept = alerts[:bound]
    return rest + kept, max(0, len(alerts) - len(kept))


def song_document(identity: Mapping[str, Any], items: list[dict], *,
                  suppressed_count: int = 0,
                  extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    state = rollup_state(item.get("state") for item in items)
    # Capping must not hide a worse state that was only present in a dropped
    # alert: callers pass the pre-cap state when they cap first. Recompute
    # from the stored rows and let ``extra['song_state']`` override when the
    # caller already rolled up the full set.
    document = {
        "schema": SCHEMA,
        "shadow": True,
        "mutates_output": False,
        "job_id": _text(identity.get("job_id"), 64),
        "delivery_id": _delivery(identity.get("delivery_id")),
        "asset_hash": _text(identity.get("asset_hash"), 80) or None,
        "pipeline_version": _text(identity.get("pipeline_version"), 64) or "unknown",
        "renderer_version": _text(identity.get("renderer_version"), 64) or "unknown",
        "gate": "A",
        "song_state": state,
        "items": items,
        "alert_count": sum(1 for item in items if item.get("state") in {"REVIEW", "WARN"}),
        "suppressed_count": int(suppressed_count or 0),
        "incremental_cost_usd": 0.0,
        "confidence_calibration_status": _text(
            identity.get("confidence_calibration_status"), 80,
        ) or "uncalibrated",
    }
    if extra:
        for key, value in extra.items():
            if key != "items":
                document[key] = value
    if document.get("song_state") not in _WORST_RANK:
        document["song_state"] = state
    return document


def _ms(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number < 0:
        return 0
    return number


def _delivery(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any, limit: int) -> str:
    return str(value if value is not None else "")[:limit]
