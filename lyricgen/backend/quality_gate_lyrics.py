"""Publication stop for unresolved official-lyrics findings.

``enforce`` (the staging default) refuses to approve, publish, bulk-publish
or pass delivery QC while a Gate A official-lyrics finding is still open:
a reference phrase that is missing, a reference that disagrees with the
master, a missing chorus, or any other REVIEW row tied to the official lyrics.

A person can fix the lyric (the next check recomputes from the current
segments) or override that exact finding with a mandatory reason. The
override stores who, when and why on the job and in the product-event ledger.
It does not cover a new finding. A reason of a few letters or only
punctuation is rejected: it does not explain the override.

A human line review of this exact editor revision wins over A-REF and A-REP:
those findings stay visible as warnings and do not block. If the lyric
changed after that review, only findings that were not already present in
the reviewed text may block. A Gemini or otherwise unattested reference
never hard-blocks on its own.

``NOT_EVALUATED`` and ``ERROR`` are visible warnings. They are not rewritten
as PASS and they do not block. Blocking on "we could not look" would stop
songs that have no official lyric pasted, and treating those states as PASS
would hide a detector that did not run. The reviewer still sees them.

``QUALITY_GATE_LYRICS_MODE=shadow`` returns every official-lyrics detector to
shadow without a code deploy. Production stays shadow unless that env, or the
per-detector flag, is set to ``enforce`` on purpose.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("genly.quality_gate")

OVERRIDE_EVENT = "quality_gate_override_v1"
_ADVISORY = {"NOT_EVALUATED", "ERROR"}
_BLOCKING_REASONS = {
    "missing_reference_phrase",
    "reference_audio_version_mismatch",
    "missing_repetition",
}
_LYRICS_CATEGORIES = {"reference_phrase", "reference_version", "repetition"}
_UNTRUSTED_REASONS = {
    "reference_contains_unmatched_passage",
    "global_structure_not_attested",
}


class OfficialLyricsBlocked(Exception):
    def __init__(self, detail: dict, status_code: int = 409):
        super().__init__(detail.get("code") or "official_lyrics_unresolved")
        self.detail = detail
        self.status_code = status_code


def publication_view(job: Any, *, scan_background: bool = False,
                     vision=None, loader=None) -> dict:
    """Fresh official-lyrics decision plus the background detector.

    Lyrics are recomputed from the current segments (no paid call). The
    background scan is optional and cached by asset.
    """
    lyrics = _lyrics_section(job)
    background = _background_section(
        job, scan=scan_background, vision=vision, loader=loader,
    )
    lyrics_blocked = bool(lyrics["blocked"])
    background_blocked = bool(background.get("blocked"))
    if lyrics_blocked:
        code = "official_lyrics_unresolved"
    elif background_blocked:
        code = "sensitive_background_unresolved"
    else:
        code = None
    messages = []
    if lyrics_blocked:
        messages.append(lyrics["message"])
    elif lyrics["items"] and _any_enforce_shadow(lyrics):
        messages.append(lyrics["message"])
    if background_blocked:
        messages.append(_background_block_message(background))
    warnings = list(lyrics["warnings"]) + list(background.get("warnings") or [])
    blocking_keys = list(lyrics["blocking_keys"])
    if background_blocked and background.get("asset_hash"):
        blocking_keys.extend(
            f"background|{background.get('asset_hash')}|{item.get('reason_code')}"
            for item in background.get("alerts") or []
        )
    return {
        "blocked": lyrics_blocked or background_blocked,
        "code": code,
        "message": "\n".join(part for part in messages if part),
        "blocking_keys": blocking_keys,
        "official_lyrics": lyrics,
        "background": background,
        "warnings": warnings,
        "alerts": list(lyrics["items"]) + list(background.get("alerts") or []),
    }


def enforce_publication(db, job, user: dict | None, *, override: bool = False,
                        override_reason: str = "", background_override: bool = False,
                        background_override_reason: str = "", path: str = "publish",
                        scan_background: bool = True, vision=None, loader=None) -> dict:
    """Raise when publication must stop. Record an override when one is given."""
    view = publication_view(
        job, scan_background=scan_background, vision=vision, loader=loader,
    )
    if not view["blocked"]:
        return view
    lyrics_blocked = bool(view["official_lyrics"]["blocked"])
    background_blocked = bool(view["background"].get("blocked"))
    # Each scope needs its own explicit override. A lyrics reason never
    # excuses a sensitive background, and the other way around.
    if (lyrics_blocked and not override) or (background_blocked and not background_override):
        raise OfficialLyricsBlocked(_detail(view))
    recorded = []
    if lyrics_blocked:
        reason = str(override_reason or "").strip()
        if not reason:
            raise OfficialLyricsBlocked(_reason_required("official_lyrics"), status_code=422)
        if not _publish_reason_is_enough(reason):
            raise OfficialLyricsBlocked(_reason_too_short("official_lyrics"), status_code=422)
        recorded.append(_record_override(
            db, job, user, reason=reason, path=path, scope="official_lyrics",
            item_keys=view["official_lyrics"]["blocking_keys"],
        ))
    if background_blocked:
        reason = str(background_override_reason or "").strip()
        if not reason:
            raise OfficialLyricsBlocked(_reason_required("sensitive_background"), status_code=422)
        keys = [
            f"background|{view['background'].get('asset_hash')}|{item.get('reason_code')}"
            for item in view["background"].get("alerts") or []
        ]
        recorded.append(_record_override(
            db, job, user, reason=reason, path=path, scope="sensitive_background",
            item_keys=keys,
        ))
    released = publication_view(job, scan_background=False, vision=vision, loader=loader)
    released["recorded_overrides"] = [row for row in recorded if row]
    return released


def raise_http(exc: OfficialLyricsBlocked):
    from fastapi import HTTPException
    raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None


def split_jobs(db, jobs: list, user: dict | None, *, override: bool, reason: str,
               background_override: bool, background_reason: str,
               job_ids: set[str] | None, path: str, scan_budget: int | None = None,
               background_job_ids: set[str] | None = None) -> dict:
    """Split a batch into songs that may go out and songs that must stay back."""
    from quality_gate_background import background_mode
    budget = _scan_budget() if scan_budget is None else max(0, int(scan_budget))
    blocked, overrides, warnings = [], {}, []
    for job in jobs:
        scan = budget > 0 and _needs_scan(job)
        if scan and background_mode() != "off":
            budget -= 1
        try:
            view = publication_view(job, scan_background=scan)
        except Exception as exc:
            logger.warning(
                "[QUALITY-GATE] publication view failed error_type=%s",
                type(exc).__name__,
            )
            warnings.append({
                "job_id": getattr(job, "job_id", None),
                "state": "ERROR",
                "message": "El control de calidad no pudo completarse. No se toma como aprobado.",
            })
            continue
        for warning in view["warnings"]:
            warnings.append({"job_id": getattr(job, "job_id", None), **_public_warning(warning)})
        for alert in view["background"].get("alerts") or []:
            if not view["background"].get("blocked"):
                warnings.append({
                    "job_id": getattr(job, "job_id", None),
                    "state": "REVIEW",
                    "message": alert.get("message") or "El fondo pide una mirada.",
                })
        if not view["blocked"]:
            continue
        job_id = getattr(job, "job_id", None)
        # Cada alcance elige sus canciones. La lista de la letra no limita el fondo.
        lyrics_selected = job_ids is None or job_id in job_ids
        background_selected = background_job_ids is None or job_id in background_job_ids
        lyrics_ok = not view["official_lyrics"]["blocked"] or (
            override and lyrics_selected and str(reason or "").strip()
        )
        background_ok = not view["background"].get("blocked") or (
            background_override and background_selected and str(background_reason or "").strip()
        )
        if lyrics_ok and background_ok and (override or background_override):
            try:
                enforce_publication(
                    db, job, user,
                    override=bool(override and view["official_lyrics"]["blocked"]),
                    override_reason=reason,
                    background_override=bool(background_override and view["background"].get("blocked")),
                    background_override_reason=background_reason,
                    path=path, scan_background=False,
                )
            except OfficialLyricsBlocked as exc:
                blocked.append(_entry(job, view, exc.detail))
                continue
            overrides[job.job_id] = {
                "reason": str(reason or background_reason or "").strip()[:1000],
                "user_id": (user or {}).get("id"),
                "item_keys": list(view["blocking_keys"]),
                "asset_hash": view["background"].get("asset_hash"),
            }
            continue
        blocked.append(_entry(job, view, _detail(view)))
    return {"blocked": blocked, "overrides": overrides, "warnings": warnings}


def worker_block(job, intent: dict | None) -> dict | None:
    """Re-check one batch row. None means the song may be published."""
    try:
        view = publication_view(job, scan_background=True)
    except Exception as exc:
        logger.warning(
            "[QUALITY-GATE] worker view failed error_type=%s", type(exc).__name__,
        )
        return {
            "blocked": False,
            "warnings": [{
                "state": "ERROR",
                "message": "El control de calidad no pudo completarse. No se toma como aprobado.",
            }],
        }
    if not view["blocked"]:
        return {
            "blocked": False,
            "warnings": [_public_warning(item) for item in view["warnings"]]
            + [
                {"state": "REVIEW", "message": item.get("message")}
                for item in (view["background"].get("alerts") or [])
                if not view["background"].get("blocked")
            ],
        }
    stored = (intent or {}).get("lyrics_gate_override") or {}
    covered = set(stored.get("item_keys") or [])
    reason = str(stored.get("reason") or "").strip()
    if reason and set(view["blocking_keys"]).issubset(covered):
        return {"blocked": False, "warnings": []}
    detail = _detail(view)
    return {
        "blocked": True,
        "code": detail["code"],
        "message": detail["message"][:500],
    }


def attach_publication_preview(job, gate: dict) -> dict:
    """Add the lyrics/background view to a delivery-QC gate without scanning.

    Does not change ``blocked``: that field belongs to the pre-existing QC
    gate, and publishers still call ``enforce_publication`` so a QC admin
    override cannot skip the official lyric. ``can_approve`` does follow the
    official-lyrics block, so the change-request panel can warn before the
    click instead of discovering the refusal in the 409.
    """
    merged = dict(gate or {})
    try:
        view = publication_view(job, scan_background=False)
    except Exception as exc:
        logger.warning(
            "[QUALITY-GATE] preview failed error_type=%s", type(exc).__name__,
        )
        merged["official_lyrics"] = {
            "blocked": False, "mode": "shadow", "items": [],
            "warnings": [{
                "state": "ERROR",
                "message": "El control de letra oficial falló y no se toma como aprobado.",
            }],
        }
        merged["background_sensitivity"] = {
            "blocked": False, "mode": "shadow", "state": "ERROR",
            "alerts": [], "warnings": [{
                "state": "ERROR",
                "message": "El control del fondo falló y no se toma como aprobado.",
            }],
        }
        return merged
    merged["official_lyrics"] = view["official_lyrics"]
    merged["background_sensitivity"] = view["background"]
    if view["official_lyrics"].get("blocked"):
        merged["can_approve"] = False
    return merged


def _lyrics_section(job) -> dict:
    from quality_rollout import detector_mode

    ref_mode = detector_mode("A-REF")
    rep_mode = detector_mode("A-REP")
    if ref_mode == "off" and rep_mode == "off":
        return {
            "blocked": False, "mode": "off", "items": [], "warnings": [],
            "blocking_keys": [], "message": "",
        }
    items = _official_items(job)
    review = _review_context(job) if _reference_can_hard_block(job) else None
    visible, warnings, blocking_keys = [], [], []
    for item in items:
        code = _detector_of(item)
        if code is None:
            continue
        mode = detector_mode(code)
        if mode == "off":
            continue
        state = str(item.get("state") or "").upper()
        if state in _ADVISORY:
            warnings.append(_public_item(item))
            continue
        if not _raw_would_block(item):
            continue
        if not _would_block(item, job, review):
            warnings.append(_public_item(item))
            continue
        if _covered(job, _item_key(item), "official_lyrics"):
            continue
        public = _public_item(item)
        visible.append(public)
        if mode == "enforce":
            blocking_keys.append(_item_key(item))
    blocked = bool(blocking_keys)
    mode = "enforce" if "enforce" in {ref_mode, rep_mode} else "shadow"
    if ref_mode != rep_mode and "off" not in {ref_mode, rep_mode}:
        mode = "mixed"
    message = ""
    if visible:
        lines = " ".join(item["message"] for item in visible)
        if blocked:
            message = (
                "No se puede publicar: la letra oficial tiene pendientes. "
                f"{lines} Corregí la letra o publicá igual con un motivo."
            )
        else:
            message = f"La letra oficial tiene un aviso (no frena la publicación). {lines}"
    return {
        "blocked": blocked,
        "mode": mode,
        "items": visible,
        "warnings": warnings,
        "blocking_keys": blocking_keys,
        "message": message,
    }


def _official_items(job) -> list[dict]:
    segments = getattr(job, "segments_json", None)
    if not isinstance(segments, list) or not segments:
        stored = _stored_items(job)
        if stored:
            return stored
        from quality_rollout import detector_mode
        code = "A-REF" if detector_mode("A-REF") != "off" else "A-REP"
        return [_synthetic("NOT_EVALUATED", "lyrics_unavailable", "reference_phrase", code)]
    try:
        return _recompute(job, segments)
    except Exception as exc:
        logger.warning(
            "[QUALITY-GATE] lyrics recompute failed error_type=%s", type(exc).__name__,
        )
        stored = _stored_items(job)
        if stored:
            return stored
        return [_synthetic("ERROR", "lyrics_recompute_failed", "reference_phrase", "A-REF")]


def _recompute(job, segments) -> list[dict]:
    from quality_gate_a import (
        asset_hash_of, build_gate_a, calibration_status_of, identity_for,
    )
    from quality_gate_editor import _attested_words, _reference_text

    quality = getattr(job, "transcription_quality", None)
    quality = quality if isinstance(quality, dict) else {}
    try:
        words, _independent = _attested_words(segments, None)
    except Exception:
        words = []
    gate = build_gate_a(
        identity=identity_for(
            job, calibration=calibration_status_of(quality),
            asset_hash=asset_hash_of(getattr(job, "input_audio_sha256", None)),
        ),
        segments=segments,
        reference_text=_reference_text(quality),
        asr_words=words,
        metrics=quality.get("metrics") if isinstance(quality.get("metrics"), dict) else {},
        detectors=("A-REF", "A-REP"),
    )
    return [item for item in (gate.get("items") or []) if isinstance(item, dict)]


def _stored_items(job) -> list[dict]:
    quality = getattr(job, "transcription_quality", None)
    gate = quality.get("quality_gate") if isinstance(quality, dict) else None
    if not isinstance(gate, dict):
        return []
    return [
        item for item in (gate.get("items") or [])
        if isinstance(item, dict) and _detector_of(item)
    ]


def _background_section(job, *, scan: bool, vision, loader) -> dict:
    from quality_gate_background import preview_job, scan_job

    try:
        view = scan_job(job, vision=vision, loader=loader) if scan else preview_job(job)
    except Exception as exc:
        logger.warning(
            "[QUALITY-GATE] background section failed error_type=%s",
            type(exc).__name__,
        )
        return {
            "mode": "shadow", "state": "ERROR", "blocked": False,
            "alerts": [], "warnings": [{
                "state": "ERROR",
                "message": "El control del fondo falló y no se toma como aprobado.",
            }],
            "incremental_cost_usd": 0.0, "asset_hash": None, "items": [],
        }
    if view.get("blocked"):
        asset = view.get("asset_hash")
        alerts = []
        for item in view.get("alerts") or []:
            key = f"background|{asset}|{item.get('reason_code')}"
            if _covered(job, key, "sensitive_background"):
                continue
            alerts.append(item)
        view = dict(view)
        view["alerts"] = alerts
        view["blocked"] = bool(alerts)
    return view


def _detector_of(item: dict) -> str | None:
    version = str(item.get("detector_version") or "")
    if version.startswith("A-REP"):
        return "A-REP"
    if version.startswith("A-REF"):
        return "A-REF"
    category = str(item.get("category") or "")
    if category == "repetition":
        return "A-REP"
    if category in {"reference_phrase", "reference_version"}:
        return "A-REF"
    return None


def _raw_would_block(item: dict) -> bool:
    state = str(item.get("state") or "").upper()
    if state in _ADVISORY or state == "PASS":
        return False
    reason = str(item.get("reason_code") or "")
    if reason in _BLOCKING_REASONS:
        return True
    return state == "REVIEW" and str(item.get("category") or "") in _LYRICS_CATEGORIES


def _would_block(item: dict, job=None, review: dict | None = None) -> bool:
    """Whether this finding hard-blocks publication.

    A finding that would otherwise block is only a warning when the reference
    is not independently attested (or still carries an unmatched passage), or
    when a human already approved this lyric. Gemini audio guesses never
    hard-block on their own.
    """
    if not _raw_would_block(item):
        return False
    if job is not None and not _reference_can_hard_block(job):
        return False
    if review and _review_clears(item, review):
        return False
    return True


def _hypothesis(job) -> dict:
    quality = getattr(job, "transcription_quality", None)
    quality = quality if isinstance(quality, dict) else {}
    hypothesis = quality.get("reference_hypothesis")
    return hypothesis if isinstance(hypothesis, dict) else {}


def _attestations(job) -> list[dict]:
    quality = getattr(job, "transcription_quality", None)
    quality = quality if isinstance(quality, dict) else {}
    found = []
    hypothesis = quality.get("reference_hypothesis")
    if isinstance(hypothesis, dict) and isinstance(hypothesis.get("attestation"), dict):
        found.append(hypothesis["attestation"])
    if isinstance(quality.get("reference_attestation"), dict):
        found.append(quality["reference_attestation"])
    return found


def _reference_source_blob(hypothesis: dict) -> str:
    source = hypothesis.get("source")
    if isinstance(source, dict):
        return " ".join(
            str(source.get(key) or "") for key in ("kind", "provider")
        ).lower()
    return str(source or "").lower()


def _reference_can_hard_block(job) -> bool:
    """Official-enough references may block. Audio guesses may not.

    No attestation at all keeps the previous behaviour (a pasted reference
    with no machine report still blocks). A present ``text_status`` other
    than ``independently_attested``, or an attestation that still says the
    reference contains an unmatched passage, downgrades every finding.
    """
    hypothesis = _hypothesis(job)
    blob = _reference_source_blob(hypothesis)
    if "gemini" in blob or "audio_derived" in blob or "audio-derived" in blob:
        return False
    for attestation in _attestations(job):
        status = str(attestation.get("text_status") or "")
        reasons = attestation.get("reasons") or []
        if isinstance(reasons, str):
            reasons = [reasons]
        if not isinstance(reasons, list):
            reasons = []
        if status and status != "independently_attested":
            return False
        if _UNTRUSTED_REASONS.intersection(str(reason) for reason in reasons):
            return False
    return True


def _review_context(job) -> dict:
    """How a human line review limits A-REF / A-REP.

    ``all`` — this editor revision was reviewed: nothing blocks.
    ``diff`` — the lyric moved; only findings absent from the reviewed text block.
    ``warn`` — reviewed, but the old text cannot be diffed: nothing blocks.
    ``none`` — no usable human review.
    """
    hypothesis = _hypothesis(job)
    if hypothesis.get("review_status") != "human_line_review_approved":
        return {"mode": "none", "known": set()}
    try:
        reviewed = int(hypothesis.get("reviewed_editor_revision"))
        current = int(getattr(job, "segments_revision", None))
    except (TypeError, ValueError):
        return {"mode": "warn", "known": set()}
    if reviewed == current:
        return {"mode": "all", "known": set()}
    segments = _reviewed_segments(job, reviewed)
    if not segments:
        return {"mode": "warn", "known": set()}
    try:
        prior = _recompute(job, segments)
    except Exception as exc:
        logger.warning(
            "[QUALITY-GATE] reviewed lyric diff failed error_type=%s",
            type(exc).__name__,
        )
        return {"mode": "warn", "known": set()}
    known = {_finding_key(item) for item in prior if _raw_would_block(item)}
    return {"mode": "diff", "known": known}


def _reviewed_segments(job, revision: int) -> list | None:
    hypothesis = _hypothesis(job)
    snapshot = hypothesis.get("reviewed_segments")
    if isinstance(snapshot, list) and snapshot:
        return snapshot
    try:
        versions = getattr(job, "editor_versions", None)
        rows = list(versions) if versions is not None else []
    except Exception as exc:
        logger.warning(
            "[QUALITY-GATE] reviewed revision lookup failed error_type=%s",
            type(exc).__name__,
        )
        return None
    for row in rows:
        try:
            row_revision = int(getattr(row, "revision", -1))
        except (TypeError, ValueError):
            continue
        if row_revision != revision:
            continue
        segments = getattr(row, "segments", None)
        if isinstance(segments, list) and segments:
            return segments
    return None


def _finding_key(item: dict) -> tuple:
    evidence = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
    return (str(item.get("reason_code") or ""), str(evidence.get("phrase") or ""))


def _review_clears(item: dict, review: dict) -> bool:
    mode = review.get("mode")
    if mode in {"all", "warn"}:
        return True
    if mode == "diff":
        return _finding_key(item) in set(review.get("known") or ())
    return False


def _publish_reason_is_enough(reason: str) -> bool:
    from change_request_workflow import publish_reason_is_enough
    return publish_reason_is_enough(reason)


def _item_key(item: dict) -> str:
    evidence = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
    phrase = str(evidence.get("phrase") or "")
    digest = hashlib.sha256(phrase.encode("utf-8")).hexdigest()[:16] if phrase else ""
    return "|".join([
        str(item.get("reason_code") or ""),
        str(item.get("detector_version") or ""),
        digest,
        "" if item.get("start_ms") is None else str(item.get("start_ms")),
        "" if item.get("end_ms") is None else str(item.get("end_ms")),
    ])


def _covered(job, key: str, scope: str) -> bool:
    quality = getattr(job, "transcription_quality", None)
    rows = quality.get("quality_gate_overrides") if isinstance(quality, dict) else None
    if not isinstance(rows, list):
        return False
    for row in rows:
        if not isinstance(row, dict) or row.get("scope") != scope:
            continue
        if not str(row.get("reason") or "").strip():
            continue
        if key in set(row.get("item_keys") or []):
            return True
    return False


def _record_override(db, job, user, *, reason: str, path: str, scope: str,
                     item_keys: list[str]) -> None:
    keys = [str(key)[:180] for key in item_keys if key]
    if not keys:
        return
    quality = dict(getattr(job, "transcription_quality", None) or {})
    rows = [
        dict(row) for row in (quality.get("quality_gate_overrides") or [])
        if isinstance(row, dict)
    ]
    moment = datetime.now(timezone.utc)
    user_id = (user or {}).get("id")
    rows.append({
        "schema": "genly.quality_gate.override.v1",
        "scope": scope,
        "reason": reason[:1000],
        "user_id": user_id,
        "at": moment.isoformat(),
        "path": str(path or "")[:40],
        "item_keys": keys,
        "editor_revision": int(getattr(job, "segments_revision", 0) or 0),
    })
    quality["quality_gate_overrides"] = rows[-50:]
    job.transcription_quality = quality
    row = rows[-1]
    if db is None:
        return row
    from database import ProductEvent

    db.add(ProductEvent(
        tenant_id=str(getattr(job, "tenant_id", "") or "unknown")[:100],
        user_id=user_id if isinstance(user_id, int) else None,
        job_id=str(getattr(job, "job_id", "") or "")[:12] or None,
        name=OVERRIDE_EVENT,
        occurred_at=moment,
        properties={
            "schema": "genly.quality_gate.override.v1",
            "scope": scope,
            "reason": reason[:1000],
            "user_id": user_id,
            "path": str(path or "")[:40],
            "item_keys": keys[:32],
            "editor_revision": int(getattr(job, "segments_revision", 0) or 0),
        },
    ))
    return row


def replay_overrides(db, job, rows) -> None:
    """Write overrides again after a rollback discarded the first copy.

    The publish path rolls the session back to check storage without holding
    the transaction. The reason, who and when have to survive that and land
    with the successful publication.
    """
    pending = [dict(row) for row in (rows or []) if isinstance(row, dict) and row.get("item_keys")]
    if not pending:
        return
    quality = dict(getattr(job, "transcription_quality", None) or {})
    existing = [
        dict(row) for row in (quality.get("quality_gate_overrides") or [])
        if isinstance(row, dict)
    ]
    known = {
        (row.get("scope"), row.get("reason"), tuple(row.get("item_keys") or []))
        for row in existing
    }
    from database import ProductEvent

    for row in pending:
        identity = (row.get("scope"), row.get("reason"), tuple(row.get("item_keys") or []))
        if identity in known:
            continue
        existing.append(row)
        known.add(identity)
        user_id = row.get("user_id")
        db.add(ProductEvent(
            tenant_id=str(getattr(job, "tenant_id", "") or "unknown")[:100],
            user_id=user_id if isinstance(user_id, int) else None,
            job_id=str(getattr(job, "job_id", "") or "")[:12] or None,
            name=OVERRIDE_EVENT,
            occurred_at=datetime.now(timezone.utc),
            properties={
                "schema": "genly.quality_gate.override.v1",
                "scope": row.get("scope"),
                "reason": str(row.get("reason") or "")[:1000],
                "user_id": user_id,
                "path": str(row.get("path") or "")[:40],
                "item_keys": list(row.get("item_keys") or [])[:32],
                "editor_revision": row.get("editor_revision"),
                "replayed_after_rollback": True,
            },
        ))
    quality["quality_gate_overrides"] = existing[-50:]
    job.transcription_quality = quality


def _public_item(item: dict) -> dict:
    evidence = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
    phrase = str(evidence.get("phrase") or item.get("phrase") or "").strip()[:180]
    return {
        "state": str(item.get("state") or "ERROR").upper(),
        "reason_code": item.get("reason_code"),
        "category": item.get("category"),
        "detector_version": item.get("detector_version"),
        "start_ms": item.get("start_ms"),
        "end_ms": item.get("end_ms"),
        "phrase": phrase or None,
        "missing_count": evidence.get("missing_count"),
        "message": item.get("message") or _line_message(item),
    }


def _public_warning(item: dict) -> dict:
    if item.get("message") and item.get("state"):
        return {"state": item.get("state"), "message": item.get("message"),
                "reason_code": item.get("reason_code")}
    return _public_item(item)


def _line_message(item: dict) -> str:
    evidence = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
    phrase = str(evidence.get("phrase") or "").strip()
    quote = f"«{phrase}»" if phrase else "una frase de la letra oficial"
    when = _clock(item.get("start_ms"))
    reason = str(item.get("reason_code") or "")
    state = str(item.get("state") or "").upper()
    if state == "NOT_EVALUATED":
        return "No se pudo evaluar la letra oficial (falta la referencia o el audio). No frena la publicación, pero hay que mirarlo."
    if state == "ERROR":
        return "El control de letra oficial falló. No se toma como aprobado y no frena la publicación: revisá la letra a mano."
    if reason == "missing_reference_phrase":
        where = f" cerca de {when}" if when else " (no está en la letra publicada, por eso no hay un tiempo)"
        return f"Falta la frase {quote}{where}."
    if reason == "missing_repetition":
        missing = evidence.get("missing_count")
        extra = f", faltan {missing}" if missing else ""
        where = f" cerca de {when}" if when else ""
        return f"Falta repetir el estribillo {quote}{extra}{where}."
    if reason == "reference_audio_version_mismatch":
        return "La letra oficial no coincide con lo que se escucha en el master. Comparala con el audio antes de publicar."
    if when:
        return f"La letra oficial tiene un pendiente ({reason}) cerca de {when}."
    return f"La letra oficial tiene un pendiente ({reason})."


def _clock(value) -> str | None:
    if value is None or value == "":
        return None
    try:
        total = max(0, int(value) // 1000)
    except (TypeError, ValueError):
        return None
    return f"{total // 60}:{total % 60:02d}"


def _synthetic(state: str, reason: str, category: str, detector: str) -> dict:
    return {
        "state": state,
        "reason_code": reason,
        "category": category,
        "detector_version": f"{detector}@1",
        "evidence": {},
        "start_ms": None,
        "end_ms": None,
    }


def _detail(view: dict) -> dict:
    lyrics = view["official_lyrics"]
    background = view["background"]
    return {
        "code": view["code"] or "official_lyrics_unresolved",
        "message": view["message"] or "No se puede publicar hasta resolver el control de calidad.",
        "items": list(lyrics["items"]) + list(background.get("alerts") or []),
        "warnings": view["warnings"],
        "official_lyrics": lyrics,
        "background_sensitivity": {
            "mode": background.get("mode"),
            "state": background.get("state"),
            "blocked": background.get("blocked"),
            "alerts": background.get("alerts") or [],
            "incremental_cost_usd": background.get("incremental_cost_usd") or 0.0,
        },
    }


def _reason_required(scope: str) -> dict:
    if scope == "sensitive_background":
        message = "Para publicar igual un fondo marcado, escribí el motivo."
    else:
        message = "Para publicar igual con pendientes de letra oficial, escribí el motivo."
    return {"code": "override_reason_required", "message": message, "scope": scope}


def _reason_too_short(scope: str) -> dict:
    from change_request_workflow import SHORT_OVERRIDE_MESSAGE
    return {
        "code": "override_reason_required",
        "message": SHORT_OVERRIDE_MESSAGE,
        "scope": scope,
    }


def _entry(job, view, detail: dict) -> dict:
    return {
        "job_id": getattr(job, "job_id", None),
        "title": getattr(job, "song_title", None) or getattr(job, "job_id", None),
        "artist": getattr(job, "artist", None),
        "blocked": True,
        "lyrics_blocked": bool(view["official_lyrics"]["blocked"]),
        "background_blocked": bool(view["background"].get("blocked")),
        "code": detail.get("code"),
        "message": detail.get("message"),
        "items": detail.get("items") or [],
        "warnings": detail.get("warnings") or [],
    }


def _background_block_message(background: dict) -> str:
    lines = " ".join(
        item.get("message") or "El fondo pide una mirada."
        for item in background.get("alerts") or []
    )
    return (
        "No se puede publicar: el fondo muestra contenido sensible. "
        f"{lines} Cambiá el fondo o publicá igual con un motivo."
    )


def _any_enforce_shadow(lyrics: dict) -> bool:
    return lyrics.get("mode") in {"shadow", "mixed"} and bool(lyrics.get("items"))


def _needs_scan(job) -> bool:
    from quality_gate_background import _job_cache_get, background_key, background_mode
    if background_mode() == "off" or not background_key(job):
        return False
    cached = _job_cache_get(job)
    return not (isinstance(cached, dict) and cached.get("state") in {"PASS", "REVIEW"})


def _scan_budget() -> int:
    try:
        return max(0, min(30, int(__import__("os").getenv("QUALITY_GATE_BACKGROUND_MAX_SCANS", "8"))))
    except (TypeError, ValueError):
        return 8
