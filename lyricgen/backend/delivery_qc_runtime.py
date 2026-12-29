"""Persisted final-render Delivery QC orchestration.

This is the product loop boundary: the transcription engine supplies evidence,
the encoded asset is inspected, the editor records decisions, and approval may
be gated.  Observe mode is deliberately non-blocking.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from uuid import uuid4
from typing import Any, Mapping, Sequence

from delivery_background_qc import (
    CONTENT_CODES as BACKGROUND_CONTENT_CODES,
    LETTERBOX_CODES as BACKGROUND_LETTERBOX_CODES,
    build_background_issues,
)
from delivery_media_qc import inspect_delivery_media
from delivery_ocr import inspect_rendered_text, select_identity_observation
from delivery_preflight import build_delivery_preflight, frame_timecode


SCHEMA_VERSION = "genly-delivery-qc-runtime-v1"

MANDATORY_REVIEW_CHECKS = (
    ("UMG_BLACK_BARS", "Sin franjas negras", "Confirmar 16:9 full screen sin bandas negras."),
    ("UMG_BACKGROUND_TEXT", "Fondo sin texto ni logos", "Revisar el fondo antes/debajo de la letra y confirmar que no contiene texto, logos, marcas o palabras generadas."),
    ("UMG_SCENE_CHANGE", "Sin cambios de escena", "Confirmar movimiento ambiental sutil, continuo y sin cortes o transiciones bruscas."),
    ("UMG_LUMINANCE_STABLE", "Iluminación estable", "Comparar inicio, medio y fin; confirmar que no hay salto de luminancia, temperatura ni día/noche."),
    ("UMG_MOBILE_CONTRAST", "Contraste legible en mobile", "Revisar el video en proporción mobile y confirmar legibilidad y contraste de toda la letra."),
    ("UMG_LYRIC_NOT_LATE", "Ninguna línea entra tarde", "Escuchar el audio específico completo y confirmar que cada línea entra al inicio del canto o apenas antes."),
    ("UMG_TITLE_METADATA", "Título coincide con metadata", "Confirmar coincidencia entre planilla, metadata y title card."),
    ("UMG_IMAGE_NOT_STRETCHED", "Imagen sin estirar", "Confirmar proporción nativa/reencuadre sin deformación ni estiramiento."),
)

# Reports generated before the evidence-based checklist was introduced did
# not persist ``result_status`` or ``manual_verification_required``. Keep
# their stable UMG codes review-only when read by the approval gate, otherwise
# an old generic reminder would be misclassified as an objective failure.
LEGACY_MANUAL_CHECK_CODES = frozenset(
    code for code, _summary, _description in MANDATORY_REVIEW_CHECKS
)

# A finding's severity describes its risk; its result describes what the
# detector actually established.  Keeping both lets the UI distinguish an
# unsigned human check from an objectively failed render.
CHECK_DEFINITIONS = (
    ("media_container", "Archivo de video válido", "ffprobe", {
        "MEDIA_ASSET_MISSING", "MEDIA_PROBE_FAILED", "MEDIA_VIDEO_STREAM_MISSING",
    }),
    ("media_audio", "Pista de audio presente", "ffprobe", {"MEDIA_AUDIO_STREAM_MISSING"}),
    ("media_duration", "Duración consistente", "ffprobe", {
        "MEDIA_DURATION_INVALID", "MEDIA_DURATION_MISMATCH",
    }),
    ("media_delivery_spec", "Perfil técnico de entrega", "ffprobe", {
        "MEDIA_WIDTH_MISMATCH", "MEDIA_HEIGHT_MISMATCH", "MEDIA_CODEC_MISMATCH",
        "MEDIA_PIX_FMT_MISMATCH", "MEDIA_FPS_MISMATCH",
    }),
    ("metadata_title", "Título coincide con metadata", "metadata_vs_render_manifest", {
        "METADATA_TITLE_MISMATCH", "OCR_TITLE_MISMATCH",
    }),
    ("metadata_artist", "Artista coincide con metadata", "metadata_vs_render_manifest", {
        "METADATA_ARTIST_MISMATCH", "OCR_ARTIST_MISMATCH",
    }),
    ("metadata_version", "Versión coincide con metadata", "metadata_vs_render_manifest", {
        "METADATA_VERSION_MISMATCH",
    }),
    ("timeline", "Timeline de letras válida", "timeline_invariants", {
        "INVALID_LYRIC_RANGE", "LYRIC_OUTSIDE_ASSET", "LYRIC_OVERLAP",
    }),
    ("lyrics_quality", "Texto y calidad de transcripción", "transcription_quality_v6", {
        "UPSTREAM_QUALITY_REVIEW", "REFERENCE_TEXT_UNATTESTED",
        "REFERENCE_TIMELINE_INCOMPLETE", "LYRIC_ORTHOGRAPHY_MISMATCH",
        "LYRIC_TOKEN_TYPO", "LYRIC_TERMINAL_PERIOD",
        "LYRIC_REPEAT_INCONSISTENCY", "LYRIC_FRAGMENTATION",
        "LYRIC_END_BEFORE_WORD_END",
    }),
    ("ocr_title", "Texto visible del title card", "final_frame_ocr", {"OCR_TITLE_MISMATCH"}),
    ("ocr_lyrics", "Texto visible de las letras", "final_frame_ocr", {"OCR_LYRIC_MISMATCH"}),
    # Background findings (delivery_background_qc). Omitted from the checklist
    # entirely when DELIVERY_QC_BACKGROUND_MODE=off.
    ("background_content", "Fondo sin armas, sangre, cuerpos, marcas ni rótulos",
     "background_validator", set(BACKGROUND_CONTENT_CODES)),
    ("background_letterbox", "Sin bordes negros", "background_letterbox_scan",
     set(BACKGROUND_LETTERBOX_CODES)),
)
_BACKGROUND_CHECK_IDS = frozenset({"background_content", "background_letterbox"})


def mandatory_reviewer_issues() -> list[dict[str, Any]]:
    """Return unsigned checks as review requirements, not false failures.

    ``severity=FAIL`` is retained for compatibility with existing persisted
    reports and analytics.  ``result_status=REVIEW`` is the authoritative
    meaning: the video has not failed this check; a reviewer still has to sign
    it before a batch delivery is considered fully reviewed.
    """
    return [{
        "code": code,
        "severity": "FAIL",
        "result_status": "REVIEW",
        "category": "umg_manual_checklist",
        "summary": summary,
        "description": description,
        "seconds": [0.0],
        "detector": "mandatory_signed_reviewer_checklist",
        "confidence": 1.0,
        "auto_fixable": False,
        "manual_verification_required": True,
        # The reviewer can still sign this reminder, but an unsigned generic
        # checklist is not evidence that the video failed.
        "blocking": False,
    } for code, summary, description in MANDATORY_REVIEW_CHECKS]


def effective_delivery_qc_mode() -> str:
    mode = os.environ.get("DELIVERY_QC_MODE", "off").strip().lower()
    return mode if mode in {"off", "observe", "enforce"} else "off"


def _staging_umg_campaign_review_bypass_enabled(job: Any) -> bool:
    """Existing campaign-scoped review bypass, also used by preflight bypass."""
    if os.environ.get("ENVIRONMENT", "").strip().lower() != "staging":
        return False
    if os.environ.get("DELIVERY_QC_UMG_STAGING_REVIEW_BYPASS", "").strip().lower() not in {
        "1", "true", "yes", "on",
    }:
        return False
    campaign_id = str(getattr(job, "campaign_id", "") or "").strip()
    allowed_campaigns = {
        value.strip()
        for value in os.environ.get(
            "DELIVERY_QC_UMG_STAGING_REVIEW_BYPASS_CAMPAIGN_IDS", "",
        ).split(",")
        if value.strip()
    }
    expires_at_raw = os.environ.get(
        "DELIVERY_QC_UMG_STAGING_REVIEW_BYPASS_UNTIL_UTC", "",
    ).strip()
    try:
        expires_at = datetime.fromisoformat(expires_at_raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    if expires_at.tzinfo is None or datetime.now(timezone.utc) >= expires_at:
        return False
    return bool(campaign_id and campaign_id in allowed_campaigns)


def staging_umg_manual_review_bypass_enabled(job: Any) -> bool:
    """Skip manual reminders in staging for an expiring campaign or job scope.

    The job scope is deliberately separate from the legacy campaign scope:
    enabling it must not inherit that campaign's broader preflight bypass.
    Fresh QC and objective FAIL checks remain mandatory for the job scope.
    """
    if _staging_umg_campaign_review_bypass_enabled(job):
        return True
    if os.environ.get("ENVIRONMENT", "").strip().lower() != "staging":
        return False
    if os.environ.get("DELIVERY_QC_UMG_STAGING_REVIEW_BYPASS", "").strip().lower() not in {
        "1", "true", "yes", "on",
    }:
        return False
    try:
        scope = json.loads(os.environ.get("DELIVERY_QC_UMG_STAGING_REVIEW_BYPASS_JOB_SCOPE", ""))
        campaign_id = str(scope["campaign_id"]).strip()
        job_ids = scope["job_ids"]
        expires_at = datetime.fromisoformat(str(scope["until_utc"]).replace("Z", "+00:00"))
    except (ValueError, TypeError, KeyError, AttributeError):
        return False
    if not isinstance(job_ids, list) or not 1 <= len(job_ids) <= 5:
        return False
    now = datetime.now(timezone.utc)
    if expires_at.tzinfo is None or not now < expires_at <= now + timedelta(hours=2):
        return False
    return bool(
        campaign_id
        and campaign_id == str(getattr(job, "campaign_id", "") or "").strip()
        and str(getattr(job, "job_id", "") or "").strip() in job_ids
    )


def staging_umg_preflight_bypass_enabled(job: Any) -> bool:
    """Opt into skipping the UMG preflight gate for one staging campaign.

    This broader emergency bypass requires the existing campaign allowlist and
    expiry, plus its own explicit switch. It never affects production or other
    campaigns. Independent approval/publication requirements remain enforced
    by their owning routes.
    """
    if not _staging_umg_campaign_review_bypass_enabled(job):
        return False
    return os.environ.get("DELIVERY_QC_UMG_STAGING_PREFLIGHT_BYPASS", "").strip().lower() in {
        "1", "true", "yes", "on",
    }


def segments_hash(segments: Sequence[Mapping[str, Any]]) -> str:
    from transcription_quality import segments_hash as quality_segments_hash
    return quality_segments_hash([dict(row) for row in segments if isinstance(row, Mapping)])


def _issue_id(issue: Mapping[str, Any]) -> str:
    if issue.get("issue_id"):
        return str(issue["issue_id"])
    payload = {
        "code": issue.get("code"), "actual": issue.get("actual"),
        "expected": issue.get("expected"), "seconds": issue.get("seconds"),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _normalise_issue(issue: Mapping[str, Any], *, fps: float) -> dict[str, Any]:
    row = dict(issue)
    seconds = row.get("seconds")
    if not isinstance(seconds, list):
        seconds = [float(row.get("seconds") or 0)]
    row["seconds"] = seconds
    row.setdefault("timecodes", [frame_timecode(value, fps) for value in seconds])
    if not row["timecodes"]:
        row["timecodes"] = [frame_timecode(value, fps) for value in seconds]
    row.setdefault("timecode", row["timecodes"][0] if row["timecodes"] else "00:00:00:00")
    row.setdefault("frequency", "ISOLATED")
    row.setdefault("occurrence_count", max(1, len(seconds)))
    row.setdefault("status", "OPEN")
    row.setdefault("severity", "WARN")
    row.setdefault("category", "other")
    row.setdefault("confidence", 1.0)
    if row.get("result_status") not in {"PASS", "FAIL", "REVIEW", "NOT_RUN"}:
        row["result_status"] = "REVIEW" if row.get("manual_verification_required") or row.get("severity") != "FAIL" else "FAIL"
    row.setdefault("blocking", bool(row.get("result_status") == "FAIL" or row.get("manual_verification_required")))
    row["issue_id"] = _issue_id(row)
    return row


def _merge_prior_decisions(
    issues: list[dict[str, Any]], previous: Mapping[str, Any] | None,
    *, artifact_sha256: str | None = None, input_identity: dict | None = None,
    same_source: bool | None = None, same_visual: bool | None = None,
) -> list[dict[str, Any]]:
    prior = {
        str(row.get("issue_id")): row
        for row in ((previous or {}).get("issues") or []) if isinstance(row, Mapping)
    }
    # Preserve decisions when rechecking exactly the same artifact and inputs,
    # never merely because the detector's issue ID stayed the same. Legacy
    # reports without this evidence cannot attest a new/rebuilt render.
    same_artifact = bool(
        artifact_sha256 and (previous or {}).get("artifact_sha256") == artifact_sha256
    )
    for issue in issues:
        if not same_artifact:
            continue
        old = prior.get(str(issue.get("issue_id")))
        is_manual = bool(issue.get("manual_verification_required"))
        same_inputs = bool(input_identity and (previous or {}).get("input_identity") == input_identity)
        if (is_manual and same_visual is False) or (not is_manual and (same_source is False or not same_inputs)):
            continue
        if is_manual and old and old.get("status") == "RESOLVED_MANUAL":
            decision = old.get("operator_decision")
            if not isinstance(decision, Mapping) or decision.get("decision") != "resolved_manual" or not decision.get("user_id"):
                continue
        # A human cannot waive an objective FAIL. It must disappear from the
        # freshly inspected render before publication can continue.
        if _issue_result_status(issue) == "FAIL" and issue.get("blocking", True):
            continue
        ignored = {'status', 'operator_decision'}
        same_finding = old and {k: v for k, v in old.items() if k not in ignored} == {
            k: v for k, v in issue.items() if k not in ignored}
        if same_finding and old.get("status") in {"ACKNOWLEDGED", "REJECTED", "RESOLVED_MANUAL"}:
            issue["status"] = old["status"]
            issue["operator_decision"] = deepcopy(old.get("operator_decision") or {})
    return issues


def _artifact_sha256(video_path: str) -> str | None:
    """Stream the local QC input; missing evidence never preserves a waiver."""
    try:
        digest = hashlib.sha256()
        with open(video_path, "rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _issue_result_status(issue: Mapping[str, Any]) -> str:
    value = str(issue.get("result_status") or "").upper()
    if value in {"PASS", "FAIL", "REVIEW", "NOT_RUN"}:
        return value
    if str(issue.get("code") or "") in LEGACY_MANUAL_CHECK_CODES:
        return "REVIEW"
    return "REVIEW" if issue.get("manual_verification_required") or issue.get("severity") != "FAIL" else "FAIL"


def _check_status(rows: Sequence[Mapping[str, Any]]) -> str:
    """Collapse findings for one detector into one honest check result."""
    if any(row.get("status") == "OPEN" and _issue_result_status(row) == "FAIL" for row in rows):
        return "FAIL"
    if any(row.get("status") == "OPEN" and _issue_result_status(row) == "REVIEW" for row in rows):
        return "REVIEW"
    return "PASS"


def _check_evidence(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Combine detector evidence without treating a list as dict pairs."""
    evidence = []
    for row in rows:
        value = row.get("evidence")
        if isinstance(value, Mapping):
            evidence.append(deepcopy(dict(value)))
        elif isinstance(value, list):
            evidence.extend(deepcopy(dict(item)) for item in value if isinstance(item, Mapping))
    return evidence


def _build_check_results(
    *,
    issues: Sequence[Mapping[str, Any]],
    media: Mapping[str, Any],
    ocr: Mapping[str, Any],
    quality: Mapping[str, Any],
    spec: Mapping[str, Any],
    rendered: Mapping[str, Any],
    background: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Build the operator-facing checklist from actual detector evidence.

    A check is PASS only when its detector ran and found no issue.  Disabled,
    unavailable, or uncalibrated detectors are explicitly NOT_RUN so their
    absence can never look like a clean result.
    """
    background = background or {"mode": "off"}
    rows = list(issues)
    results: list[dict[str, Any]] = []
    media_probe = media.get("probe") or {}
    ocr_observations = list(ocr.get("observations") or [])
    ocr_abstentions = list(ocr.get("abstentions") or [])
    quality_verdict = str(quality.get("decision") or quality.get("verdict") or "").strip().lower()

    for check_id, label, detector, codes in CHECK_DEFINITIONS:
        if check_id in _BACKGROUND_CHECK_IDS and background.get("mode") == "off":
            continue
        matched = [row for row in rows if str(row.get("code")) in codes]
        status = _check_status(matched)
        reason = ""
        if check_id == "background_content" and not matched and not background.get("validator_extended"):
            status, reason = "NOT_RUN", (
                "Este fondo se validó sin las categorías extendidas "
                "(arma, sangre, cuerpo, rótulo)."
            )
        elif check_id == "background_letterbox" and not matched and not (
            background.get("render_scan") or {}
        ).get("ran"):
            status, reason = "NOT_RUN", "No se pudo medir el render para buscar bordes negros."
        elif check_id == "media_delivery_spec" and not spec:
            status, reason = "NOT_RUN", "No se definió un perfil técnico para comparar."
        elif check_id == "metadata_title" and not matched and not rendered.get("rendered_title"):
            status, reason = "NOT_RUN", "No hubo texto de title card para comparar."
        elif check_id == "metadata_artist" and not matched and not rendered.get("rendered_artist"):
            status, reason = "NOT_RUN", "No hubo texto de artista para comparar."
        elif check_id == "metadata_version" and not matched and not spec.get("version"):
            status, reason = "NOT_APPLICABLE", "La especificación de entrega no exige una versión visible."
        elif check_id == "metadata_version" and not matched and not rendered.get("rendered_version"):
            status, reason = "NOT_RUN", "La especificación exige versión, pero no hay evidencia visible para compararla."
        elif check_id in {"ocr_title", "ocr_lyrics"}:
            kinds = {"title"} if check_id == "ocr_title" else {"lyric"}
            qualified = []
            for row in ocr_observations:
                try:
                    confidence = float(row.get("confidence") or 0)
                except (TypeError, ValueError):
                    confidence = 0
                if str(row.get("kind")) in kinds and str(row.get("text") or "").strip() and confidence >= .92:
                    qualified.append(row)
            if not qualified and not matched:
                status = "NOT_RUN"
                reason = (ocr_abstentions[0].get("reason") if ocr_abstentions else "OCR sin texto legible con confianza suficiente")
        elif check_id == "lyrics_quality" and not quality_verdict and not matched:
            # Deterministic timeline/text checks still ran, but the upstream
            # quality verdict itself was not supplied by the transcription
            # engine.
            status, reason = "NOT_RUN", "El motor de calidad no entregó un veredicto."
        elif check_id in {"media_container", "media_audio", "media_duration"} and not media_probe and not matched:
            status, reason = "NOT_RUN", "No hubo un probe técnico disponible."
        results.append({
            "check_id": check_id,
            "label": label,
            "status": status,
            "detector": detector,
            "blocking": status == "FAIL" or any(
                row.get("manual_verification_required") and row.get("status") == "OPEN"
                for row in matched
            ),
            "issue_ids": [str(row.get("issue_id")) for row in matched if row.get("issue_id")],
            "evidence": _check_evidence(matched),
            "reason": reason,
        })

    for code, summary, description in MANDATORY_REVIEW_CHECKS:
        # The title metadata check is already represented by the evidence-based
        # ``metadata_title`` result above. Keeping the generic UMG reminder in
        # this checklist produced two rows with the same label and confused
        # reviewers about which one was authoritative.
        if code == "UMG_TITLE_METADATA":
            continue
        matched = [row for row in rows if row.get("code") == code]
        # These are always present for batch reports.  Their REVIEW status is
        # intentional: they are awaiting an operator's visual attestation,
        # while the gate remains reserved for objective failures.
        results.append({
            "check_id": code.lower(), "label": summary,
            "status": "REVIEW" if any(row.get("status") == "OPEN" for row in matched) else "PASS",
            "detector": "mandatory_signed_reviewer_checklist", "blocking": False,
            "issue_ids": [str(row.get("issue_id")) for row in matched if row.get("issue_id")],
            "evidence": [], "reason": description if matched else "No se ejecutó este check.",
        })
    return results


def refresh_check_results(report: Mapping[str, Any]) -> dict[str, Any]:
    """Refresh check badges after a reviewer resolves one finding."""
    row = dict(report)
    checks = [dict(item) for item in (row.get("checks") or []) if isinstance(item, Mapping)]
    if not checks:
        return row
    issues = {
        str(item.get("issue_id")): item
        for item in (row.get("issues") or []) if isinstance(item, Mapping)
    }
    for check in checks:
        matched = [issues[issue_id] for issue_id in check.get("issue_ids") or [] if issue_id in issues]
        if not matched:
            continue
        check["status"] = _check_status(matched)
        check["blocking"] = check["status"] == "FAIL"
    row["checks"] = checks
    check_summary = {
        "total": len(checks),
        **{
            status.lower(): sum(item.get("status") == status for item in checks)
            for status in ("PASS", "FAIL", "REVIEW", "NOT_RUN", "NOT_APPLICABLE")
        },
    }
    row["check_summary"] = check_summary
    blocking_checks = [item for item in checks if item.get("blocking") and item.get("status") in {"FAIL", "REVIEW"}]
    row["decision"] = "BLOCK" if blocking_checks else "REVIEW" if check_summary["review"] or check_summary["not_run"] else "PASS"
    return row


def approval_gate(
    report: Mapping[str, Any] | None,
    mode: str | None = None,
    *,
    require_manual_review: bool = False,
) -> dict[str, Any]:
    actual_mode = mode or effective_delivery_qc_mode()
    if require_manual_review:
        actual_mode = "enforce"
    acoustic_required = bool(isinstance(report, Mapping) and (report.get("acoustic") or {}).get("required"))
    if acoustic_required:
        actual_mode = "enforce"
    if actual_mode != "enforce":
        return {"blocked": False, "can_approve": True, "reason": "observe_only"}
    if not report or report.get("status") != "COMPLETE":
        return {"blocked": True, "can_approve": False, "reason": "fresh_preflight_required"}
    open_rows = [row for row in report.get("issues") or [] if row.get("status") == "OPEN"]
    blocking_fail = [
        row for row in report.get("issues") or []
        if _issue_result_status(row) == "FAIL" and row.get("blocking", True)
    ]
    if blocking_fail:
        return {
            "blocked": True, "can_approve": False,
            "reason": "open_fail", "issue_ids": [row["issue_id"] for row in blocking_fail if row.get("issue_id")],
        }
    review = [row for row in open_rows if _issue_result_status(row) == "REVIEW" and row.get("blocking")]
    acoustic_pending = [row for row in open_rows if acoustic_required
                        and str(row.get("code") or "").startswith("ACOUSTIC_")
                        and row.get("requires_recorded_review")]
    if acoustic_pending:
        return {"blocked": True, "can_approve": False, "reason": "acoustic_review_required",
                "issue_ids": [row["issue_id"] for row in acoustic_pending if row.get("issue_id")]}
    if require_manual_review:
        manual = [row for row in report.get("issues") or [] if row.get("manual_verification_required") or str(row.get("code") or "") in LEGACY_MANUAL_CHECK_CODES]
        missing = sorted(LEGACY_MANUAL_CHECK_CODES - {str(row.get("code") or "") for row in manual})
        pending = [row for row in manual if row.get("status") != "RESOLVED_MANUAL" or not isinstance(row.get("operator_decision"), Mapping) or row["operator_decision"].get("decision") != "resolved_manual" or not row["operator_decision"].get("user_id")]
        if review or missing or pending:
            return {"blocked": True, "can_approve": False, "reason": "manual_review_required" if not review else "review_required", "issue_ids": [row["issue_id"] for row in (review + pending) if row.get("issue_id")], "missing_checks": missing}
    open_review = [row for row in open_rows if _issue_result_status(row) == "REVIEW"]
    if open_review:
        return {
            "blocked": False, "can_approve": True,
            "reason": "review_recommended",
            "issue_ids": [row["issue_id"] for row in open_review],
        }
    return {"blocked": False, "can_approve": True, "reason": "all_findings_resolved"}


def is_umg_delivery_job(job: Any) -> bool:
    keys = getattr(job, "s3_keys", None)
    keys = keys if isinstance(keys, Mapping) else {}
    return (
        str(getattr(job, "delivery_profile", "") or "").lower() in {"umg", "both"}
        or bool(getattr(job, "umg_spec", None))
        or bool(getattr(job, "prores_ready", False))
        or bool(keys.get("umg_master") or keys.get("umg_short"))
        or str(getattr(job, "workload_class", "interactive") or "interactive") == "batch"
    )


def qc_input_fingerprint(job: Any) -> str:
    return delivery_qc_source_fingerprint(job)


def _stable_fingerprint(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def delivery_qc_visual_fingerprint(job: Any) -> str:
    return _stable_fingerprint({
        "job_id": getattr(job, "job_id", None),
        "segments_revision": getattr(job, "segments_revision", 0),
        "segments_hash": segments_hash(getattr(job, "segments_json", None) or []),
        "edit_count": getattr(job, "edit_count", 0),
        "completed_at": getattr(job, "completed_at", None),
        "artist": getattr(job, "artist", None), "title": getattr(job, "song_title", None),
        "render_params": getattr(job, "render_params", None),
        "scene_plan": getattr(job, "scene_plan", None),
        "background_key": getattr(job, "background_key", None),
    })


# Observaciones del quality gate. No cambian el video ni la letra, y no
# deben invalidar un preflight ya firmado (un scan en shadow o un override
# escrito al publicar).
_QC_OBSERVATION_KEYS = (
    "background_sensitivity_cache",
    "quality_gate_background",
    "quality_gate_overrides",
)


def _quality_for_qc_fingerprint(quality: Any) -> Any:
    if not isinstance(quality, dict):
        return quality
    if not any(key in quality for key in _QC_OBSERVATION_KEYS):
        return quality
    return {key: value for key, value in quality.items() if key not in _QC_OBSERVATION_KEYS}


def delivery_qc_source_fingerprint(job: Any) -> str:
    return _stable_fingerprint({
        "visual": delivery_qc_visual_fingerprint(job),
        "audio_revision": getattr(job, "audio_revision", 0),
        "audio_sha256": getattr(job, "input_audio_sha256", None),
        "spec": getattr(job, "umg_spec", None),
        "quality": _quality_for_qc_fingerprint(getattr(job, "transcription_quality", None)),
        "filename": getattr(job, "filename", None),
        "workload_class": getattr(job, "workload_class", "interactive"),
        "mode": effective_delivery_qc_mode(),
    })


def staging_delivery_gates_off() -> bool:
    """Staging-only kill switch: delivery QC/preflight never blocks anything.

    Staging writes to the live portal database, so this is an explicit,
    reversible operator decision (env var), never a code default, and it is
    inert anywhere ENVIRONMENT is not exactly "staging" (production included).
    Reports are still generated and shown; they just stop gating.
    """
    if os.environ.get("ENVIRONMENT", "").strip().lower() != "staging":
        return False
    return os.environ.get("DELIVERY_QC_STAGING_GATES_OFF", "").strip().lower() in {"1", "true", "yes", "on"}


def delivery_gates_off_reason() -> str | None:
    """Why the delivery QC/preflight gate is switched off right now, or None.

    * ``DELIVERY_QC_GATES_OFF`` works in ANY environment, production included. It
      exists so a promotion can keep the behaviour production had before this
      gate existed, until the QC redesign is ready. It is an explicit operator
      decision (env var, default off), reported in /health, never a code default.
    * ``DELIVERY_QC_STAGING_GATES_OFF`` is the older switch and only acts when
      ENVIRONMENT is exactly "staging".

    Reports are still generated and shown; they just stop gating.
    """
    if os.environ.get("DELIVERY_QC_GATES_OFF", "").strip().lower() in {"1", "true", "yes", "on"}:
        return "delivery_gates_off"
    if staging_delivery_gates_off():
        return "staging_delivery_gates_off"
    return None


def delivery_gates_off() -> bool:
    return delivery_gates_off_reason() is not None


def delivery_readiness_gate(job: Any, report: Mapping[str, Any] | None, *, for_umg_delivery: bool = False) -> dict[str, Any]:
    """QC readiness plus a read-only official-lyrics / background preview.

    The preview does not change ``blocked``. Publishers call
    ``quality_gate_lyrics.enforce_publication`` so a QC override cannot skip
    an unresolved official lyric. ``can_approve`` does go false when that
    lyric block is on, so the change-request list can warn before the click.
    """
    from quality_gate_lyrics import attach_publication_preview
    return attach_publication_preview(
        job, _delivery_readiness_core(job, report, for_umg_delivery=for_umg_delivery),
    )


def _delivery_readiness_core(job: Any, report: Mapping[str, Any] | None, *, for_umg_delivery: bool = False) -> dict[str, Any]:
    gates_off = delivery_gates_off_reason()
    if gates_off:
        return {
            "blocked": False, "can_approve": True,
            "reason": gates_off,
            "gates_off": True,
            "staging_gates_off": gates_off == "staging_delivery_gates_off",
            "staging_preflight_bypass": True,
            "staging_manual_review_bypass": True,
        }
    required = for_umg_delivery or is_umg_delivery_job(job)
    if required and staging_umg_preflight_bypass_enabled(job):
        return {
            "blocked": False, "can_approve": True,
            "reason": "staging_preflight_bypass",
            "staging_preflight_bypass": True,
            "staging_manual_review_bypass": True,
        }
    if required:
        if str(getattr(job, "status", "")) not in {"pending_review", "done", "rejected"} or not report or report.get("status") != "COMPLETE":
            return {"blocked": True, "can_approve": False, "reason": "fresh_preflight_required"}
        if report.get("source_fingerprint") != delivery_qc_source_fingerprint(job):
            return {"blocked": True, "can_approve": False, "reason": "fresh_preflight_required"}
    bypass_manual_review = required and staging_umg_manual_review_bypass_enabled(job)
    gate = approval_gate(
        report, "enforce" if required else None,
        require_manual_review=required and not bypass_manual_review,
    )
    if bypass_manual_review:
        normal_gate = approval_gate(report, "enforce", require_manual_review=True)
        if normal_gate.get("blocked") and not gate.get("blocked"):
            gate["staging_manual_review_bypass"] = True
            gate["reason"] = "staging_manual_review_bypass"
    return gate


def mark_delivery_qc_stale(report: Mapping[str, Any] | None, *, revision: int, reason: str) -> dict[str, Any]:
    row = deepcopy(dict(report or {}))
    row.update({
        "schema_version": row.get("schema_version") or SCHEMA_VERSION,
        "status": "STALE", "stale_reason": reason,
        "segments_revision": int(revision),
        "stale_at": datetime.now(timezone.utc).isoformat(),
    })
    row["approval"] = approval_gate(row)
    return row


def build_runtime_report(
    *,
    job: Any,
    video_path: str,
    segments: Sequence[Mapping[str, Any]],
    previous: Mapping[str, Any] | None = None,
    ocr_callback=None,
    mode_override: str | None = None,
) -> dict[str, Any]:
    artifact_before = _artifact_sha256(video_path)
    mode = mode_override or (
        "enforce" if getattr(job, "workload_class", "interactive") == "batch"
        else effective_delivery_qc_mode()
    )
    quality = job.transcription_quality if isinstance(job.transcription_quality, Mapping) else {}
    duration = None
    try:
        duration = float(((quality.get("metrics") or {}).get("audio_duration_s")))
    except (TypeError, ValueError):
        pass
    spec = dict(job.umg_spec or {}) if isinstance(job.umg_spec, Mapping) else {}
    umg_ocr_enabled = None
    if is_umg_delivery_job(job):
        umg_ocr_enabled = os.environ.get("DELIVERY_QC_UMG_OCR_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"}
    media = inspect_delivery_media(video_path, expected_duration=duration, expected={
        key: spec.get(key) for key in ("width", "height", "fps", "codec", "pix_fmt") if spec.get(key) is not None
    })
    ocr = inspect_rendered_text(
        video_path, metadata={"artist": job.artist, "title": job.song_title},
        segments=segments, ocr_callback=ocr_callback, enabled=umg_ocr_enabled,
    )
    background_issues, background_meta = build_background_issues(job, video_path)
    ocr_observations = ocr.get("observations") or []
    title_ocr = select_identity_observation(
        ocr_observations, metadata={"title": job.song_title, "artist": job.artist}, field="title",
    )
    artist_ocr = select_identity_observation(
        ocr_observations, metadata={"title": job.song_title, "artist": job.artist}, field="artist",
    )
    def trusted_ocr_text(observation):
        if not isinstance(observation, Mapping) or not str(observation.get("text") or "").strip():
            return None
        try:
            confidence = float(observation.get("confidence") or 0)
        except (TypeError, ValueError):
            return None
        return str(observation["text"]).strip() if confidence >= .92 else None
    fps = float((media.get("probe") or {}).get("video", {}).get("fps") or spec.get("fps") or 30)
    base = build_delivery_preflight(
        metadata={"artist": job.artist, "title": job.song_title},
        segments=segments, approved_lyrics=None, reference_trusted=False,
        asset={
            "filename": job.filename, "duration": (media.get("probe") or {}).get("duration") or duration,
        },
        quality=quality, fps=fps,
    )

    current_hash = segments_hash(segments)
    repair_shadow = quality.get("delivery_repair_shadow") if isinstance(quality, Mapping) else None
    repair_bound = bool(
        isinstance(repair_shadow, Mapping)
        and repair_shadow.get("segments_hash") == current_hash
        and (repair_shadow.get("reference_attestation") or {}).get("allow_vocabulary_reconciliation")
    )
    shadow_issues = []
    repair_actions = []
    candidate_segments = []
    if repair_bound:
        shadow_issues = ((repair_shadow.get("before_preflight") or {}).get("issues") or [])
        repair_actions = list(repair_shadow.get("actions") or [])
        candidate_segments = list(repair_shadow.get("candidate_segments") or [])

    all_rows = (
        list(base.get("issues") or [])
        + list(media.get("issues") or [])
        + list(ocr.get("issues") or [])
        + list(background_issues)
        + list(shadow_issues)
        + mandatory_reviewer_issues()
    )
    _quality_verdict = str(quality.get("decision") or quality.get("verdict") or "").strip().lower()
    if _quality_verdict in {"unsafe", "fail", "blocked", "review_required"} and not any(
        str(row.get("code") or "").startswith("UPSTREAM_QUALITY") for row in all_rows
    ):
        all_rows.append({
            "code": "UPSTREAM_QUALITY_REVIEW",
            "severity": "FAIL" if _quality_verdict in {"unsafe", "fail", "blocked"} else "WARN",
            "category": "transcription_quality",
            "summary": "La calidad de transcripción requiere revisión",
            "description": "Revisar las ventanas inseguras del motor antes de aprobar la entrega.",
            "seconds": [0.0], "detector": "transcription_quality_v6",
            "confidence": 1.0, "auto_fixable": False,
        })
    deduped: dict[str, dict[str, Any]] = {}
    for item in all_rows:
        row = _normalise_issue(item, fps=fps)
        deduped[row["issue_id"]] = row
    artifact_sha256 = _artifact_sha256(video_path)
    if artifact_sha256 != artifact_before:
        raise RuntimeError('delivery_qc_artifact_changed')
    input_identity = {
        "segments_hash": current_hash,
        "segments_revision": int(job.segments_revision or 0),
        "audio_revision": int(getattr(job, "audio_revision", 0) or 0),
        "audio_sha256": str(getattr(job, "input_audio_sha256", "") or ""),
        "artist": job.artist, "title": job.song_title, "spec": spec,
        "quality": deepcopy(quality), "filename": getattr(job, 'filename', None),
        "mode": mode, "qc_schema": SCHEMA_VERSION,
    }
    job_input_fingerprint = qc_input_fingerprint(job)
    source_fingerprint = delivery_qc_source_fingerprint(job)
    visual_fingerprint = delivery_qc_visual_fingerprint(job)
    issues = _merge_prior_decisions(list(deduped.values()), previous,
        artifact_sha256=artifact_sha256, input_identity=input_identity,
        same_source=bool(previous and previous.get("source_fingerprint") == source_fingerprint),
        same_visual=bool(previous and previous.get("visual_fingerprint") == visual_fingerprint))
    issues.sort(key=lambda row: ({"FAIL": 0, "WARN": 1}.get(row.get("severity"), 2), (row.get("seconds") or [0])[0]))
    checks = _build_check_results(
        issues=issues, media=media, ocr=ocr, quality=quality, spec=spec,
        # OCR is pixel evidence, not a deterministic render manifest. The OCR
        # checks above remain visible; absent manifest metadata is NOT_RUN.
        rendered={
            "rendered_title": trusted_ocr_text(title_ocr),
            "rendered_artist": trusted_ocr_text(artist_ocr),
        },
        background=background_meta,
    )
    check_summary = {
        "total": len(checks),
        **{
            status.lower(): sum(row.get("status") == status for row in checks)
            for status in ("PASS", "FAIL", "REVIEW", "NOT_RUN", "NOT_APPLICABLE")
        },
    }
    open_rows = [row for row in issues if row.get("status") == "OPEN"]
    summary = {
        "issue_count": len(issues), "open_count": len(open_rows),
        # ``severity`` describes risk; ``result_status`` describes what the
        # detector actually established.  Manual reminders retain FAIL
        # severity for old analytics but must not inflate real-failure counts.
        "fail_count": sum(_issue_result_status(row) == "FAIL" for row in open_rows),
        "warn_count": sum(_issue_result_status(row) == "REVIEW" for row in open_rows),
        "segment_count": len(segments),
    }
    blocking_checks = [row for row in checks if row.get("blocking") and row.get("status") in {"FAIL", "REVIEW"}]
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "mode": mode, "status": "COMPLETE",
        "report_id": uuid4().hex,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "segments_revision": int(job.segments_revision or 0),
        "segments_hash": current_hash,
        "artifact_sha256": artifact_sha256,
        "input_identity": input_identity,
        "job_input_fingerprint": job_input_fingerprint,
        "source_fingerprint": source_fingerprint,
        "visual_fingerprint": visual_fingerprint,
        "render_identity": {"path_basename": os.path.basename(video_path), "edit_count": int(job.edit_count or 0), "sha256": artifact_sha256},
        "decision": "BLOCK" if blocking_checks else "REVIEW" if check_summary["review"] or check_summary["not_run"] else "PASS",
        "summary": summary, "check_summary": check_summary,
        "checks": checks, "issues": issues,
        "lyric_observation": base["lyric_observation"],
        # Missing automation is explicit in each check as NOT_RUN. It can no
        # longer masquerade as a failed video or silently become a pass.
        "abstentions": [],
        "detector_diagnostics": (
            list(base.get("abstentions") or [])
            + list(media.get("abstentions") or [])
            + list(ocr.get("abstentions") or [])
        ),
        "technical": media.get("probe") or {},
        "ocr": {"sample_count": len(ocr.get("observations") or [])},
        "repairs": {
            "reference_bound": repair_bound, "actions": repair_actions,
            "candidate_segments": candidate_segments,
            "safe_action_ids": [str(row.get("action_id")) for row in repair_actions if row.get("status") == "APPLIED"],
        },
    }
    report["approval"] = delivery_readiness_gate(
        job, report,
        for_umg_delivery=(mode_override == "enforce" or is_umg_delivery_job(job)),
    )
    return report


def qc_input_identity(job, *, include_quality=True):
    from delivery_freshness import render_fingerprint
    return (render_fingerprint(job), getattr(job, "segments_revision", 0),
            segments_hash(getattr(job, "segments_json", None) or []), getattr(job, "audio_revision", 0),
            getattr(job, "input_audio_sha256", None), deepcopy(getattr(job, "umg_spec", None)), getattr(job, "artist", None), getattr(job, "song_title", None),
            deepcopy(getattr(job, "transcription_quality", None)) if include_quality else None,
            getattr(job, "filename", None), getattr(job, "workload_class", "interactive"),
            (getattr(job, "s3_keys", None) or {}).get('video') if isinstance(getattr(job, "s3_keys", None), dict) else None,
            effective_delivery_qc_mode())


def _quality_gate_c_enabled() -> bool:
    """Shadow Gate C. Off unless enabled, and QUALITY_GATE_C_KILL always wins."""
    flags = {"1", "true", "yes", "on", "shadow"}
    if os.environ.get("QUALITY_GATE_C_KILL", "").strip().lower() in flags:
        return False
    return os.environ.get("QUALITY_GATE_C_ENABLED", "").strip().lower() in flags


def _attach_quality_gate_shadow(report: dict[str, Any], *, job: Any, video_path: str,
                                segments: Sequence[Mapping[str, Any]]) -> None:
    """Attach Gate C findings. Shadow mode cannot change approval or issues.

    The scan only reads the encoded MP4 that Delivery QC was already given.
    OCR stays unwired: this path never passes a callback and never calls Gemini.
    """
    if not _quality_gate_c_enabled():
        return
    preserved = {
        key: deepcopy(report[key])
        for key in ("approval", "decision", "issues", "checks", "summary", "check_summary", "status", "mode")
        if key in report
    }
    try:
        from quality_gate_c import run_gate_c
        quality = getattr(job, "transcription_quality", None)
        quality = quality if isinstance(quality, Mapping) else {}
        windows = quality.get("unsafe_windows")
        report["quality_gate"] = run_gate_c(
            video_path=video_path,
            segments=list(segments or []),
            job_id=str(getattr(job, "job_id", "") or ""),
            delivery_id=getattr(job, "delivery_id", None),
            asset_hash=report.get("artifact_sha256"),
            pipeline_version=str(quality.get("pipeline_release") or "unknown"),
            renderer_version=str(quality.get("renderer_version") or "unknown"),
            flagged_windows=list(windows) if isinstance(windows, list) else [],
            ocr_callback=None,
        )
    except Exception as exc:
        try:
            from quality_gate_c import infrastructure_error_bundle
            report["quality_gate"] = infrastructure_error_bundle(
                exc,
                job_id=str(getattr(job, "job_id", "") or ""),
                asset_hash=report.get("artifact_sha256"),
            )
        except Exception:
            report["quality_gate"] = {
                "schema": "genly.quality_gate.v1",
                "gate": "C",
                "mode": "shadow",
                "blocking": False,
                "state": "ERROR",
                "incremental_cost_usd": 0.0,
                "items": [{
                    "schema": "genly.quality_gate.v1",
                    "gate": "C",
                    "state": "ERROR",
                    "reason_code": "infrastructure_error",
                    "severity": "critical",
                    "incremental_cost_usd": 0.0,
                    "blocking": False,
                }],
            }
    for key, value in preserved.items():
        report[key] = value


def run_delivery_qc_for_job(job_id: str, video_path: str, *, segments=None,
                            expected_input=None, expected_source_fingerprint=None,
                            mode_override=None, force=False,
                            retry_quality_change=False) -> dict[str, Any] | None:
    """Persist QC only while its inputs and prior review still match."""
    from database import Job, SessionLocal
    from types import SimpleNamespace
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.job_id == job_id).with_for_update().first()
        if job is None:
            return None
        if expected_input is not None and qc_input_identity(job) != expected_input:
            raise RuntimeError('delivery_qc_input_changed')
        if expected_source_fingerprint is not None and delivery_qc_source_fingerprint(job) != expected_source_fingerprint:
            return None
        # Contractual batch QC cannot be disabled by the global interactive
        # rollout flag. Interactive jobs retain the existing off switch.
        if not force and mode_override is None and (
            str(job.workload_class or "interactive") != "batch"
            and effective_delivery_qc_mode() == "off"
        ):
            return None
        rows = list(segments if segments is not None else (job.segments_json or []))
        previous = deepcopy(job.delivery_qc) if isinstance(job.delivery_qc, Mapping) else None
        can_retry = retry_quality_change and expected_input is None and expected_source_fingerprint is None
        stable_inputs = (qc_input_identity(job, include_quality=False), delivery_qc_visual_fingerprint(job))
        initial_artifact = None
        while True:
            expected = qc_input_identity(job)
            snapshot = SimpleNamespace(**{name: deepcopy(getattr(job, name, None)) for name in (
                'artist', 'song_title', 'filename', 'status', 'umg_spec', 'segments_revision',
                'edit_count', 'transcription_quality', 'workload_class',
                'audio_revision', 'input_audio_sha256', 'delivery_profile', 'prores_ready',
                's3_keys', 'segments_json', 'render_params', 'scene_plan', 'background_key',
                'job_id', 'previous_versions', 'completed_at', 'validation_result')})
            db.rollback()
            report = build_runtime_report(
                job=snapshot, video_path=video_path, segments=rows, previous=previous, mode_override=mode_override,
            )
            artifact = report.get("artifact_sha256")
            if initial_artifact is not None and artifact != initial_artifact:
                raise RuntimeError('delivery_qc_input_changed')
            from delivery_acoustic_qc import build_acoustic_checks
            acoustic, acoustic_issues = build_acoustic_checks(snapshot, rows, video_path)
            if acoustic:
                report["acoustic"] = acoustic
                report["issues"].extend(_normalise_issue(item, fps=30.0) for item in acoustic_issues)
                report["summary"]["issue_count"] = len(report["issues"])
                report["summary"]["open_count"] = sum(item.get("status") == "OPEN" for item in report["issues"])
                report["summary"]["fail_count"] = sum(item.get("status") == "OPEN" and _issue_result_status(item) == "FAIL" for item in report["issues"])
                report["summary"]["warn_count"] = sum(item.get("status") == "OPEN" and _issue_result_status(item) == "REVIEW" for item in report["issues"])
                report["approval"] = delivery_readiness_gate(
                    snapshot, report,
                    for_umg_delivery=(mode_override == "enforce" or is_umg_delivery_job(snapshot)),
                )
            # Shadow only: findings ride on the report and cannot move the gate.
            _attach_quality_gate_shadow(report, job=snapshot, video_path=video_path, segments=rows)
            job = db.query(Job).filter(Job.job_id == job_id).populate_existing().with_for_update().first()
            if job is None:
                raise RuntimeError('delivery_qc_input_changed')
            if job.delivery_qc != previous:
                # A concurrent human decision/recheck wins over this stale run.
                raise RuntimeError('delivery_qc_review_changed')
            current_inputs = (qc_input_identity(job, include_quality=False), delivery_qc_visual_fingerprint(job))
            if current_inputs != stable_inputs:
                raise RuntimeError('delivery_qc_input_changed')
            if expected == qc_input_identity(job):
                job.delivery_qc = report
                db.commit()
                return report
            # A quality worker may finish during final-render QC. Recalculate
            # once using the fresh evidence and the exact same encoded file.
            if not can_retry or not artifact:
                raise RuntimeError('delivery_qc_input_changed')
            initial_artifact = artifact
            can_retry = False
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
