"""Findings for schema ``genly.quality_gate.v1``.

Shadow gates emit this shape and do not change a render. ``ERROR`` and
``NOT_EVALUATED`` are never rewritten as ``PASS``. A song inherits the worst
state of its findings: a skipped detector does not look like a clean pass.
"""
from __future__ import annotations

import hashlib
import os
from typing import Any

SCHEMA = "genly.quality_gate.v1"
STATES = ("PASS", "WARN", "REVIEW", "NOT_EVALUATED", "ERROR")

# Higher is worse. NOT_EVALUATED outranks PASS on purpose.
_RANK = {"PASS": 0, "NOT_EVALUATED": 1, "WARN": 2, "REVIEW": 3, "ERROR": 4}
_SEVERITY = {
    "PASS": "info",
    "WARN": "warn",
    "REVIEW": "review",
    "NOT_EVALUATED": "info",
    "ERROR": "critical",
}


def normalize_state(state: str | None) -> str:
    """Return a legal state. Anything unrecognized is ``ERROR``, never ``PASS``."""
    text = str(state or "").strip().upper()
    if text in _RANK:
        return text
    return "ERROR"


def worst_state(states: list[str] | tuple[str, ...]) -> str:
    """The song's state. An empty list was not evaluated."""
    if not states:
        return "NOT_EVALUATED"
    legal = [normalize_state(s) for s in states]
    return max(legal, key=lambda s: _RANK[s])


def _flag(name: str, *, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() not in ("0", "false", "off", "no")


def gate_b_enabled() -> bool:
    """Master kill switch. Default on (shadow). ``GENLY_QUALITY_GATE_B=0`` stops it."""
    return _flag("GENLY_QUALITY_GATE_B", default=True)


def detector_enabled(code: str) -> bool:
    """Per-detector kill switch. ``code`` is ``B_ASS``, ``B_PROF``, ``B_CAP`` or ``B_LB``."""
    if not gate_b_enabled():
        return False
    return _flag(f"GENLY_QUALITY_GATE_{code}", default=True)


def asset_hash(text: str) -> str:
    digest = hashlib.sha256((text or "").encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def finding(
    *,
    category: str,
    reason_code: str,
    state: str,
    detector_version: str,
    evidence: dict | None = None,
    job_id: str = "",
    delivery_id: Any = None,
    asset_hash_value: str = "",
    start_ms: int | None = None,
    end_ms: int | None = None,
    recommended_action: str = "none",
    processing_time_ms: int = 0,
) -> dict:
    """One v1 finding. The ``state`` field is stored as given after validation."""
    legal = normalize_state(state)
    return {
        "schema": SCHEMA,
        "job_id": str(job_id or ""),
        "delivery_id": delivery_id,
        "asset_hash": asset_hash_value or "",
        "pipeline_version": str(os.environ.get("GENLY_PIPELINE_VERSION", "unknown"))[:64],
        "renderer_version": str(os.environ.get("GENLY_RENDERER_VERSION", "unknown"))[:64],
        "detector_version": detector_version,
        "gate": "B",
        "category": category,
        "reason_code": reason_code[:80],
        "start_ms": start_ms,
        "end_ms": end_ms,
        "severity": _SEVERITY[legal],
        "state": legal,
        "evidence": evidence or {},
        "confidence_calibration_status": "uncalibrated",
        "recommended_action": (recommended_action or "none")[:120],
        "incremental_cost_usd": 0.0,
        "processing_time_ms": int(processing_time_ms),
    }


def report(
    findings: list[dict],
    *,
    job_id: str = "",
    delivery_id: Any = None,
    asset_hash_value: str = "",
    processing_time_ms: int = 0,
) -> dict:
    """Roll a list of findings up to one shadow report. Does not rewrite states."""
    state = worst_state([f.get("state", "") for f in findings])
    return {
        "schema": SCHEMA,
        "gate": "B",
        "state": state,
        "job_id": str(job_id or ""),
        "delivery_id": delivery_id,
        "asset_hash": asset_hash_value or "",
        "findings": findings,
        "incremental_cost_usd": 0.0,
        "processing_time_ms": int(processing_time_ms),
    }
