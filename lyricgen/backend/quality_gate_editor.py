"""Shadow Gate A hook for editor checkpoints.

The save has already been accepted by the time this runs. A detector error
is logged and swallowed. Segments, approval, and delivery state are not
modified here.
"""
from __future__ import annotations

import logging

from quality_gate_a import (
    _SAVE_REASONS, asset_hash_of, build_gate_a, calibration_status_of,
    identity_for,
)

logger = logging.getLogger("genly.quality_gate")

_EDITOR_DETECTORS = (
    "A-EVIDENCE", "A-REG", "A-WT", "A-VOC", "A-REP", "A-REF", "A-ALERTS",
)


def observe_editor_checkpoint(db, job, *, document=None, reason: str,
                              previous_segments, segments,
                              revision: int) -> bool:
    """Record a shadow gate for one editor save. Never raises. Returns whether
    a new document was stored."""
    try:
        if reason not in _SAVE_REASONS or job is None:
            return False
        from quality_rollout import detector_enabled
        if not any(detector_enabled(code) for code in ("A-REG", "A-WT", "A-REF", "A-VOC", "A-REP")):
            return False
        quality = dict(getattr(job, "transcription_quality", None) or {})
        reference = _reference_text(quality)
        words, independent = _attested_words(previous_segments or segments, document)
        from quality_gate_evidence import fresh_coverage_metrics
        metrics = fresh_coverage_metrics(
            segments, words=words, independent_words=independent,
            previous=quality.get("metrics") if isinstance(quality.get("metrics"), dict) else {},
        )
        identity = identity_for(
            job, calibration=calibration_status_of(quality),
            asset_hash=asset_hash_of(getattr(job, "input_audio_sha256", None)),
        )
        gate = build_gate_a(
            identity=identity, segments=segments,
            previous_segments=previous_segments, reference_text=reference,
            asr_words=words, metrics=metrics,
            evidence_evaluation={
                "state": _evaluation_state(metrics),
                "reason": metrics.get("evidence_reason"),
                "voiced_gaps_measured": metrics.get("voiced_gaps_measured"),
            },
            save_reason=reason, detectors=_EDITOR_DETECTORS,
        )
        previous_gate = quality.get("quality_gate") if isinstance(quality.get("quality_gate"), dict) else {}
        gate = _keep_window_item(previous_gate, gate)
        fingerprint = _fingerprint(gate, reason, revision)
        if previous_gate.get("editor_fingerprint") == fingerprint:
            return False
        gate["editor_fingerprint"] = fingerprint
        gate["editor_checkpoint"] = reason
        gate["editor_revision"] = int(revision or 0)
        quality["quality_gate"] = gate
        # Evidence status is shadow metadata. The legacy decision stays.
        quality["evidence_evaluation"] = {
            "state": _evaluation_state(metrics),
            "reason": metrics.get("evidence_reason"),
            "voiced_gaps_measured": bool(metrics.get("voiced_gaps_measured")),
        }
        # A signed delivery report fingerprints the whole transcription_quality
        # blob. Writing the shadow document onto a still-fresh report would
        # block publication. The ledger keeps the finding either way.
        if not _signed_delivery_fingerprint_matches(job):
            job.transcription_quality = quality
        _ledger(db, job, gate)
        return True
    except Exception as exc:
        logger.warning(
            "[QUALITY-GATE] editor shadow abstained error_type=%s",
            type(exc).__name__,
        )
        return False


def _signed_delivery_fingerprint_matches(job) -> bool:
    """True when a COMPLETE delivery QC report still matches this job.

    Shadow findings must not be the write that makes that report stale.
    """
    report = getattr(job, "delivery_qc", None)
    if not isinstance(report, dict) or report.get("status") != "COMPLETE":
        return False
    signed = report.get("source_fingerprint")
    if not signed:
        return False
    try:
        from delivery_qc_runtime import delivery_qc_source_fingerprint
        return delivery_qc_source_fingerprint(job) == signed
    except Exception:
        return True


def _keep_window_item(previous_gate: dict, gate: dict) -> dict:
    """Editor saves do not re-buy consensus windows. Keep the prior shadow row."""
    from quality_gate_schema import rollup_state
    kept = [
        item for item in (previous_gate.get("items") or [])
        if str(item.get("detector_version") or "").startswith("A-WINDOWS@")
    ]
    if not kept:
        return gate
    items = kept + list(gate.get("items") or [])
    gate = dict(gate)
    gate["items"] = items
    gate["song_state"] = rollup_state(item.get("state") for item in items)
    return gate


def _evaluation_state(metrics: dict) -> str:
    status = str(metrics.get("evidence_status") or "")
    if status == "error":
        return "ERROR"
    if status == "available":
        return "AVAILABLE"
    return "NOT_EVALUATED"


def _reference_text(quality: dict) -> str:
    try:
        from language_review import reference_text_of
        return reference_text_of(quality)
    except Exception:
        hypothesis = quality.get("reference_hypothesis") if isinstance(quality, dict) else None
        if isinstance(hypothesis, dict):
            return str(hypothesis.get("reference_text") or "")
        return ""


def _attested_words(segments, document) -> tuple[list, list]:
    try:
        from quality_jobs import _attested_asr_context
        evidence = getattr(document, "machine_evidence", None) if document is not None else None
        context = _attested_asr_context(segments or [], evidence)
        return list(context.get("_asr_words") or []), list(context.get("_independent_asr_words") or [])
    except Exception:
        return [], []


def _fingerprint(gate: dict, reason: str, revision: int) -> str:
    import hashlib
    import json
    payload = {
        "reason": reason,
        "revision": int(revision or 0),
        "song_state": gate.get("song_state"),
        "reasons": sorted(
            str(item.get("reason_code") or "") for item in (gate.get("items") or [])
        ),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _ledger(db, job, gate: dict) -> None:
    if db is None:
        return
    from quality_shadow import record_quality_gate
    record_quality_gate(db, job, gate)
