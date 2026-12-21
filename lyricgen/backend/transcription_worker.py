"""Transcription worker — desacopla Whisper de los API workers.

ANTES (2026-05-23 y anterior): `/transcribe-uploaded` corría
`_run_transcription_for_job` inline dentro del request handler. Cada llamada
pinaba un worker de la API container por 15-20 s (Whisper + lrclib + forced
align). Con 3 usuarios actuales × 5 archivos eso ya quedaba apretado; el
roadmap (decenas de usuarios) lo rompería: los demás endpoints (status polls,
edits, save-segments) entrarían en cola detrás del Whisper bloqueando.

AHORA: el handler `/transcribe-uploaded` enqueue a la cola `transcription`,
devuelve `202 Accepted + job_id`, y este módulo es el entry point que el
worker container ejecuta. Frontend pollea `/transcription-status/{job_id}`
hasta que `status == "transcribed"`.

DISEÑO
------
- `run_transcription_job(job_id)` es la entry point pública (sync, importable
  por qualname para RQ). Abre su propia sesión de DB, descarga el audio de R2
  si todavía no está en disco, y llama a `_run_transcription_for_job` (que
  vive en main.py, async, ya battle-tested) vía `asyncio.run`.
- El código async existente NO se duplica — lo reusamos tal cual. La función
  no consulta `request` ni `current_user` (lo verifiqué: están en la firma
  pero nunca se referencian dentro del cuerpo).
- Errores se persisten en `job.error_message` + `status = "transcription_failed"`
  para que el frontend los muestre con un botón "Reintentar".
- El worker NO maneja per-tenant rate limit ni cancel todavía (v2). Si un
  job se cancela vía DB flag `job.cancelled=True`, este worker no lo respeta
  hoy — el peor caso es gastar ~$0.006 de cuota Whisper inútilmente.

Feature flag: `ASYNC_TRANSCRIBE_ENABLED=true` en el handler `/transcribe-uploaded`
elige entre este path async y el legacy sync. Default a env de staging primero.
"""
from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timezone
import hashlib
import logging
import os
import re

from machine_evidence import SCHEMA as MACHINE_EVIDENCE_SCHEMA

logger = logging.getLogger("genly.transcription_worker")
_EXCEPTION_TYPE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")


def _safe_exception_code(exc: BaseException) -> str:
    """Return a bounded class label; never serialize exception text/args."""
    name = getattr(type(exc), "__name__", "Exception")
    return name if isinstance(name, str) and _EXCEPTION_TYPE_RE.fullmatch(name) else "Exception"


def _approved_reuse_enabled() -> bool:
    return os.environ.get("APPROVED_TEXT_REUSE_ENABLED", "0").strip().lower() in (
        "1", "true", "yes", "on")


def _approved_text_for_audio(
    tenant_id: str, audio_sha256: str, *, exclude_job_id: str,
) -> dict | None:
    """Fase 3 (2026-09-13): texto ya APROBADO por un humano para este mismo
    audio (jobs.input_audio_sha256) dentro del tenant.

    Una canción que un revisor ya confirmó no debería volver a pasar por ASR
    libre cuando llega de nuevo (re-subida, variante, otra campaña). El texto
    aprobado entra como ancla (operator_reference) y el timing lo re-alinea
    CTC — NO se copian segments: copiar exigiría fabricar evidencia máquina
    (attempt_id, etc.) y esa es justo la clase de bug que dejó un canary en
    0/30. Devuelve None si no hay versión aprobada de OTRO job del tenant.
    Best-effort — nunca levanta.
    """
    if not tenant_id or not audio_sha256:
        return None
    from database import EditorVersion, Job, SessionLocal
    db = SessionLocal()
    try:
        version = (
            db.query(EditorVersion)
            .join(Job, Job.job_id == EditorVersion.job_id)
            .filter(EditorVersion.is_approved.is_(True))
            .filter(EditorVersion.tenant_id == tenant_id)
            .filter(Job.input_audio_sha256 == audio_sha256)
            .filter(Job.job_id != exclude_job_id)
            .order_by(EditorVersion.created_at.desc())
            .first()
        )
        if version is None:
            return None
        lines = [
            str(seg.get("text") or "").strip()
            for seg in (version.segments or []) if isinstance(seg, dict)
        ]
        lines = [ln for ln in lines if ln]
        if len(lines) < 3:
            return None
        return {
            "text": "\n".join(lines),
            "from_job_id": str(version.job_id),
            "from_revision": int(version.revision or 0),
            "line_count": len(lines),
            "approved_at": version.created_at.isoformat() if version.created_at else None,
        }
    except Exception as exc:  # noqa: BLE001 — lookup opcional
        logger.warning("[APPROVED-REUSE] lookup failed job=%s error_type=%s",
                       exclude_job_id, _safe_exception_code(exc))
        return None
    finally:
        db.close()


async def _maybe_apply_approved_reuse(
    result: dict, audio_path: str, job_id: str, reuse: dict | None, *, aligner,
) -> dict:
    """Anclar el texto aprobado por el MISMO camino que la letra pegada por
    el operador (`_maybe_anchor_align`, fail-closed adentro). Diferencia
    clave con el ancla del operador: si declina, NO falla el job — vuelve
    al resultado ASR y deja provenance ``approved_text_reuse.used=False``.
    """
    if not isinstance(result, dict) or not isinstance(reuse, dict):
        return result
    provenance = {k: v for k, v in reuse.items() if k != "text"}
    try:
        aligned = await aligner(copy.deepcopy(result), audio_path, job_id, reuse["text"])
    except Exception as exc:  # noqa: BLE001 — nunca rompe el pipeline
        logger.warning("[APPROVED-REUSE] aligner failed job=%s error_type=%s",
                       job_id, _safe_exception_code(exc))
        aligned = None
    status = ""
    if isinstance(aligned, dict):
        status = str((aligned.get("anchor_alignment") or {}).get("status") or "")
    if status != "applied":
        out = dict(result)
        out["approved_text_reuse"] = {**provenance, "used": False,
                                      "reason": status or "declined"}
        logger.info("[APPROVED-REUSE] declined job=%s from=%s reason=%s",
                    job_id, provenance.get("from_job_id"), status or "declined")
        return out
    aligned["approved_text_reuse"] = {**provenance, "used": True}
    logger.info("[APPROVED-REUSE] applied job=%s from=%s lines=%s",
                job_id, provenance.get("from_job_id"), provenance.get("line_count"))
    return aligned


def _catalog_reference_summary(
    reference: dict,
    *,
    status: str,
    used: bool,
    reason: str = "",
    attestation: dict | None = None,
    timing_source: str = "",
    normalization: str = "",
    effective_text_sha256: str = "",
) -> dict:
    """Persist provenance and decisions without duplicating raw lyric text."""
    summary = {
        "schema_version": "batch-catalog-reference-v1",
        "status": status,
        "used": bool(used),
        "reason": str(reason or "")[:120],
        "source_kind": str(reference.get("source_kind") or "none")[:40],
        "source_document_id": str(reference.get("source_document_id") or "")[:200],
        "sheet_name": str(reference.get("sheet_name") or "")[:200],
        "row_numbers": [int(row) for row in (reference.get("row_numbers") or [])[:10]],
        "association_basis": str(reference.get("association_basis") or "none")[:80],
        "source_asset_id": str(reference.get("source_asset_id") or "")[:100],
        "source_audio_sha256": str(reference.get("source_audio_sha256") or "")[:64],
        "text_sha256": str(reference.get("text_sha256") or "")[:64],
        "timing_source": str(timing_source or "")[:80],
        "normalization": str(normalization or "")[:80],
        "effective_text_sha256": str(effective_text_sha256 or "")[:64],
    }
    if isinstance(attestation, dict):
        summary["attestation"] = attestation
    return summary


def _sung_catalog_text(reference: dict) -> tuple[str, str]:
    """Remove an exact editorial title heading; never change sung lines.

    Some client sheets place ``Letra de <track>`` above the actual lyric. The
    manifest retains the original text and hash. This derived text is used
    only for audio attestation and timing, with its own hash in the outcome.
    """
    import unicodedata

    text = str(reference.get("text") or "").strip()
    lines = text.splitlines()
    if not lines:
        return text, ""

    def heading_key(value: str) -> str:
        decomposed = unicodedata.normalize("NFKD", value.casefold())
        plain = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
        return " ".join(re.findall(r"[^\W_]+", plain, re.UNICODE))

    expected = heading_key(f"Letra de {reference.get('track') or ''}")
    if reference.get("track") and heading_key(lines[0]) == expected:
        sung = "\n".join(lines[1:]).strip()
        if sung:
            return sung, "editorial_title_heading_removed"
    return text, ""


def _lrclib_candidate_enabled() -> bool:
    return os.environ.get("CAMPAIGN_LRCLIB_CANDIDATE_ENABLED", "0").strip().lower() in (
        "1", "true", "yes", "on")


async def _maybe_lrclib_candidate(
    artist: str,
    title: str,
    source_audio_sha256: str,
    *,
    audio_path: str,
    live: bool,
) -> dict | None:
    """Fase 2 (2026-09-13): candidato de referencia desde lrclib cuando la
    planilla no trae letra.

    Medido en staging el 13-sep: 314 de 339 canciones de campaña no tenían
    referencia alguna, y los caminos anclados a una referencia son los que
    llegan al editor con el texto exacto. Devuelve un dict con el MISMO
    contrato que la referencia de planilla (status candidate + binding
    text_sha256 / source_audio_sha256) para que `_maybe_apply_catalog_reference`
    lo someta a la MISMA atestación acústica. lrclib nunca es autor sin gate:
    si la letra es de otra versión, la atestación la rechaza igual que a la
    planilla. Vivos: se saltea (el gate sólo permitiría local_only).
    Best-effort — nunca levanta.
    """
    if not _lrclib_candidate_enabled() or live or not artist or not title:
        return None
    try:
        from pipeline import _fetch_lrclib, _audio_duration
        from forced_align import lrc_to_plain_text
        from database import SessionLocal
        try:
            duration = await asyncio.to_thread(_audio_duration, audio_path)
        except Exception:  # noqa: BLE001 — la duración sólo afina la búsqueda
            duration = None
        db = SessionLocal()
        try:
            record = await asyncio.to_thread(_fetch_lrclib, artist, title, db, duration)
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001 — best-effort
        logger.warning("[LRCLIB-CANDIDATE] fetch failed artist=%r title=%r: %s",
                       artist, title, exc)
        return None
    if not isinstance(record, dict):
        return None
    text = str(record.get("plain") or "").strip()
    if not text and record.get("synced"):
        text = lrc_to_plain_text(str(record.get("synced") or ""))
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 4:
        return None
    text = "\n".join(lines)
    return {
        "status": "candidate",
        "source_kind": "lrclib",
        "association_basis": "artist_title_lookup",
        "artist": artist,
        "track": title,
        "text": text,
        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "source_audio_sha256": str(source_audio_sha256 or "").lower(),
        "lrclib_duration": record.get("duration"),
        "row_numbers": [],
    }


async def _effective_catalog_reference(
    catalog_reference: dict | None,
    *,
    artist: str,
    title: str,
    source_audio_sha256: str,
    audio_path: str,
    live: bool,
    reference_required: bool,
) -> tuple[dict | None, str]:
    """Elegir qué referencia entra al gate: la planilla si trae letra; si no
    (ausente o inexistente) y la campaña exige referencia, el candidato lrclib.
    Devuelve (referencia, estado_de_planilla) para dejar provenance."""
    sheet_status = str((catalog_reference or {}).get("status") or "none")
    if sheet_status not in ("none", "absent") or not reference_required:
        return catalog_reference, sheet_status
    candidate = await _maybe_lrclib_candidate(
        artist, title, source_audio_sha256, audio_path=audio_path, live=live,
    )
    return (candidate if candidate is not None else catalog_reference), sheet_status


def _public_lyrics_gate(text: str, segments: list, reference_duration, audio_duration) -> dict:
    from reference_attestation import (
        LRCLIB_MAX_DURATION_DELTA_S, LRCLIB_MAX_EDIT_RATIO, assess_public_lyrics_gate,
    )

    def _env_float(name: str, default: float) -> float:
        try:
            return float(os.environ.get(name, default))
        except (TypeError, ValueError):
            return default

    return assess_public_lyrics_gate(
        text, segments,
        reference_duration_s=reference_duration,
        audio_duration_s=audio_duration,
        max_edit_ratio=_env_float("LRCLIB_GATE_MAX_EDIT_RATIO", LRCLIB_MAX_EDIT_RATIO),
        max_duration_delta_s=_env_float(
            "LRCLIB_GATE_MAX_DURATION_DELTA_S", LRCLIB_MAX_DURATION_DELTA_S),
    )


async def _maybe_apply_catalog_reference(
    result: dict,
    audio_path: str,
    job_id: str,
    reference: dict | None,
    source_audio_sha256: str,
    *,
    live: bool,
    aligner,
) -> dict:
    """Apply a sheet candidate only after audio-first attestation and alignment."""
    if not isinstance(result, dict) or not isinstance(reference, dict):
        return result
    status = str(reference.get("status") or "")
    if status == "absent":
        result["catalog_reference"] = _catalog_reference_summary(
            reference,
            status="absent",
            used=False,
            reason=str(reference.get("absence_reason") or "external_reference_absent"),
        )
        return result
    text = str(reference.get("text") or "").strip()
    expected_text_hash = str(reference.get("text_sha256") or "").lower()
    expected_audio_hash = str(reference.get("source_audio_sha256") or "").lower()
    if (
        status != "candidate"
        or not text
        or hashlib.sha256(text.encode("utf-8")).hexdigest() != expected_text_hash
        or expected_audio_hash != str(source_audio_sha256 or "").lower()
    ):
        result["catalog_reference"] = _catalog_reference_summary(
            reference,
            status="invalidated",
            used=False,
            reason="source_binding_invalid",
        )
        return result

    text, normalization = _sung_catalog_text(reference)
    effective_text_sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()

    from pipeline import _audio_duration
    from reference_attestation import assess_reference_attestation, reference_gate_action
    try:
        duration = await asyncio.to_thread(_audio_duration, audio_path)
    except Exception:
        duration = None
    report = assess_reference_attestation(
        text,
        result.get("segments") or [],
        reference_source="catalog_unverified",
        audio_duration_s=duration,
        is_live=live,
    )
    action = reference_gate_action(report, mode="enforce", is_live=live)
    public_gate = None
    if str(reference.get("source_kind") or "") == "lrclib" and not live:
        # Community lyrics get the gate validated on unseen campaign songs
        # (duration + word distance to the audio-first ASR), not the stricter
        # catalogue-sheet structure test. Alignment can still decline below.
        public_gate = _public_lyrics_gate(text, result.get("segments") or [],
                                          reference.get("lrclib_duration"), duration)
        action = ("reference_allowed" if public_gate["allowed"]
                  else f"public_gate_{public_gate['reasons'][0]}")
    if action != "reference_allowed":
        result["catalog_reference"] = _catalog_reference_summary(
            reference,
            status="rejected",
            used=False,
            reason=(action if public_gate is not None else f"attestation_{action}"),
            attestation=report,
            normalization=normalization,
            effective_text_sha256=effective_text_sha256,
        )
        if public_gate is not None:
            result["catalog_reference"]["public_lyrics_gate"] = public_gate
        return result

    original = copy.deepcopy(result)
    try:
        aligned = await aligner(
            copy.deepcopy(result), audio_path, job_id, text,
            content_source="catalog_reference", enabled=True,
        )
    except Exception as exc:
        original["catalog_reference"] = _catalog_reference_summary(
            reference, status="alignment_declined", used=False,
            reason=f"alignment_{_safe_exception_code(exc)}", attestation=report,
            normalization=normalization,
            effective_text_sha256=effective_text_sha256,
        )
        return original
    alignment = dict(aligned.get("anchor_alignment") or {}) if isinstance(aligned, dict) else {}
    if alignment.get("status") != "applied":
        original["catalog_reference"] = _catalog_reference_summary(
            reference,
            status="alignment_declined",
            used=False,
            reason=str(alignment.get("reason") or "alignment_declined"),
            attestation=report,
            normalization=normalization,
            effective_text_sha256=effective_text_sha256,
        )
        return original
    # Keep the independent acoustic reference separate from catalogue text.
    aligned["reference_lyrics"] = original.get("reference_lyrics", "")
    from asr_overwrite_guard import protect_catalog_segments
    protected, blocked = protect_catalog_segments(
        aligned.get("segments") or [], original.get("segments") or [],
    )
    aligned["segments"] = protected
    aligned["catalog_reference"] = _catalog_reference_summary(
        reference,
        status="audio_validated",
        used=True,
        attestation=report,
        timing_source=str(alignment.get("timing_source") or ""),
        normalization=normalization,
        effective_text_sha256=effective_text_sha256,
    )
    if public_gate is not None:
        aligned["catalog_reference"]["public_lyrics_gate"] = public_gate
    if blocked:
        aligned["catalog_reference"]["asr_overwrite_blocked"] = blocked
    return aligned


def _song_timing_trust_evidence(result: dict) -> dict | None:
    """Vista de sólo lectura de la evidencia de máquina ANTES de congelarla:
    de acá salen el testigo whisper-1 y la transcripción de control de
    Gemini. No toca ``result`` ni la colección de proveniencia."""
    try:
        from machine_evidence import build_machine_evidence
        from recognition_provenance import snapshot_into_result
        probe = dict(result)
        snapshot_into_result(probe)
        return build_machine_evidence(probe)
    except Exception:  # noqa: BLE001 — sin evidencia, las señales se imputan
        return None


def _official_text_for_timing(job_id: str) -> tuple[str, str]:
    """La misma letra oficial que ve la Revisión rápida (pegada por el
    operador, planilla de la campaña o lrclib ya en caché). Sólo lee la
    base: nunca sale a la red desde el worker."""
    from database import Job, SessionLocal
    from lyric_review_sources import official_text

    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.job_id == job_id).first()
        if job is None:
            return "", ""
        return official_text(db, job)
    finally:
        db.close()


async def _maybe_song_timing_trust(
    result: dict,
    audio_path: str,
    job_id: str,
    *,
    live: bool,
    aligner,
    official_lookup=None,
) -> dict:
    """Detector de canción con timing no confiable + re-alineado opcional.

    ``observe`` (default): evalúa la canción y, si sale no confiable, se fija
    si hay letra oficial certificada contra el audio; guarda todo en
    ``song_timing_trust`` y no cambia nada. ``shadow``: además corre el
    alineado contra la letra oficial y guarda cuánto movería. ``apply``:
    usa ese tiempo. El texto de cada línea nunca cambia. Nunca rompe el job.
    """
    import song_timing_trust as stt

    current = stt.mode()
    if current == "off" or not isinstance(result, dict) or not result.get("segments"):
        return result
    try:
        evidence = _song_timing_trust_evidence(result)
        assessment = stt.assess(result.get("segments") or [], evidence)
    except Exception as exc:  # noqa: BLE001 — telemetría
        logger.warning("[SONG-TIMING-TRUST] assess failed job=%s error_type=%s",
                       job_id, _safe_exception_code(exc))
        return result
    summary = {
        key: assessment.get(key)
        for key in ("schema", "unreliable", "score", "threshold", "signals", "reasons")
    }
    summary["mode"] = current
    summary["suspicious_lines"] = [row["line"] for row in assessment.get("lines") or []]
    realign: dict = {"status": "not_needed"}
    out = result
    if assessment.get("unreliable"):
        realign = await _song_timing_realign(
            result, audio_path, job_id, mode=current, live=live, aligner=aligner,
            official_lookup=official_lookup or _official_text_for_timing,
        )
        applied = realign.pop("_segments", None)
        if applied is not None:
            out = dict(result)
            out["segments"] = applied
        logger.info(
            "[SONG-TIMING-TRUST] unreliable score=%.2f mode=%s realign=%s job=%s",
            assessment.get("score") or 0.0, current, realign.get("status"), job_id,
        )
    summary["realign"] = realign
    out = out if out is not result else dict(result)
    out["song_timing_trust"] = summary
    return out


def _refresh_song_timing_trust(r: dict, job_id: str) -> None:
    """Re-mide el veredicto con ``line_signals_v2`` ya adjuntado.

    La evaluación previa al gate (necesaria para decidir el re-alineado, que
    cambia los segmentos) no tiene todavía los huecos con voz; acá se
    recalcula con las mismas señales que ve el editor, así el veredicto
    persistido coincide con el de la Revisión rápida. Conserva el resultado
    del re-alineado. Nunca rompe el job."""
    summary = r.get("song_timing_trust")
    if not isinstance(summary, dict):
        return
    try:
        import song_timing_trust as stt
        verdict = stt.assess(r.get("segments") or [], _song_timing_trust_evidence(r))
        summary.update(
            {key: verdict.get(key) for key in
             ("unreliable", "score", "threshold", "signals", "reasons")},
            suspicious_lines=[row["line"] for row in verdict.get("lines") or []],
            voiced_gaps_measured=any(
                isinstance(seg, dict) and seg.get("line_signals_v2")
                for seg in (r.get("segments") or [])),
        )
    except Exception as exc:  # noqa: BLE001 — telemetría
        logger.warning("[SONG-TIMING-TRUST] refresh failed job=%s error_type=%s",
                       job_id, _safe_exception_code(exc))


async def _song_timing_realign(result: dict, audio_path: str, job_id: str, *,
                               mode: str, live: bool, aligner, official_lookup) -> dict:
    import song_timing_trust as stt

    if result.get("timing_source") == "anchor_ctc":
        return {"status": "already_official"}
    if live:
        return {"status": "live_not_supported"}
    try:
        text, origin = await asyncio.to_thread(official_lookup, job_id)
    except Exception as exc:  # noqa: BLE001
        return {"status": "official_lookup_failed", "error_type": _safe_exception_code(exc)}
    text = str(text or "").strip()
    if not text:
        return {"status": "no_official_text"}
    from reference_attestation import assess_reference_attestation
    report = assess_reference_attestation(
        text, result.get("segments") or [], reference_source="catalog_unverified",
        is_live=live,
    )
    certified, reason = stt.timing_reference_certified(report, is_live=live)
    metrics = report.get("metrics") or {}
    base = {
        "official_origin": str(origin or "")[:20],
        "official_text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "certified": certified,
        "certification": {
            "reason": reason,
            "reference_token_coverage": metrics.get("reference_token_coverage"),
            "asr_token_containment": metrics.get("asr_token_containment"),
            "attestation_score": metrics.get("attestation_score"),
        },
    }
    if not certified:
        return {**base, "status": "not_certified"}
    if mode == "observe":
        return {**base, "status": "would_realign"}
    try:
        aligned = await aligner(
            copy.deepcopy(result), audio_path, job_id, text,
            content_source="catalog_reference", enabled=True,
        )
    except Exception as exc:  # noqa: BLE001
        return {**base, "status": "alignment_failed", "error_type": _safe_exception_code(exc)}
    alignment = (aligned or {}).get("anchor_alignment") if isinstance(aligned, dict) else None
    if not isinstance(alignment, dict) or alignment.get("status") != "applied":
        return {**base, "status": "alignment_declined",
                "reason": str((alignment or {}).get("reason") or "declined")[:80]}
    segments, stats = stt.transfer_timing(result.get("segments") or [], aligned.get("segments") or [])
    out = {**base, "timing_source": str(alignment.get("timing_source") or "")[:40], "transfer": stats}
    if not stats.get("applied"):
        return {**out, "status": "transfer_declined"}
    if mode != "apply":
        return {**out, "status": "shadow"}
    return {**out, "status": "applied", "_segments": segments}


def _drop_final_credit_hallucinations(result: dict, job_id: str) -> dict:
    """Remove known subtitle/training credits created by late post-passes.

    The broad Whisper loop filter already runs inside the ASR cascade. At this
    late boundary we deliberately use only the narrow known-credit predicate:
    repeated musical ``no/oh/wow`` must survive, while an outro credit can
    never reach the editor merely because the formatter assembled it after
    the earlier filter ran. Never raises and preserves object identity when
    there is nothing to remove.
    """
    if not isinstance(result, dict):
        return result
    segments = result.get("segments") or []
    try:
        from pipeline import _is_whisper_hallucination
        from lyric_content_policy import should_include_as_lyric
        kept = []
        prior_end = None
        for index, segment in enumerate(segments):
            if not isinstance(segment, dict):
                kept.append(segment)
                continue
            text = str(segment.get("text") or "")
            start = float(segment.get("start") or 0.0)
            isolated_tail = bool(
                index >= max(1, len(segments) - 3)
                and prior_end is not None and start - prior_end >= 2.5
            )
            provider_kind = str(
                segment.get("content_kind") or segment.get("kind") or ""
            )
            if not _is_whisper_hallucination(text) and should_include_as_lyric(
                text, provider_kind=provider_kind, isolated_tail=isolated_tail,
            ):
                kept.append(segment)
            prior_end = max(prior_end or 0.0, float(segment.get("end") or start))
    except Exception as exc:
        logger.warning(
            "[FINAL-HALLUCINATION] declined error_type=%s job=%s",
            _safe_exception_code(exc), job_id,
        )
        return result
    dropped = len(segments) - len(kept)
    if not dropped:
        return result
    cleaned = dict(result)
    cleaned["segments"] = kept
    cleaned.setdefault("postpass_stats", {})["final_credit_filter"] = {
        "dropped": dropped,
    }
    logger.warning(
        "[FINAL-HALLUCINATION] dropped %d known credit(s) job=%s",
        dropped, job_id,
    )
    return cleaned


# ── Cobertura contra el audio, por etapa ──────────────────────────────────
#
# La cascada deja en el result su propia cobertura (`audio_coverage`) y el
# stream de palabras del ASR (`_asr_words`, transporte interno). Acá volvemos
# a medir DESPUÉS de los post-pases, porque dos de ellos pueden sacar líneas
# (el filtro de ad-libs borra la cola; el formateador reescribe textos) y
# ninguno actualiza `timing_source`. Sin esta medición por etapa no se puede
# atribuir la pérdida — que es exactamente lo que bloqueó el diagnóstico del
# job b3a51559: llegó al editor con 2 carteles vacíos y una línea duplicada y
# no había forma de saber qué etapa los produjo.
#
# Sólo observabilidad: no altera el resultado.

def _coverage_de(r) -> float | None:
    """Cobertura del audio del result actual, o None si no se puede medir."""
    if not isinstance(r, dict):
        return None
    words = r.get("_asr_words")
    if not words:
        return None
    try:
        from audio_coverage import audio_coverage
        return audio_coverage(r.get("segments") or [], words)
    except Exception:
        return None


def _recover_asr_words_for_coverage(r) -> tuple[bool, list | None]:
    """Reuse attested provider words already stored on the segments.

    This does not call a recognizer and does not write the words back onto
    the result, so a later timing pass cannot treat them as a new stream.
    """
    try:
        from quality_rollout import detector_enabled
        if not detector_enabled("A-EVIDENCE"):
            return False, None
        from quality_jobs import _attested_asr_context
        context = _attested_asr_context((r or {}).get("segments") or [])
        words = context.get("_asr_words") or None
        if not words:
            return False, None
        return True, words
    except Exception as exc:
        logger.info(
            "[COVERAGE] recuperación de palabras abstenida error_type=%s",
            _safe_exception_code(exc),
        )
        return False, None


def _medir_cobertura_final(r, job_id: str, antes_fmt: float | None,
                           audio_path: str = "", *, strip_internal: bool = True,
                           live_hint: bool = False, allow_timing_mutation: bool = True):
    """Loguea la cobertura final y la compara con la de la cascada y la
    previa al formateador. Saca `_asr_words` del result (transporte interno:
    no se persiste ni llega al cliente). Nunca levanta.

    Con `audio_path` y stem cacheado disponible, agrega el guardrail
    definitivo `voiced_gaps`: huecos entre carteles cruzados contra el VAD
    del stem. Es la métrica que la cobertura por palabras no puede dar — un
    punto sordo del ASR le es invisible (dcf773b5 reportó zonas_sin_letra=0
    con 30,7s de canto sin cartel en pantalla)."""
    if not isinstance(r, dict):
        return r
    _stem = None
    try:
        words = r.get("_asr_words")
        recovered_words = False
        if not words:
            recovered_words, words = _recover_asr_words_for_coverage(r)
        if recovered_words:
            # Recovered words are a measurement input only. They must not
            # reopen pitch-tail or any other timing mutation.
            allow_timing_mutation = False
        if words:
            from audio_coverage import summarize
            _dur = None
            if audio_path and os.path.exists(audio_path):
                try:
                    from pipeline import _audio_duration
                    _dur = _audio_duration(audio_path)
                    import vocal_sep as _vs
                    _stem = _vs.separate_vocals(audio_path, cache_only=True)
                except Exception as exc:
                    logger.info(
                        "[COVERAGE] sin stem para voiced_gaps error_type=%s",
                        _safe_exception_code(exc),
                    )
            # CTC/Whisper word clocks end at the last phoneme and omit a held
            # vowel. Reuse the already-cached vocal stem to extend a line only
            # through an attached, energy-backed pitch run (±2 semitones).
            # This happens after word consistency, never trims, and skips
            # operator-locked boundaries.
            from timing_review_suggestions import automatic_tail_enabled
            from vocal_continuity import continuity_mode
            import voice_end_timing as _voice_end
            # VOICE_END_TIMING_MODE=apply es el dueño del fin de línea: la cola
            # de pitch no corre (ver _finalize_voice_end_timing).
            if (allow_timing_mutation and _voice_end.owns_line_end()
                    and _stem and automatic_tail_enabled()):
                r.setdefault("postpass_stats", {})["stable_pitch_tail"] = {
                    "status": "skipped", "reason": "superseded_by_voice_end_timing",
                    "extended_count": 0,
                }
            elif (allow_timing_mutation and continuity_mode() == "off"
                    and _stem and automatic_tail_enabled()):
                try:
                    from pathlib import Path
                    from timing_review_suggestions import (
                        extend_line_ends_to_stable_pitch,
                        load_acoustic_track,
                    )

                    _track = load_acoustic_track(Path(_stem))
                    _extended, _tail_report = extend_line_ends_to_stable_pitch(
                        r.get("segments") or [], _track,
                    )
                    if _tail_report["extended_count"]:
                        r["segments"] = _extended
                    r.setdefault("postpass_stats", {})[
                        "stable_pitch_tail"
                    ] = _tail_report
                except Exception as exc:
                    logger.info(
                        "[TIMING-TAIL] abstained error_type=%s job=%s",
                        _safe_exception_code(exc), job_id,
                    )
            # Veredictos del sondeo con ASR: gap_rescue mide PALABRAS, la
            # única evidencia real de letra faltante. El breaker no puede
            # acusar un hueco que aquél ya descartó (batch 30-07: 8 de 8
            # zonas acusadas por energía eran fuga de guitarra/vientos).
            _skip = ((r.get("postpass_stats") or {})
                     .get("gap_rescue", {}).get("skipped") or [])
            c = summarize(r.get("segments") or [], words,
                          stem_path=_stem, audio_duration=_dur,
                          rescue_skipped=_skip, live_hint=live_hint)
            if _dur is not None:
                c["audio_duration_s"] = round(float(_dur), 3)
            # Keep the exact unsafe windows as structured data.  Counts in a
            # log line are not enough for a bounded retry or for the editor to
            # take the operator to the problematic part of the song.
            from audio_coverage import voiced_gaps as _voiced_gaps
            from transcription_quality import build_unsafe_windows
            _vg = _voiced_gaps(
                r.get("segments") or [], _stem, audio_duration=_dur,
                rescue_skipped=_skip, include_leading=live_hint,
            )
            # Fase 5.2: el stem se borra al salir; los huecos se guardan acá.
            import line_signals_v2 as _ls2
            if _ls2.enabled():
                r.setdefault("postpass_stats", {})["voiced_gaps_v2"] = [
                    dict(gap) for gap in (_vg or [])
                ]
            _independent = r.get("_independent_asr_words") or []
            _lexical_verification = {
                "total": 0, "verified": 0, "unverified": 0, "details": [],
            }
            if _independent:
                from audio_coverage import (
                    audio_coverage as _independent_coverage,
                    text_mismatches as _independent_mismatches,
                    uncovered_spans as _independent_uncovered,
                )
                c["independent_witness_words"] = len(_independent)
                c["independent_audio_coverage"] = _independent_coverage(
                    r.get("segments") or [], _independent,
                )
                c["independent_text_mismatches"] = len(
                    _independent_mismatches(
                        r.get("segments") or [], _independent,
                    )
                )
                _iw_gaps = _independent_uncovered(
                    r.get("segments") or [], _independent,
                )
                c["independent_uncovered_spans"] = len(_iw_gaps)
                c["independent_uncovered_seconds"] = round(sum(
                    max(0.0, float(end) - float(start))
                    for start, end, _count in _iw_gaps
                ), 3)
                from live_lexical_consensus import verify_corrections
                _lexical_verification = verify_corrections(
                    r.get("segments") or [], _independent,
                )
                c["live_lexical_corrections"] = _lexical_verification["total"]
                c["live_lexical_verified"] = _lexical_verification["verified"]
                c["live_lexical_unverified"] = _lexical_verification["unverified"]
            _structural_disagreements = [
                {
                    "index": index,
                    "start": segment.get("start"),
                    "end": segment.get("end"),
                    "suggestion": segment.get("live_structural_suggestion"),
                }
                for index, segment in enumerate(r.get("segments") or [])
                if isinstance(segment, dict)
                and segment.get("live_structural_suggestion")
            ]
            c["live_structural_disagreements"] = len(
                _structural_disagreements
            )
            _view_disagreements = (
                ((r.get("postpass_stats") or {}).get("gap_rescue") or {})
                .get("view_disagreements") or []
            )
            _ctc_declines = (
                ((r.get("postpass_stats") or {}).get("ctc_retime") or {})
                .get("unsafe_windows") or []
            )
            c["stem_mix_evidence_disagreements"] = len(_view_disagreements)
            c["ctc_short_repeated_motif_windows"] = len(_ctc_declines)
            _windows = build_unsafe_windows(
                r.get("segments") or [], words, voiced_gaps=_vg,
                independent_words=_independent,
                lexical_unverified=_lexical_verification["details"],
                structural_disagreements=_structural_disagreements,
                evidence_view_disagreements=_view_disagreements,
                ctc_declines=_ctc_declines,
            )
            cascada = r.get("audio_coverage")
            final = c["audio_coverage"]
            r["audio_coverage"] = final
            r.setdefault("postpass_stats", {})["coverage_final"] = c
            r["postpass_stats"]["quality_windows"] = _windows
            log = logger.warning if final < 0.8 else logger.info
            log("[COVERAGE] final=%.0f%% (cascada=%s, pre-formatter=%s) "
                "zonas_sin_letra=%d (%.1fs, peor %.1fs) "
                "carteles_texto_equivocado=%d huecos_con_voz=%d (%.1fs) job=%s",
                final * 100,
                f"{cascada * 100:.0f}%" if cascada is not None else "?",
                f"{antes_fmt * 100:.0f}%" if antes_fmt is not None else "?",
                c["uncovered_spans"], c["uncovered_seconds"],
                c["worst_span_s"], c.get("text_mismatches", 0),
                c.get("voiced_gaps", 0), c.get("voiced_gap_s", 0.0), job_id)
            # Circuit breaker: canto sin cartel según el VAD del stem → el
            # job sale con bandera, nunca en silencio. Peor caso acotado.
            _warn_s = float(os.environ.get("VOICED_GAP_WARN_S", "10"))
            if c.get("voiced_gap_s", 0.0) >= _warn_s:
                r["coverage_warning"] = True
                r["voiced_gap_s"] = c["voiced_gap_s"]
                logger.warning(
                    "[COVERAGE] CIRCUIT BREAKER: %.1fs de CANTO sin cartel "
                    "según el VAD del stem — el job sale marcado para "
                    "revisión, no en silencio job=%s",
                    c["voiced_gap_s"], job_id)
            # Carteles que no dicen lo que se canta: la dimensión que la
            # cobertura no ve (el usuario detectó a ojo 2 en un job con
            # 76 % de cobertura). Detalle por línea para diagnóstico.
            if c.get("text_mismatches"):
                from audio_coverage import text_mismatches as _tm
                for m in _tm(r.get("segments") or [], words)[:6]:
                    logger.warning(
                        "[COVERAGE] cartel #%d (%.1f-%.1fs) no suena a lo "
                        "cantado ahí (ratio=%.2f) job=%s",
                        m["index"], m["start"], m["end"], m["ratio"], job_id)
            # Atribución explícita: qué etapa se comió el canto.
            if cascada is not None and (cascada - final) > 0.02:
                logger.warning(
                    "[COVERAGE] los POST-PASES perdieron %.0f%% del canto "
                    "(cascada %.0f%% → final %.0f%%) job=%s",
                    (cascada - final) * 100, cascada * 100, final * 100, job_id)
            if antes_fmt is not None and (antes_fmt - final) > 0.02:
                logger.warning(
                    "[COVERAGE] el FORMATTER perdió %.0f%% del canto job=%s",
                    (antes_fmt - final) * 100, job_id)
            if recovered_words:
                c["asr_words_recovered"] = True
                c["evidence_status"] = "available"
                c["evidence_reason"] = None
            # Carteles vacíos: el defecto que no se pudo explicar en b3a51559.
            vacios = sum(1 for s in (r.get("segments") or [])
                         if isinstance(s, dict) and not (s.get("text") or "").strip())
            if vacios:
                logger.warning("[COVERAGE] %d segmento(s) con TEXTO VACÍO "
                               "en la salida final job=%s", vacios, job_id)
        else:
            r.setdefault("postpass_stats", {})["coverage_final"] = {
                "evidence_status": "not_evaluated",
                "evidence_reason": "asr_words_unavailable",
                "voiced_gaps_measured": False,
            }
            logger.info(
                "[COVERAGE] sin palabras de ASR; evidencia NOT_EVALUATED job=%s",
                job_id,
            )
    except Exception as exc:
        logger.warning(
            "[COVERAGE] medición final falló error_type=%s job=%s",
            _safe_exception_code(exc), job_id,
        )
        if isinstance(r, dict):
            post = r.setdefault("postpass_stats", {})
            if "coverage_final" not in post:
                post["coverage_final"] = {
                    "evidence_status": "error",
                    "evidence_reason": "coverage_measurement_failed",
                    "voiced_gaps_measured": False,
                }
    finally:
        if strip_internal and isinstance(r, dict):
            r.pop("_asr_words", None)
            r.pop("_independent_asr_words", None)
            r.pop("_pre_anchor_provider_segments", None)
            r.pop("_reference_line_contract", None)
            r.pop("_recognition_hypotheses", None)
            r.pop("_recognition_attempt_count", None)
            r.pop("_reconcile_capture", None)
            r.pop("_pipeline_observation", None)
            r.pop("_primary_asr_family", None)
            r.pop("_independent_asr_family", None)
            r.pop("_lora_asr_words", None)
            r.pop("_lora_asr_family", None)
            r.pop("_lora_family_role", None)
        if _stem:
            try:
                os.unlink(_stem)
            except OSError:
                pass
    return r


def _bind_auto_repair_candidate(candidate, source_segments):
    """Rebuild proposal deltas on the exact pre-retry snapshot.

    Proposal emitters attach reviewer-only fields (for example ``review`` and
    ``consensus_suggestion``). They are never copied into a machine mutation.
    Only text/timing/word deltas are rebound after uniquely matching each row
    by stable ID or its original timing and text.
    """
    if not isinstance(candidate, dict):
        return None
    current = candidate.get("current_segments")
    proposed = candidate.get("proposed_segments")
    if (
        not isinstance(current, list) or not isinstance(proposed, list)
        or not current or len(current) != len(proposed)
    ):
        return None
    indexes = []
    for row in current:
        if not isinstance(row, dict):
            return None
        row_ids = [str(row[key]) for key in ("_id", "id", "segment_id") if row.get(key) is not None]
        matches = []
        for index, source in enumerate(source_segments):
            if not isinstance(source, dict):
                continue
            source_ids = [str(source[key]) for key in ("_id", "id", "segment_id") if source.get(key) is not None]
            if row_ids and source_ids:
                if row_ids == source_ids:
                    matches.append(index)
            elif (
                row.get("start") == source.get("start")
                and row.get("end") == source.get("end")
                and row.get("text") == source.get("text")
            ):
                matches.append(index)
        if len(matches) != 1:
            return None
        indexes.append(matches[0])
    if indexes != sorted(indexes) or len(set(indexes)) != len(indexes):
        return None
    bound_current = [dict(source_segments[index]) for index in indexes]
    bound_proposed = []
    for before, candidate_before, candidate_after in zip(
        bound_current, current, proposed,
    ):
        if not isinstance(candidate_after, dict):
            return None
        after = dict(before)
        for key in ("text", "start", "end", "words"):
            if candidate_before.get(key) != candidate_after.get(key):
                if key not in candidate_after:
                    return None
                after[key] = copy.deepcopy(candidate_after[key])
        bound_proposed.append(after)
    rebound = dict(candidate)
    rebound["current_segments"] = bound_current
    rebound["proposed_segments"] = bound_proposed
    return rebound


def _auto_repair_candidate_action(candidate):
    current, proposed = candidate.get("current_segments"), candidate.get("proposed_segments")
    text_changed = False
    timing_changed = False
    for before, after in zip(current or [], proposed or []):
        text_changed = text_changed or before.get("text") != after.get("text")
        timing_changed = timing_changed or any(
            before.get(key) != after.get(key) for key in ("start", "end", "words")
        )
    if text_changed and not timing_changed:
        return "content_reversible"
    if timing_changed and not text_changed:
        return "timing_reversible"
    return None



def _finalize_vocal_continuity(r: dict, audio_path: str, *, fresh_transcription: bool) -> dict:
    """Final acoustic endpoint owner, after display segmentation and retries."""
    from vocal_continuity import continuity_mode, process_vocal_continuity
    mode = continuity_mode()
    if mode == "off":
        return r
    import voice_end_timing as _voice_end
    if _voice_end.owns_line_end():
        # Precedencia: con VOICE_END_TIMING_MODE=apply el fin de línea lo
        # decide la regla de energía del stem, en toda la flota por igual.
        # VOCAL_CONTINUITY_MODE no está en la paridad (en staging sólo lo
        # tienen api/ShortWorker/BatchShortWorker), así que dejarlo correr
        # haría depender el fin de qué servicio tomó el job.
        return {**r, "postpass_stats": {**(r.get("postpass_stats") or {}),
                "vocal_continuity": {"status": "skipped", "mode": mode,
                    "reason": "superseded_by_voice_end_timing", "applied_count": 0,
                    "mutated_segments": False, "automatic_apply_allowed": False}}}
    if mode == "apply" and not fresh_transcription:
        return {**r, "postpass_stats": {**(r.get("postpass_stats") or {}),
                "vocal_continuity": {"status": "skipped", "mode": mode,
                    "reason": "fresh_transcription_required", "applied_count": 0,
                    "mutated_segments": False, "automatic_apply_allowed": False}}}
    stem = None
    try:
        if audio_path and os.path.exists(audio_path):
            import vocal_sep
            stem = vocal_sep.separate_vocals(audio_path, cache_only=True)
        return process_vocal_continuity(r, audio_path, stem)
    except Exception as exc:
        logger.info("[VOCAL-CONTINUITY] abstained error_type=%s", _safe_exception_code(exc))
        return r
    finally:
        if stem:
            try:
                os.unlink(stem)
            except OSError:
                pass


def _prefetch_voice_end_stem(audio_path: str):
    """Pide UNA vez el stem y devuelve su envolvente ya calculada (o None).

    Bloqueante (Demucs en Replicate en un miss, ~60-180 s); llamar con
    ``asyncio.to_thread``. ``separate_vocals`` devuelve un stem local válido
    aunque no lo haya podido cachear (R2 apagado, lookup caído, presupuesto), así
    que la envolvente se calcula acá, sobre el temporal, y el temporal se borra
    después del análisis. No depende de releer la caché. Nunca levanta.
    """
    stem = None
    try:
        import vocal_sep
        import voice_end_timing as _ve
        if not audio_path or not os.path.exists(audio_path):
            return None
        stem = vocal_sep.separate_vocals(audio_path)
        if not stem:
            return None
        return _ve.load_voice_envelope(stem, audio_path)
    except Exception as exc:
        logger.info("[VOICE_END] stem prefetch error_type=%s", _safe_exception_code(exc))
        return None
    finally:
        if stem:
            try:
                os.unlink(stem)
            except OSError:
                pass


def _finalize_voice_end_timing(r: dict, audio_path: str, *, fresh_transcription: bool,
                               stem_attempted: bool = False,
                               prefetched_envelope=None) -> dict:
    """Fin de línea = fin de la voz (VOICE_END_TIMING_MODE), sobre las tarjetas finales.

    Corre después de la segmentación de pantalla y de vocal continuity, antes
    de la evaluación final y del snapshot inmutable del editor. ``observe``
    sólo registra; ``apply`` reemplaza el hold de ``lead_in`` donde el stem da
    evidencia. Nunca levanta.
    """
    import voice_end_timing as _voice_end
    from vocal_continuity import _protected_document
    current = _voice_end.mode()
    if current == "off":
        return r

    def _with(report: dict, segments=None) -> dict:
        out = {**r, "postpass_stats": {**(r.get("postpass_stats") or {}),
                                       "voice_end_timing": report}}
        if segments is not None:
            out["segments"] = segments
        return out

    base = {"policy_version": _voice_end.POLICY_VERSION, "mode": current,
            "applied_count": 0, "mutated_segments": False}
    try:
        if _protected_document(r):
            return _with({**base, "status": "skipped", "reason": "approved_document_reused"})
        effective = current
        if current == "apply" and not fresh_transcription:
            # Un re-proceso sobre una revisión existente puede pisar fines que
            # dejó el revisor: sólo se observa.
            effective = "observe"
        if prefetched_envelope is not None:
            envelope, reason = prefetched_envelope, None
        else:
            envelope, reason = _voice_end.envelope_for_audio(audio_path)
        if envelope is None:
            if stem_attempted and reason == "cached_stem_unavailable":
                reason = "stem_unavailable_after_attempt"
            return _with({**base, "status": "skipped", "reason": reason})
        segments, report = _voice_end.run(
            list(r.get("segments") or []), envelope, current_mode=effective,
        )
        report = {**(report or {}), "mode": current}
        if effective != current:
            report["reason"] = "fresh_transcription_required"
        return _with(report, segments if report.get("mutated_segments") else None)
    except Exception as exc:
        logger.info("[VOICE_END] abstained error_type=%s", _safe_exception_code(exc))
        return _with({**base, "status": "abstained",
                      "error_type": _safe_exception_code(exc)})


async def _quality_gate_and_retry(r: dict, audio_path: str, job_id: str,
                                  language: str, antes_fmt: float | None,
                                  timing_consistency_fn, *, live_hint: bool = False,
                                  source_audio_sha256: str = "",
                                  source_audio_revision: int = 0,
                                  source_segments_revision: int = 0,
                                  fresh_transcription: bool = False):
    """Measure, retry only unsafe windows, and persist one final verdict."""
    from transcription_quality import POLICY_VERSION, calibration_identity, evaluate
    from line_evidence import annotate_provider_evidence

    r = dict(r)
    r["segments"] = annotate_provider_evidence(
        r.get("segments") or [], timing_source=r.get("timing_source"),
    )

    calibrated = calibration_identity()["calibrated"]
    require_independent = bool(
        calibrated or (
            live_hint and os.environ.get("LIVE_INDEPENDENT_VERIFY_ENABLED", "0")
            .strip().lower() in {"1", "true", "yes", "on"}
        )
    )

    r = _medir_cobertura_final(
        r, job_id, antes_fmt, audio_path, strip_internal=False,
        live_hint=live_hint,
    )
    post = r.get("postpass_stats") or {}
    windows = post.get("quality_windows") or []
    initial = evaluate(
        r.get("segments") or [], post.get("coverage_final"),
        unsafe_windows=windows, require_independent=require_independent,
        is_live=live_hint,
        reference_attestation=r.get("reference_attestation"),
    )
    retry_stats = {"attempted": False}
    original_segments = copy.deepcopy(r.get("segments") or [])
    from auto_repair_policy import (
        candidate_has_independent_evidence, runtime_authorization,
    )
    auto_policy = runtime_authorization()
    auto_trace = {
        "schema": "lyrics-auto-repair-trace-v1",
        "status": auto_policy["status"],
        "attempted": False,
        "applied_count": 0,
        "abstained_count": 0,
        "applied_actions": {"timing_reversible": 0, "content_reversible": 0},
        "authorization_sha256": auto_policy.get("authorization_sha256"),
        "source_audio_revision": int(source_audio_revision or 0),
        "source_segments_revision": int(source_segments_revision or 0),
    }
    if auto_policy["status"] == "authorized" and not any(
        auto_policy.get("actions", {}).values()
    ):
        auto_trace["status"] = "actions_disabled"
    from transcription_quality import segments_hash as _segments_hash
    auto_trace["source_segments_hash"] = _segments_hash(original_segments)
    try:
        from targeted_consensus import is_enabled, reprocess
        inline_retry_enabled = (
            os.environ.get("TRANSCRIPTION_QUALITY_INLINE_RETRY", "0")
            .strip().lower() in {"1", "true", "yes", "on"}
        )
        auto_actions_enabled = any(auto_policy.get("actions", {}).values())
        auto_content_enabled = auto_policy.get("actions", {}).get(
            "content_reversible", False,
        )
        if (
            (inline_retry_enabled or auto_content_enabled)
            and initial.get("decision") != "pass" and windows and is_enabled()
        ):
            auto_trace["attempted"] = bool(auto_content_enabled)
            try:
                candidate_result, retry_stats = await asyncio.to_thread(
                    reprocess, r, audio_path, windows,
                    language=language, job_id=job_id,
                )
            except Exception as exc:
                # Content auto-repair may invoke an optional provider even
                # when inline quality retry is disabled. A provider outage in
                # that advisory path must abstain and retain the original
                # quality verdict; only a required inline retry failure is a
                # quality-gate failure.
                if inline_retry_enabled or not auto_content_enabled:
                    raise
                candidate_result = None
                retry_stats = {
                    "attempted": True,
                    "failed": False,
                    "declined": ["optional_auto_repair_unavailable"],
                    "failure_code": type(exc).__name__,
                }
                auto_trace["status"] = "candidate_generation_failed"
                auto_trace["abstained_count"] += len(windows)
            if POLICY_VERSION == "lyrics-quality-v6":
                changed = (
                    isinstance(candidate_result, dict)
                    and candidate_result.get("segments") != r.get("segments")
                )
                if changed or retry_stats.get("lines_replaced") or retry_stats.get("lines_inserted"):
                    retry_stats = dict(retry_stats)
                    retry_stats["v6_legacy_mutation_blocked"] = True
                    retry_stats["mutated_segments"] = False
                    retry_stats["lines_replaced"] = 0
                    retry_stats["lines_inserted"] = 0
                # Suggestions/evidence may be measured, but v6 never adopts an
                # inline result containing legacy in-place lyric mutations.
            else:
                if inline_retry_enabled and not auto_actions_enabled:
                    r = candidate_result
            if retry_stats.get("lines_replaced") or retry_stats.get("lines_inserted"):
                r = timing_consistency_fn(r, job_id)
                r = _medir_cobertura_final(
                    r, job_id, antes_fmt, audio_path, strip_internal=False,
                    live_hint=live_hint,
                )
                post = r.get("postpass_stats") or {}
                windows = post.get("quality_windows") or []

            # V6 proposals are explicitly non-mutating. A separate signed
            # action authorization is required before any local candidate can
            # change the pre-editor snapshot.
            if auto_actions_enabled and POLICY_VERSION == "lyrics-quality-v6":
                from auto_repair_contract import apply_local_candidates
                from quality_cache import sha256_file as _hash_audio_for_repair
                if (
                    source_audio_sha256
                    and _hash_audio_for_repair(audio_path) != source_audio_sha256
                ):
                    auto_trace["status"] = "source_audio_changed"
                    auto_trace["abstained_count"] += len(
                        retry_stats.get("quality_proposal_windows") or []
                    )
                    raise RuntimeError("auto_repair_audio_snapshot_changed")
                rebound_candidates = []
                for raw_candidate in retry_stats.get("quality_proposal_windows") or []:
                    bound = _bind_auto_repair_candidate(raw_candidate, original_segments)
                    action = _auto_repair_candidate_action(bound) if bound else None
                    if (
                        action
                        and auto_policy["actions"].get(action)
                        and candidate_has_independent_evidence(raw_candidate, action)
                    ):
                        bound["action"] = action
                        rebound_candidates.append(bound)
                    else:
                        auto_trace["abstained_count"] += 1
                if (
                    source_audio_sha256
                    and _hash_audio_for_repair(audio_path) != source_audio_sha256
                ):
                    auto_trace["status"] = "source_audio_changed"
                    auto_trace["abstained_count"] += len(rebound_candidates)
                    rebound_candidates = []
                applied = apply_local_candidates(original_segments, rebound_candidates)
                auto_trace["abstained_count"] += len(applied["abstentions"])
                candidate_count = len(applied["applied"])
                if candidate_count:
                    candidate_segments = applied["segments"]
                    candidate_result_for_score = _medir_cobertura_final(
                        {**r, "segments": candidate_segments}, job_id,
                        antes_fmt, audio_path, strip_internal=False,
                        live_hint=live_hint,
                    )
                    candidate_post = candidate_result_for_score.get("postpass_stats") or {}
                    candidate_windows = candidate_post.get("quality_windows") or []
                    candidate_quality = evaluate(
                        candidate_segments, candidate_post.get("coverage_final"),
                        unsafe_windows=candidate_windows,
                        require_independent=require_independent,
                        is_live=live_hint,
                        reference_attestation=r.get("reference_attestation"),
                    )
                    old_score = initial.get("score")
                    new_score = candidate_quality.get("score")
                    old_window_count = len(windows)
                    clear_improvement = candidate_quality.get("decision") == "pass"
                    measured_improvement = (
                        isinstance(old_score, (int, float))
                        and isinstance(new_score, (int, float))
                        and float(new_score) >= float(old_score) + 0.02
                        and len(candidate_windows) < old_window_count
                    )
                    if clear_improvement or measured_improvement:
                        r = candidate_result_for_score
                        post, windows = candidate_post, candidate_windows
                        auto_trace["status"] = "applied"
                        auto_trace["applied_count"] = candidate_count
                        for item in applied["applied"]:
                            auto_trace["applied_actions"][item["action"]] += 1
                        auto_trace["result_segments_hash"] = _segments_hash(candidate_segments)
                    else:
                        auto_trace["status"] = "candidate_not_improved"
                        auto_trace["abstained_count"] += candidate_count
                elif (
                    auto_policy["status"] == "authorized"
                    and auto_trace["status"] != "candidate_generation_failed"
                ):
                    auto_trace["status"] = "no_safe_candidate"
    except Exception as exc:
        logger.warning(
            "[QUALITY-GATE] targeted retry failed error_type=%s job=%s",
            _safe_exception_code(exc), job_id,
        )
        retry_stats = {
            "attempted": True, "failed": True,
            "failure_reason": f"exception:{type(exc).__name__}",
            "declined": [f"exception:{type(exc).__name__}"],
        }
        if auto_trace["attempted"] and auto_trace["status"] != "source_audio_changed":
            auto_trace["status"] = "candidate_generation_failed"

    # Timing evidence is generated independently from the ASR retry so a
    # calibrated timing action does not depend on lexical uncertainty or a
    # second-pass transcription being enabled.
    if (
        POLICY_VERSION == "lyrics-quality-v6"
        and auto_policy.get("actions", {}).get("timing_reversible")
    ):
        auto_trace["attempted"] = True
        try:
            from pathlib import Path
            from auto_repair_contract import apply_local_candidates
            from timing_review_suggestions import (
                build_timing_review_candidates, load_acoustic_track,
            )
            from quality_cache import sha256_file as _hash_audio_for_timing

            current_auto_segments = copy.deepcopy(r.get("segments") or [])
            if (
                source_audio_sha256
                and _hash_audio_for_timing(audio_path) != source_audio_sha256
            ):
                auto_trace["status"] = "source_audio_changed"
                current_auto_segments = []
            if current_auto_segments:
                track = load_acoustic_track(Path(audio_path))
                timing_candidates, timing_report = build_timing_review_candidates(
                    current_auto_segments, track,
                )
                retry_stats["auto_repair_timing_report"] = {
                    "proposal_count": len(timing_candidates),
                    "abstention_reasons": timing_report.get(
                        "abstention_reasons", {},
                    ),
                }
                rebound_timing = []
                for raw_candidate in timing_candidates:
                    bound = _bind_auto_repair_candidate(
                        raw_candidate, current_auto_segments,
                    )
                    if not bound or not candidate_has_independent_evidence(
                        raw_candidate, "timing_reversible",
                    ):
                        auto_trace["abstained_count"] += 1
                        continue
                    bound["kind"] = "review_proposal_candidate"
                    bound["action"] = "timing_reversible"
                    rebound_timing.append(bound)
                if (
                    source_audio_sha256
                    and _hash_audio_for_timing(audio_path) != source_audio_sha256
                ):
                    auto_trace["status"] = "source_audio_changed"
                    auto_trace["abstained_count"] += len(rebound_timing)
                    rebound_timing = []
                timing_applied = apply_local_candidates(
                    current_auto_segments, rebound_timing,
                )
                auto_trace["abstained_count"] += len(timing_applied["abstentions"])
                if timing_applied["applied"]:
                    before_quality = evaluate(
                        current_auto_segments, post.get("coverage_final"),
                        unsafe_windows=windows,
                        require_independent=require_independent,
                        is_live=live_hint,
                        reference_attestation=r.get("reference_attestation"),
                    )
                    measured_result = _medir_cobertura_final(
                        {**r, "segments": timing_applied["segments"]}, job_id,
                        antes_fmt, audio_path, strip_internal=False,
                        live_hint=live_hint,
                    )
                    measured_post = measured_result.get("postpass_stats") or {}
                    measured_windows = measured_post.get("quality_windows") or []
                    timing_quality = evaluate(
                        timing_applied["segments"],
                        measured_post.get("coverage_final"),
                        unsafe_windows=measured_windows,
                        require_independent=require_independent,
                        is_live=live_hint,
                        reference_attestation=r.get("reference_attestation"),
                    )
                    old_score, new_score = (
                        before_quality.get("score"), timing_quality.get("score"),
                    )
                    accepted = (
                        before_quality.get("decision") != "pass"
                        and timing_quality.get("decision") == "pass"
                    ) or (
                        isinstance(old_score, (int, float))
                        and isinstance(new_score, (int, float))
                        and float(new_score) >= float(old_score) + 0.02
                        and len(measured_windows) < len(windows)
                    )
                    if accepted:
                        r = measured_result
                        post, windows = measured_post, measured_windows
                        auto_trace["status"] = "applied"
                        auto_trace["applied_count"] += len(timing_applied["applied"])
                        auto_trace["applied_actions"]["timing_reversible"] += len(
                            timing_applied["applied"],
                        )
                        auto_trace["result_segments_hash"] = _segments_hash(
                            timing_applied["segments"],
                        )
                    else:
                        auto_trace["status"] = (
                            "candidate_not_improved"
                            if auto_trace["applied_count"] == 0
                            else "applied"
                        )
                        auto_trace["abstained_count"] += len(
                            timing_applied["applied"],
                        )
                elif auto_trace["applied_count"] == 0 and auto_trace["status"] == "authorized":
                    auto_trace["status"] = "no_safe_candidate"
        except Exception as exc:
            logger.warning(
                "[AUTO-REPAIR] timing candidate generation failed "
                "error_type=%s job=%s",
                _safe_exception_code(exc), job_id,
            )
            if auto_trace["applied_count"] == 0:
                auto_trace["status"] = "timing_candidate_generation_failed"
            auto_trace["abstained_count"] += 1

    # One final owner of display boundaries, after all retries/formatting and
    # before the final quality verdict and immutable machine snapshot.
    from display_segmentation import run as segment_display
    from display_segmentation_policy import runtime_authorization as display_authorization
    display_previous_result = copy.deepcopy(r)
    display_before = copy.deepcopy(r.get("segments") or [])
    display_report = None
    try:
        from line_evidence import evidence_issues as display_parent_issues
        display_source = {
            "job_id": job_id, "audio_sha256": source_audio_sha256,
            "audio_revision": int(source_audio_revision or 0),
            "segments_revision": int(source_segments_revision or 0),
            "protected_quality_indices": sorted({
                issue["segment_index"] for issue in display_parent_issues(display_before)
            }),
        }
        display_fresh = bool(
            fresh_transcription and source_segments_revision == 0
            and len(source_audio_sha256) == 64 and source_audio_revision > 0
            and not r.get("approved_text_reuse")
        )
        display_rows, display_report, display_proposal = segment_display(
            display_before, source=display_source, fresh=display_fresh,
            authorization=display_authorization(),
        )
        if display_report and display_report.get("applied_count"):
            from display_segmentation import digest as display_digest
            expected_display_hash = display_digest(display_rows)
            r["segments"] = display_rows
            # Old counts/indices belong to the old cards. Remeasure without
            # allowing the stable-pitch measurement helper to retime them.
            r["postpass_stats"] = dict(r.get("postpass_stats") or {})
            for key in ("coverage_final", "quality_windows", "voiced_gaps_v2"):
                r["postpass_stats"].pop(key, None)
            r = _medir_cobertura_final(
                r, job_id, antes_fmt, audio_path, strip_internal=False,
                live_hint=live_hint, allow_timing_mutation=False,
            )
            if display_digest(r.get("segments")) != expected_display_hash:
                raise ValueError("post_segmentation_timing_changed")
            post = r.get("postpass_stats") or {}
            windows = post.get("quality_windows") or []
            from machine_evidence import snapshot_hash
            display_report["source_snapshot_sha256"] = snapshot_hash(display_before)
            display_report["source_segments_hash"] = _segments_hash(display_before)
            r["_pre_display_segmentation_segments"] = display_before
        if display_proposal is not None:
            r["_display_segmentation_proposal"] = display_proposal
    except Exception as exc:
        # Optional segmentation can abstain, never leave a partially changed
        # document or certify old per-card metrics against the new structure.
        r = display_previous_result
        post = r.get("postpass_stats") or {}
        windows = post.get("quality_windows") or []
        display_report = {
            "policy_version": "display-phrases-v1", "status": "unavailable",
            "failure_code": _safe_exception_code(exc), "applied_count": 0,
            "before": len(display_before), "after": len(display_before),
        }
        r.pop("_pre_display_segmentation_segments", None)
        logger.warning("[DISPLAY-SEGMENTATION] abstained job=%s error_type=%s",
                       job_id, _safe_exception_code(exc))

    # Segmentation has finished. Extend only these final cards, then rebuild
    # the quality metrics without enabling another timing mutation pass.
    _fresh_endpoint_owner = bool(
        fresh_transcription and source_segments_revision == 0
        and len(source_audio_sha256) == 64 and source_audio_revision > 0
    )
    r = _finalize_vocal_continuity(
        r, audio_path, fresh_transcription=_fresh_endpoint_owner,
    )
    continuity_report = (r.get("postpass_stats") or {}).get("vocal_continuity") or {}
    # Fin de línea = fin de la voz. Con `apply` es el único dueño del fin
    # (vocal continuity y la cola de pitch quedan `superseded`); con
    # `observe` mide sobre el resultado final sin tocarlo.
    _stem_attempted = False
    _prefetched_env = None
    try:
        import voice_end_timing as _ve
        from vocal_continuity import _protected_document as _prot
        if (_fresh_endpoint_owner and _ve.mode() in ("observe", "apply")
                and not _prot(r)):
            # La regla sólo lee el stem cacheado; en una subida nueva todavía
            # no existe. Se pide una vez (misma clave de caché) y, si falla,
            # se sigue con el hold fijo sin bloquear la transcripción.
            import vocal_sep as _vsep
            if _vsep.is_enabled():
                _stem_attempted = True
                _prefetched_env = await asyncio.wait_for(
                    asyncio.to_thread(_prefetch_voice_end_stem, audio_path),
                    timeout=_vsep.thread_budget_s(),
                )
    except Exception as exc:
        logger.info("[VOICE_END] stem prefetch abstained error_type=%s",
                    _safe_exception_code(exc))
    r = _finalize_voice_end_timing(
        r, audio_path, fresh_transcription=_fresh_endpoint_owner,
        stem_attempted=_stem_attempted, prefetched_envelope=_prefetched_env,
    )
    voice_end_report = (r.get("postpass_stats") or {}).get("voice_end_timing") or {}
    if continuity_report.get("applied_count") or voice_end_report.get("applied_count"):
        r = _medir_cobertura_final(
            r, job_id, antes_fmt, audio_path, strip_internal=False,
            live_hint=live_hint, allow_timing_mutation=False,
        )
    post = r.get("postpass_stats") or {}
    windows = post.get("quality_windows") or []

    diagnostics = retry_stats.get("structural_hybrid_diagnostics") or []
    acoustic_evidence = diagnostics[-1].get("evidence") if diagnostics else None
    from quality_jobs import _sanitize_analytical_evidence

    final = evaluate(
        r.get("segments") or [], post.get("coverage_final"),
        unsafe_windows=windows,
        retry_stats=_sanitize_analytical_evidence(retry_stats),
        require_independent=require_independent,
        is_live=live_hint,
        acoustic_evidence=_sanitize_analytical_evidence(acoustic_evidence),
        reference_attestation=r.get("reference_attestation"),
    )
    final["initial_decision"] = initial.get("decision")
    final["initial_score"] = initial.get("score")
    final["evaluated_revision"] = 0
    final_metrics = dict(final.get("metrics") or {})
    final_metrics["is_live"] = bool(live_hint)
    if live_hint:
        from lyric_content_policy import EDITORIAL_POLICY_ID
        final_metrics["editorial_policy_id"] = EDITORIAL_POLICY_ID
    # Preserve why auto-LID abstained.  The old single ``unknown`` value
    # collapsed valid bilingual/low-evidence abstentions together with a
    # persistence failure, making the 10/30 campaign result impossible to
    # autopsy.  A final-row singleton is safe to persist as the detected
    # language; mixed and insufficient evidence remain explicit abstentions.
    from transcription_language import diagnose_language_state
    lid_diagnostic = diagnose_language_state(r, language)
    detected_languages = list(lid_diagnostic["detected_languages"])
    resolved_language = str(language or "").strip().lower()
    if not resolved_language and len(detected_languages) == 1:
        resolved_language = detected_languages[0]
    final_metrics["language"] = str(resolved_language or "unknown")[:16]
    final_metrics["detected_languages"] = detected_languages
    final_metrics["mixed_language"] = bool(lid_diagnostic["mixed_language"])
    final_metrics["lid_status"] = (
        "known" if resolved_language else lid_diagnostic["classification"]
    )
    # Persist the paired LoRA↔base disagreement as a song-level routing
    # feature. It is computed before internal witness streams are stripped,
    # uses no reference lyrics, and remains advisory until calibration signs
    # the router gate.
    # Contador de llamadas reales al ASR vs cache hits. La procedencia ya
    # distingue "replicate_raw" de "cache_hit_raw"; acá se agrega para que
    # cualquier reporte pueda declarar si el ASR corrió, sin auditar a mano.
    try:
        asr_calls = {"whisperx_real_calls": 0, "whisperx_cache_hits": 0}
        for hypothesis in (r.get("_recognition_hypotheses") or []):
            if not isinstance(hypothesis, dict):
                continue
            transformation = str(hypothesis.get("transformation") or "")
            if transformation == "cache_hit_raw":
                asr_calls["whisperx_cache_hits"] += 1
            elif transformation == "replicate_raw" or transformation.startswith("replicate_raw:offset="):
                asr_calls["whisperx_real_calls"] += 1
        asr_calls["asr_actually_ran"] = asr_calls["whisperx_real_calls"] > 0
        final_metrics["asr_calls"] = asr_calls
    except Exception:
        pass

    try:
        from lora_family import song_disagreement_score
        router_signal = song_disagreement_score(
            r.get("_asr_words") or [], r.get("_lora_asr_words") or [],
        )
        if router_signal is not None:
            final_metrics["difficulty_router"] = router_signal
    except Exception:
        # Optional telemetry must never make a valid transcription fail.
        # Missing witnesses force router abstention rather than agreement.
        pass
    if isinstance(post.get("vocal_continuity"), dict):
        final["vocal_continuity"] = dict(post["vocal_continuity"])
    if isinstance(post.get("voice_end_timing"), dict):
        # Evidencia por línea (observe/apply): queda en transcription_quality.
        final["voice_end_timing"] = dict(post["voice_end_timing"])
    final["metrics"] = final_metrics
    try:
        from quality_gate_a import attach_transcription_gate
        attach_transcription_gate(final, result=r, job_id=job_id)
    except Exception as exc:
        logger.warning(
            "[QUALITY-GATE] shadow abstained error_type=%s job=%s",
            _safe_exception_code(exc), job_id,
        )
    # Fase 5.2 (EVIDENCE_PERSIST_V2): señales por línea que hoy se tiran,
    # escritas sobre los segmentos finales antes de congelar la versión 0.
    # Solo agrega claves: segments_hash y las decisiones no cambian.
    try:
        import line_signals_v2
        if line_signals_v2.enabled():
            line_signals_v2.attach(
                r, final_metrics,
                asr_words=r.get("_asr_words") or [],
                independent_words=r.get("_independent_asr_words") or [],
                voiced_gaps=(r.get("postpass_stats") or {}).get("voiced_gaps_v2") or [],
                voiced_gap_warn_s=float(os.environ.get("VOICED_GAP_WARN_S", "10")),
            )
    except Exception as exc:  # noqa: BLE001 — telemetría: nunca rompe el job
        logger.warning("[LINE_SIGNALS_V2] sin escribir job=%s: %s",
                       job_id, _safe_exception_code(exc))
    _refresh_song_timing_trust(r, job_id)
    if auto_trace["status"] == "authorized":
        auto_trace["status"] = (
            "no_safe_candidate" if auto_trace["attempted"] else "not_needed"
        )
    final["auto_repair"] = auto_trace
    if display_report is not None:
        if display_report.get("applied_count"):
            from machine_evidence import snapshot_hash
            display_report["result_snapshot_sha256"] = snapshot_hash(r.get("segments") or [])
        final["display_segmentation"] = display_report
    r["transcription_quality"] = final
    if auto_trace["applied_count"] > 0:
        # Keep the exact machine output before automatic changes in the
        # tenant-private evidence, so an untouched result can be restored.
        from machine_evidence import snapshot_hash
        r["_pre_auto_repair_segments"] = original_segments
        auto_trace["source_snapshot_sha256"] = snapshot_hash(original_segments)
    if final["decision"] == "pass":
        logger.info("[QUALITY-GATE] PASS score=%s job=%s", final["score"], job_id)
    else:
        logger.warning(
            "[QUALITY-GATE] REVIEW_REQUIRED score=%s reasons=%s windows=%d job=%s",
            final["score"], [x.get("code") for x in final["reasons"]],
            len(windows), job_id,
        )
    # Capture the private recognition streams before removing transport-only
    # keys.  Persistence later binds this to EditorDocument.original_segments
    # in the same transaction that exposes the job to the editor.
    from recognition_provenance import clear_collection, snapshot_into_result
    from machine_evidence import build_machine_evidence
    try:
        snapshot_into_result(r)
        r["_machine_evidence"] = build_machine_evidence(r)
    finally:
        clear_collection()
    r.pop("_asr_words", None)
    r.pop("_independent_asr_words", None)
    r.pop("_pre_anchor_provider_segments", None)
    r.pop("_reference_line_contract", None)
    r.pop("_pre_auto_repair_segments", None)
    r.pop("_pre_display_segmentation_segments", None)
    r.pop("_display_segmentation_proposal", None)
    r.pop("_transcription_source", None)
    r.pop("_recognition_hypotheses", None)
    r.pop("_recognition_attempt_count", None)
    r.pop("_reconcile_capture", None)
    r.pop("_pipeline_observation", None)
    r.pop("_primary_asr_family", None)
    r.pop("_independent_asr_family", None)
    r.pop("_lora_asr_words", None)
    r.pop("_lora_asr_family", None)
    r.pop("_lora_family_role", None)
    return r


def _line_gap_assignment(job_id: str) -> dict | None:
    """Brazo de la prueba del aire mínimo, o None. Nunca rompe la transcripción."""
    try:
        import line_gap_experiment
        from database import Job, SessionLocal

        db = SessionLocal()
        try:
            job = db.query(Job).filter(Job.job_id == job_id).first()
            return line_gap_experiment.assign(db, job) if job is not None else None
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001 — sin asignación = brazo A sin registro
        logger.warning("[LINE_GAP_AB] job=%s sin asignación: %s", job_id, type(exc).__name__)
        return None


def _record_line_gap_exposure(job_id: str, assignment: dict, stats: dict) -> None:
    try:
        import line_gap_experiment
        from database import SessionLocal

        db = SessionLocal()
        try:
            line_gap_experiment.record_exposure(db, job_id, assignment, stats)
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[LINE_GAP_AB] job=%s exposición sin registrar: %s", job_id, type(exc).__name__)


def run_transcription_job(
    job_id: str,
    audio_path: str,
    *,
    language: str = "",
    artist: str = "",
    title: str = "",
    filename: str = "",
    live: bool = False,
    anchor_lyrics: str = "",
    reference_required: bool = False,
    workload_class: str = "interactive",
    pipeline_stage: str = "full",
    parallel_audio_reference: bool = False,
    catalog_reference: dict | None = None,
) -> dict:
    """RQ entry point — sync wrapper around `_run_transcription_for_job`.

    Persiste el resultado (segments, reference_lyrics, etc.) en el row del
    job vía `update_job`. Marca status `transcribed` en éxito, o
    `transcription_failed` con `error_message` en error.

    Devuelve el mismo dict que el handler legacy para que /transcription-status
    pueda servirlo idéntico al frontend.
    """
    # Observability 2026-06-10: toda línea de log de este job lleva job_id.
    from observability import set_job_log_context
    set_job_log_context(job_id)
    from reconcile_capture import record_result as _record_reconcile_result

    # 0. Guard de reintento (incidente 2026-08-26, UMG Chile).
    #
    # `Retry(max=2, interval=10)` en queue_jobs re-encola el job cuando el
    # work-horse muere — y muere por SIGKILL de `monitor_work_horse` a
    # `job_timeout + 60s` si el proceso no cierra limpio. Hasta acá NO había
    # ningún guard: el reintento volvía a poner el job en "transcribing" y
    # rehacía TODO, pagando demucs + whisperX otra vez para tirar el
    # resultado (el job ya estaba terminal). Medido: 3 corridas del mismo job
    # en 65 min, las tres facturadas.
    #
    # Un fallo por deadline es determinista: si agotó 900s, los vuelve a
    # agotar. Se descarta. Los transitorios (red, 5xx) siguen reintentándose,
    # que es para lo que se puso el Retry.
    if _should_discard_retry(job_id):
        logger.warning(
            "[TRANSCRIBE-WORKER] descarto reintento job=%s — el fallo previo "
            "fue por deadline (determinista); reintentarlo sólo vuelve a "
            "pagar Replicate", job_id,
        )
        return {
            "job_id": job_id, "status": "discarded",
            "reason": "non_retryable_previous_failure",
        }

    # Lazy import — main.py es pesado y el worker no debería pagarlo si
    # corre otros queues. asyncio.run abre/cierra su propio event loop por job,
    # que es lo que queremos (jobs independientes, sin event-loop leak).
    from main import (  # type: ignore
        _validate_audio_file_on_disk,
        _looks_live, _maybe_anchor_align, _maybe_ctc_retime,
        _maybe_adlib_filter, _maybe_chorus_snap, _maybe_gap_rescue,
        _maybe_phrase_segment, _maybe_repetition_reconcile,
        _maybe_timing_consistency, _maybe_word_vote, _maybe_lora_family,
        _resolve_postprocess_language, _run_transcription_for_job,
    )
    from jobs import update_job
    import storage

    if not filename:
        filename = os.path.basename(audio_path)

    if pipeline_stage not in {"full", "separation"}:
        return _fail(job_id, "Etapa de transcripción inválida.")

    # 1. Expose the durable stage before materialising the official audio.
    try:
        update_job(
            job_id,
            status="separating" if pipeline_stage == "separation" else "transcribing",
            current_step=(
                "transcribe.isolate_vocals"
                if pipeline_stage == "separation"
                else "transcribe.prepare"
            ),
            progress=2,
        )
    except Exception as exc:
        logger.warning(
            "[TRANSCRIBE-WORKER] failed to flip status error_type=%s",
            _safe_exception_code(exc),
        )

    # 2. Si el archivo no está en disco (ej. worker en container distinto al
    #    handler que recibió el upload), descargarlo de R2. Usamos
    #    get_job_model con una session propia — get_job() requería un db arg
    #    posicional y to_dict() no incluye input_r2_key (bug 2026-05-23).
    if not os.path.exists(audio_path):
        from database import SessionLocal
        from jobs import get_job_model
        input_r2_key = None
        _db = SessionLocal()
        try:
            row = get_job_model(_db, job_id)
            input_r2_key = (row.input_r2_key if row else None)
        except Exception as exc:
            logger.warning(
                "[TRANSCRIBE-WORKER] get_job_model failed job=%s error_type=%s",
                job_id, _safe_exception_code(exc),
            )
        finally:
            _db.close()
        if not input_r2_key:
            return _fail(job_id, "input_r2_key missing [v2-fix] — no se puede materializar el audio para transcribir.")
        os.makedirs(os.path.dirname(audio_path), exist_ok=True)
        if not storage.download_object(input_r2_key, audio_path):
            return _fail(job_id, "No pudimos leer el archivo subido. Reintentá en unos segundos.")

    # The async worker is the first process that materializes the R2 object.
    # Validate here instead of downloading once in API and once again here.
    # A corrupt upload is persisted as transcription_failed and the existing
    # polling UI exposes the retryable error to the operator.
    try:
        _validate_audio_file_on_disk(filename, audio_path)
    except Exception as exc:
        error_type = _safe_exception_code(exc)
        logger.warning(
            "[TRANSCRIBE-WORKER] audio validation failed job=%s error_type=%s",
            job_id, error_type,
        )
        return _fail(
            job_id,
            f"Archivo de audio inválido. Código: {error_type}.",
        )

    from quality_cache import sha256_file
    source_audio_sha256 = sha256_file(audio_path)
    source_audio_revision = 0
    source_segments_revision = 0
    fresh_transcription = False
    language_forced = False
    # Establish the immutable source identity before the expensive pipeline.
    # Direct browser PUTs necessarily start at a mutable upload key because
    # the server does not see their bytes; the first worker materialization
    # promotes that object to its content-addressed destination.
    from database import Job as _IdentityJob, SessionLocal as _IdentitySession
    _reuse_tenant_id = ""
    _identity_db = _IdentitySession()
    try:
        _identity_row = (
            _identity_db.query(_IdentityJob)
            .filter(_IdentityJob.job_id == job_id)
            .with_for_update().first()
        )
        if _identity_row is None:
            return {"job_id": job_id, "status": "discarded", "reason": "job_not_found"}
        if (
            _identity_row.input_audio_sha256
            and str(_identity_row.input_audio_sha256) != source_audio_sha256
        ):
            return {
                "job_id": job_id, "status": "discarded",
                "reason": "source_audio_changed",
            }
        if storage.is_enabled():
            immutable_key = storage.content_addressed_input_key(
                str(_identity_row.tenant_id or ""), job_id,
                source_audio_sha256, filename,
            )
            if str(_identity_row.input_r2_key or "") != immutable_key:
                # upload_file is idempotent at the content-addressed key and
                # avoids trusting a mutable source object after validation.
                if storage.upload_file(audio_path, immutable_key) != immutable_key:
                    raise RuntimeError("content_addressed_audio_promotion_failed")
                _identity_row.input_r2_key = immutable_key
            _identity_row.input_audio_etag = (
                storage.object_etag(immutable_key) or source_audio_sha256
            )
        elif not _identity_row.input_audio_etag:
            _identity_row.input_audio_etag = source_audio_sha256
        if not _identity_row.input_audio_sha256:
            _identity_row.input_audio_sha256 = source_audio_sha256
        if int(_identity_row.audio_revision or 0) <= 0:
            _identity_row.audio_revision = max(
                1, int(_identity_row.audio_revision or 0),
            )
        source_audio_revision = int(_identity_row.audio_revision or 0)
        source_segments_revision = int(_identity_row.segments_revision or 0)
        from display_segmentation_policy import fresh_job
        fresh_transcription = fresh_job(_identity_db, _identity_row)
        # A reviewer asked to hear the song again in an explicit language
        # (editor_retranscription). The choice is a human decision about this
        # recording, so a mixed reference must not demote it to auto-LID.
        from editor_retranscription import for_attempt as _retranscription_for_attempt
        from jobs import current_job_attempt_id
        _retranscription_row = _retranscription_for_attempt(
            _identity_db, job_id, current_job_attempt_id("transcription"),
        )
        language_forced = bool(
            _retranscription_row is not None
            and _retranscription_row.status in {"pending", "failed"}
            and str(language or "").strip()
        )
        _reuse_tenant_id = str(_identity_row.tenant_id or "")
        _identity_db.commit()
    finally:
        _identity_db.close()

    if pipeline_stage == "separation":
        # Phase A only computes and validates the content-addressed stem.  The
        # campaign reconciler releases Phase B after every song is either
        # separation_ready or terminal red.  No ASR/Gemini/background/render
        # work is reachable from this branch.
        import vocal_sep
        if not vocal_sep.is_enabled():
            return _fail(job_id, "Separación vocal requerida pero deshabilitada.")
        stem_path = None
        try:
            stem_path = vocal_sep.separate_vocals(audio_path)
            if not stem_path:
                return _fail(job_id, "No se pudo preparar la separación vocal.")
            update_job(
                job_id,
                status="separation_ready",
                current_step="transcribe.separation_ready",
                progress=20,
            )
            try:
                from batch_campaigns import ensure_campaign_reconciler_scheduled
                ensure_campaign_reconciler_scheduled()
            except Exception as exc:
                logger.warning(
                    "[TRANSCRIBE-WORKER] separation ready but campaign wake-up "
                    "failed job=%s error_type=%s",
                    job_id, _safe_exception_code(exc),
                )
            return {
                "job_id": job_id,
                "status": "separation_ready",
                "audio_sha256": source_audio_sha256,
                "audio_revision": source_audio_revision,
            }
        finally:
            if stem_path:
                try:
                    os.unlink(stem_path)
                except OSError:
                    pass

    # Fase 3 (APPROVED_TEXT_REUSE_ENABLED, default off): si este mismo audio
    # ya tiene una versión aprobada por un humano en el tenant, su texto entra
    # como ancla. Nunca pisa una letra pegada por el operador.
    approved_reuse = None
    if _approved_reuse_enabled() and not (anchor_lyrics or "").strip():
        approved_reuse = _approved_text_for_audio(
            _reuse_tenant_id, source_audio_sha256, exclude_job_id=job_id,
        )
        if approved_reuse:
            logger.info("[APPROVED-REUSE] candidate job=%s from=%s lines=%s",
                        job_id, approved_reuse["from_job_id"], approved_reuse["line_count"])

    # 3. Llamar al pipeline async existente. `request` y `current_user` son
    #    ignorados dentro del cuerpo (verified) — passing None es seguro.
    try:
        async def _run_with_retime():
            r = await _run_transcription_for_job(
                None, None, job_id, audio_path,
                language=language, artist=artist, title=title, filename=filename,
                live=live, reference_required=reference_required,
                workload_class=workload_class,
                parallel_audio_reference=parallel_audio_reference,
                transcription_source={
                    "job_id": job_id, "audio_sha256": source_audio_sha256,
                    "audio_revision": source_audio_revision,
                    "segments_revision": source_segments_revision,
                    "fresh": fresh_transcription,
                },
                **({"force_language": True} if language_forced else {}),
            )
            from recognition_provenance import resume_from_result
            resume_from_result(r)
            # Immutable provider evidence must exist before anchor CTC or any
            # other timing/content post-pass can replace words and bounds.
            from line_evidence import freeze_result_provider_evidence
            r = freeze_result_provider_evidence(r)
            _record_reconcile_result(r, "post:freeze_result_provider_evidence")
            _effective_live = live or _looks_live(title, filename)
            _effective_reference, _sheet_status = await _effective_catalog_reference(
                catalog_reference,
                artist=artist, title=title,
                source_audio_sha256=source_audio_sha256,
                audio_path=audio_path, live=_effective_live,
                reference_required=reference_required,
            )
            r = await _maybe_apply_catalog_reference(
                r,
                audio_path,
                job_id,
                _effective_reference,
                source_audio_sha256,
                live=_effective_live,
                aligner=_maybe_anchor_align,
            )
            if (_effective_reference is not catalog_reference
                    and isinstance(r, dict)
                    and isinstance(r.get("catalog_reference"), dict)):
                # Provenance: la planilla no traía letra; lo que entró al gate
                # fue el candidato lrclib. Queda en transcription_quality.
                r["catalog_reference"]["sheet_reference_status"] = _sheet_status
            _record_reconcile_result(r, "post:_maybe_apply_catalog_reference")
            # Post-pases gateados, en lockstep con los dos endpoints HTTP
            # (/transcribe y /transcribe-uploaded). ESTE es el camino que
            # usa el frontend real (enqueue → ShortWorker), así que si acá
            # falta un wrapper, el usuario NO lo recibe aunque los endpoints
            # sí lo tengan (bug 05/07: el filtro de ad-libs estaba en los
            # endpoints pero no acá → los 'uh' salían fragmentados en prod).
            #   1. CTC re-time (CTC_ALIGN_ENABLED, default off)
            #   2. filtro de fantasmas + colapso de ad-libs (ADLIB_CONSENSUS_
            #      ENABLED, default off) — corre aunque CTC declinó.
            # Versión B (ANCHOR_LYRICS_ENABLED, default off): si el operador
            # pegó la letra oficial, anclarla con CTC ANTES del retime normal.
            # Si ancló (timing_source == "anchor_ctc"), saltear el retime CTC
            # de la cascada — los segments YA tienen la letra oficial y timing
            # de uno de los alineadores aceptados. Si todos declinan, fallar
            # cerrado: nunca publicar ASR libre en lugar del texto entregado.
            if (anchor_lyrics or "").strip():
                r = await _maybe_anchor_align(r, audio_path, job_id,
                                              anchor_lyrics)
                _record_reconcile_result(r, "post:_maybe_anchor_align")
                if (
                    isinstance(r, dict)
                    and (r.get("anchor_alignment") or {}).get("status")
                    == "declined"
                ):
                    raise RuntimeError("operator_reference_alignment_declined")
            elif approved_reuse is not None:
                r = await _maybe_apply_approved_reuse(
                    r, audio_path, job_id, approved_reuse, aligner=_maybe_anchor_align,
                )
                _record_reconcile_result(r, "post:_maybe_apply_approved_reuse")
            if not (isinstance(r, dict)
                    and r.get("timing_source") == "anchor_ctc"):
                r = await _maybe_ctc_retime(r, audio_path, job_id, artist, title,
                                            language=language or "")
                _record_reconcile_result(r, "post:_maybe_ctc_retime")
            _post_lang = _resolve_postprocess_language(
                language, r, job_id=job_id,
            )
            r = await _maybe_adlib_filter(
                r, audio_path, job_id,
                live_hint=live or _looks_live(title, filename),
                language=_post_lang,
            )
            _record_reconcile_result(r, "post:_maybe_adlib_filter")
            r = _maybe_repetition_reconcile(r, job_id)
            _record_reconcile_result(r, "post:_maybe_repetition_reconcile")
            r = await _maybe_gap_rescue(r, audio_path, job_id, _post_lang)
            _record_reconcile_result(r, "post:_maybe_gap_rescue")
            r = await _maybe_lora_family(r, audio_path, job_id, _post_lang)
            _record_reconcile_result(r, "post:_maybe_lora_family")
            r = await _maybe_word_vote(
                r, audio_path, job_id, _post_lang,
                live_hint=live or _looks_live(title, filename),
            )
            _record_reconcile_result(r, "post:_maybe_word_vote")
            r = _maybe_chorus_snap(r, job_id)
            _record_reconcile_result(r, "post:_maybe_chorus_snap")
            r = _maybe_phrase_segment(r, job_id)
            _record_reconcile_result(r, "post:_maybe_phrase_segment")
            from lyrics_format import format_lyrics_pass as _fmt
            _antes = _coverage_de(r)
            r = await _fmt(r, language=_post_lang)
            _record_reconcile_result(r, "post:_fmt")
            r = _drop_final_credit_hallucinations(r, job_id)
            _record_reconcile_result(r, "post:_drop_final_credit_hallucinations")
            # Canción con el timing caído entero (SONG_TIMING_TRUST_MODE,
            # observe por defecto): se mide y, sólo en shadow/apply, se
            # re-alinea contra la letra oficial certificada, copiando el
            # TIEMPO a las líneas de la máquina sin tocar su texto. Va antes
            # del invariante final para que éste también lo normalice.
            r = await _maybe_song_timing_trust(
                r, audio_path, job_id, live=_effective_live, aligner=_maybe_anchor_align,
            )
            _record_reconcile_result(r, "post:_maybe_song_timing_trust")
            # Último post-pase: re-encuadra cada cartel a sus propias palabras
            # (audit 2026-08-13). Va al final porque todas las etapas de
            # arriba pueden haber movido start/end o words de forma
            # independiente. Lockstep con los dos caminos HTTP de main.py.
            r = _maybe_timing_consistency(r, job_id)
            _record_reconcile_result(r, "post:_maybe_timing_consistency")
            r = await _quality_gate_and_retry(
                r, audio_path, job_id, _post_lang, _antes,
                _maybe_timing_consistency,
                live_hint=live or _looks_live(title, filename),
                source_audio_sha256=source_audio_sha256,
                source_audio_revision=source_audio_revision,
                source_segments_revision=source_segments_revision,
                fresh_transcription=fresh_transcription,
            )
            if isinstance(r.get("catalog_reference"), dict):
                quality = dict(r.get("transcription_quality") or {})
                quality["catalog_reference"] = {
                    **r["catalog_reference"], "source_audio_revision": source_audio_revision,
                }
                r["transcription_quality"] = quality
            if isinstance(r.get("approved_text_reuse"), dict):
                quality = dict(r.get("transcription_quality") or {})
                quality["approved_text_reuse"] = dict(r["approved_text_reuse"])
                r["transcription_quality"] = quality
            if isinstance(r.get("song_timing_trust"), dict):
                quality = dict(r.get("transcription_quality") or {})
                quality["song_timing_trust"] = dict(r.pop("song_timing_trust"))
                r["transcription_quality"] = quality
            from delivery_repair_shadow import attach_delivery_repair_shadow
            return attach_delivery_repair_shadow(
                r,
                artist=artist,
                title=title,
                filename=filename,
                is_live=live or _looks_live(title, filename),
            )

        async def _run_with_language_probe():
            # Independent, lyric-free check of the SUNG language, in parallel
            # with the ASR (it never feeds the ASR). Persisted below as
            # transcription_quality.language_probe; the language contract
            # compares it line by line with the delivered lyrics. Incident
            # 2026-11-18: WhisperX auto-LID translated Spanish verses into
            # English and no check fired without a reference.
            from language_probe import enabled as _probe_enabled
            from language_probe import probe_sung_languages
            probe_task = (
                asyncio.ensure_future(asyncio.to_thread(probe_sung_languages, audio_path))
                if _probe_enabled() else None
            )
            try:
                r = await _run_with_retime()
            except BaseException:
                if probe_task is not None:
                    probe_task.cancel()
                raise
            if probe_task is not None and isinstance(r, dict):
                try:
                    probe = await asyncio.wait_for(probe_task, timeout=240)
                except Exception as probe_exc:
                    logger.warning("[LANGUAGE-PROBE] not available job=%s: %s",
                                   job_id, type(probe_exc).__name__)
                    probe = {"schema": "sung-language-probe-v1", "source": "gemini",
                             "status": "unavailable", "reason": "worker_timeout",
                             "main_language": None, "languages": [], "sections": []}
                r["language_probe"] = probe
            return r

        # Prueba prospectiva del aire mínimo (LYRIC_MIN_GAP_AB_ENABLED): el
        # brazo se fija una vez por job y viaja por ContextVar a los polish.
        _gap_assignment = _line_gap_assignment(job_id)
        if _gap_assignment is None:
            result = asyncio.run(_run_with_language_probe())
        else:
            import lead_in as _gap_lead_in
            _gap_stats: dict = {}
            with _gap_lead_in.min_gap_override(int(_gap_assignment.get("gap_ms") or 0), _gap_stats):
                result = asyncio.run(_run_with_language_probe())
            _record_line_gap_exposure(job_id, _gap_assignment, _gap_stats)
    except Exception as exc:
        error_type = _safe_exception_code(exc)
        anchor_declined = str(exc) == "operator_reference_alignment_declined"
        log_failure = logger.warning if anchor_declined else logger.error
        log_failure(
            "[TRANSCRIBE-WORKER] job=%s failed error_type=%s "
            "expected_anchor_decline=%s",
            job_id, error_type, anchor_declined,
        )
        # OBSERVABILITY (audit 2026-05-24): the orchestrator catches +
        # re-raises, but worker process exceptions don't reach Sentry
        # via FastAPI's auto-capture. Capture explicitly here so prod
        # crashes are visible in the Sentry dashboard, not just stdout.
        if not anchor_declined:
            try:
                import sentry_sdk
                with sentry_sdk.push_scope() as scope:
                    scope.set_tag("job_id", job_id)
                    scope.set_tag("layer", "transcription_worker")
                    scope.set_tag("error_type", error_type)
                    sentry_sdk.capture_message(
                        "transcription_worker_failure", level="error",
                    )
            except Exception:
                pass  # never let Sentry failures break the error path
        if anchor_declined:
            return _fail(
                job_id,
                "Recibimos la letra oficial, pero no pudimos sincronizarla "
                "con seguridad. No la reemplazamos por una transcripción "
                "automática. Revisá que corresponda a esta versión del audio "
                "y reintentá.",
            )
        # Clasificamos sobre la EXCEPCIÓN, no sobre el mensaje al usuario:
        # `error_type` es sólo el nombre de la clase y perdería el texto
        # ("exceeded wall-clock budget") que distingue un deadline de un
        # fallo transitorio.
        return _fail(
            job_id,
            f"No pudimos completar la transcripción. Código: {error_type}.",
            error_code=classify_error_code(f"{error_type}: {exc}"),
        )

    # 4. Persistir el resultado en el row.
    #
    # BUG fix 2026-05-23: en el path sync legacy /transcribe-uploaded
    # devolvía los segments inline al frontend, que los guardaba después con
    # /save-segments. En el path async el frontend pollea /transcription-status
    # esperando los segments en el response. El worker DEBE persistirlos.
    # Sin esta línea los jobs terminaban como "transcribed" con segments=null
    # y el editor abría vacío.
    try:
        segments = result.get("segments") if isinstance(result, dict) else None
        machine_evidence = (
            result.pop("_machine_evidence", None)
            if isinstance(result, dict) else None
        )
        reference_lyrics = result.get("reference_lyrics", "") if isinstance(result, dict) else ""
        quality = None
        persisted_revision = 0
        persisted_hash = ""
        # INCIDENT 2026-05-25: this used to be `status="transcribed"`
        # — that broke `/generate` which checks for `transcribed_pending`
        # before letting the user submit ("Job is in state 'transcribed',
        # cannot generate."). The sync path (main.py:2715) always set
        # `transcribed_pending`; the async worker drifted from that
        # convention. The response of `/transcription-status` already
        # normalises `transcribed_pending` → `transcribed` for the
        # frontend (main.py:2778), so the editor sees `transcribed` and
        # `/generate` sees `transcribed_pending`. Same observable
        # behaviour as the legacy path, no frontend change needed.
        from database import AuditLog, Job, SessionLocal
        _persist_db = SessionLocal()
        try:
            row = (
                _persist_db.query(Job).filter(Job.job_id == job_id)
                .with_for_update().first()
            )
            if row is None:
                raise LookupError("job disappeared before transcription persistence")
            if (
                row.input_audio_sha256
                and str(row.input_audio_sha256) != source_audio_sha256
            ):
                logger.warning(
                    "[audio-occ] transcription result discarded job=%s "
                    "audio_identity_match=false",
                    job_id,
                )
                _persist_db.rollback()
                return {
                    "job_id": job_id, "status": "discarded",
                    "reason": "source_audio_changed",
                }
            if int(row.audio_revision or 0) != source_audio_revision:
                logger.warning(
                    "[audio-occ] transcription revision discarded job=%s "
                    "expected=%s actual=%s",
                    job_id, source_audio_revision, int(row.audio_revision or 0),
                )
                _persist_db.rollback()
                return {
                    "job_id": job_id, "status": "discarded",
                    "reason": "source_audio_revision_changed",
                }
            if not row.input_audio_sha256:
                row.input_audio_sha256 = source_audio_sha256
                row.input_audio_etag = source_audio_sha256
                row.audio_revision = max(1, int(row.audio_revision or 0))
            current_revision = int(row.segments_revision or 0)
            # Reviewer-requested re-transcription (editor_retranscription).
            # Only the attempt the archive row names, and only while it is
            # still the job's active attempt, may replace the frozen machine
            # snapshot; a human edit made meanwhile always wins.
            from editor_retranscription import (
                for_attempt as _retranscription_for_attempt,
                install_baseline as _install_retranscription_baseline,
                mark_applied as _mark_retranscription_applied,
                mark_discarded as _mark_retranscription_discarded,
            )
            from jobs import current_job_attempt_id
            _attempt_id = current_job_attempt_id("transcription")
            retranscription = _retranscription_for_attempt(
                _persist_db, job_id, _attempt_id, lock=True,
            )
            if retranscription is not None:
                _discard_reason = None
                if retranscription.status == "applied":
                    _discard_reason = "retranscription_already_applied"
                elif str(row.active_transcription_attempt_id or "") != str(_attempt_id):
                    _discard_reason = "retranscription_superseded"
                elif current_revision != int(retranscription.base_revision):
                    _discard_reason = "edited_during_retranscription"
                    _mark_retranscription_discarded(row, retranscription, _discard_reason)
                if _discard_reason:
                    logger.warning(
                        "[retranscribe] result discarded job=%s reason=%s",
                        job_id, _discard_reason,
                    )
                    _persist_db.commit()
                    return {"job_id": job_id, "status": "discarded",
                            "reason": _discard_reason}
            auto_trace = (
                result.get("transcription_quality", {}).get("auto_repair", {})
                if isinstance(result, dict)
                and isinstance(result.get("transcription_quality"), dict)
                else {}
            )
            if (
                int(auto_trace.get("applied_count") or 0) > 0
                and current_revision != source_segments_revision
            ):
                logger.warning(
                    "[auto-repair-occ] repaired snapshot discarded job=%s "
                    "expected_revision=%s actual_revision=%s",
                    job_id, source_segments_revision, current_revision,
                )
                _persist_db.rollback()
                return {
                    "job_id": job_id, "status": "discarded",
                    "reason": "source_segments_revision_changed",
                }
            display_trace = (result.get("transcription_quality") or {}).get("display_segmentation") or {}
            continuity_trace = (result.get("transcription_quality") or {}).get("vocal_continuity") or {}
            voice_end_trace = (result.get("transcription_quality") or {}).get("voice_end_timing") or {}
            if (
                retranscription is None
                and (display_trace.get("applied_count") or continuity_trace.get("applied_count")
                     or voice_end_trace.get("applied_count"))
            ):
                from display_segmentation_policy import fresh_job
                if current_revision != source_segments_revision or not fresh_job(_persist_db, row):
                    _persist_db.rollback()
                    return {"job_id": job_id, "status": "discarded",
                            "reason": "display_segmentation_source_changed"}
            if (
                retranscription is None
                and current_revision > 0 and segments != row.segments_json
            ):
                # An operator edited while the ASR was running. Preserve the
                # human version and do not attach a verdict for discarded data.
                logger.warning(
                    "[segments-occ] transcription result discarded job=%s revision=%s",
                    job_id, current_revision,
                )
                quality = None
            else:
                if not isinstance(segments, list):
                    raise RuntimeError("transcription_segments_missing")
                row.segments_json = segments
                if retranscription is not None:
                    # The previous baseline and human text were archived when
                    # the reviewer asked; install the new one as a NEW revision.
                    current_revision = _install_retranscription_baseline(
                        _persist_db, row, retranscription, segments,
                    )
                # Freeze the exact machine snapshot before the editor can
                # autosave. Lazy creation was too late for legacy clients:
                # their first save could become `original_segments`.
                from editor import get_or_create_document
                document = get_or_create_document(
                    _persist_db, job_id, row.tenant_id, segments,
                    initial_reason="transcription",
                )
                previous_quality = (
                    dict(row.transcription_quality)
                    if isinstance(row.transcription_quality, dict) else {}
                )
                quality = result.get("transcription_quality") if isinstance(result, dict) else None
                if isinstance(quality, dict):
                    quality = dict(quality)
                    quality["machine_evidence_required"] = True
                    quality["machine_evidence_schema"] = MACHINE_EVIDENCE_SCHEMA
                    quality["audio_sha256"] = source_audio_sha256
                    quality["audio_revision"] = int(row.audio_revision or 0)
                    quality["evaluated_revision"] = current_revision
                    quality["timing_source"] = row.timing_source or "unknown"
                    if retranscription is not None:
                        quality["forced_language"] = {
                            "language": retranscription.requested_language,
                            "previous_language": retranscription.previous_language,
                            "source": "reviewer_retranscription",
                            "retranscription_id": retranscription.id,
                        }
                    try:
                        from quality_learning_model import shadow_prediction_for_quality
                        quality["learning_shadow"] = shadow_prediction_for_quality(
                            quality, quality["timing_source"],
                        )
                    except Exception:
                        quality["learning_shadow"] = {
                            "available": False, "reason": "prediction_failed",
                            "mutated_segments": False,
                        }
                    from transcription_quality import segments_hash as _persisted_segments_hash
                    quality["segments_hash"] = _persisted_segments_hash(document.current_segments or [])
                    if isinstance(quality.get("display_segmentation"), dict) and quality["display_segmentation"].get("applied_count"):
                        from machine_evidence import snapshot_hash as _persisted_snapshot_hash
                        quality["display_segmentation"] = {
                            **quality["display_segmentation"],
                            "result_snapshot_sha256": _persisted_snapshot_hash(document.original_segments or []),
                        }
                    from transcription_quality import quality_fingerprint
                    quality["quality_fingerprint"] = quality_fingerprint(
                        quality,
                        revision=current_revision,
                        content_hash=str(quality.get("segments_hash") or ""),
                    )
                    row.transcription_quality = quality
                    from correction_learning import machine_snapshot_provenance
                    from editor import attach_machine_provenance
                    attach_machine_provenance(
                        _persist_db, job_id,
                        machine_snapshot_provenance(row, quality),
                        **({"revision": current_revision} if retranscription is not None else {}),
                    )
                    from quality_shadow import record_shadow_decision
                    record_shadow_decision(
                        _persist_db, row, quality,
                        previous_quality=previous_quality,
                        evaluation_stage=(
                            "terminal" if not quality.get("unsafe_windows")
                            else "initial"
                        ),
                    )
                quality = dict(
                    quality if isinstance(quality, dict)
                    else row.transcription_quality or {}
                )
                quality["machine_evidence_required"] = True
                quality["machine_evidence_schema"] = MACHINE_EVIDENCE_SCHEMA
                if isinstance(result.get("language_probe"), dict):
                    quality["language_probe"] = dict(result["language_probe"])
                if reference_required:
                    candidate = result.get("reference_hypothesis_candidate") or {}
                    from reference_hypothesis import build_from_candidate
                    hypothesis, manual_review = build_from_candidate(
                        candidate,
                        fallback_text=reference_lyrics,
                        audio_sha256=source_audio_sha256,
                        audio_revision=int(row.audio_revision or 0),
                    )
                    if manual_review:
                        quality["reference_hypothesis_unavailable"] = True
                        quality["manual_full_review_required"] = True
                    quality["reference_hypothesis"] = hypothesis
                row.transcription_quality = quality
                from machine_evidence import finalize_machine_evidence
                durable_evidence = finalize_machine_evidence(
                    machine_evidence,
                    original_segments=document.original_segments or [],
                    quality=quality,
                    audio_sha256=source_audio_sha256,
                    audio_revision=int(row.audio_revision or 0),
                )
                from editor import attach_machine_evidence, require_machine_snapshot
                attach_machine_evidence(_persist_db, document, durable_evidence)
                row.machine_snapshot_required = True
                require_machine_snapshot(row, document)
                row.status = "transcribed_pending"
                row.current_step = "editing"
                if retranscription is not None:
                    _mark_retranscription_applied(retranscription, current_revision)
                if str(row.workload_class or workload_class) == "batch":
                    # The review queue must be ordered before a human opens
                    # it. Persist the blind v2 verdict atomically with the
                    # transcription instead of relying on an operator script.
                    from scripts.emit_song_semaforo import ACTION, song_verdict
                    existing_verdict = next((
                        log for log in _persist_db.query(AuditLog).filter(
                            AuditLog.action == ACTION,
                        ).order_by(AuditLog.id.desc()).limit(1000).all()
                        if str((log.detail or {}).get("job_id") or "") == job_id
                    ), None)
                    # A forced-language re-transcription replaces the text the
                    # previous verdict was computed for.
                    if existing_verdict is None or retranscription is not None:
                        verdict = song_verdict(quality, segments=segments)
                        _persist_db.add(AuditLog(
                            user_id=None,
                            action=ACTION,
                            detail={
                                "job_id": job_id,
                                "filename": row.filename,
                                "tenant_id": row.tenant_id,
                                "job_status": row.status,
                                **verdict,
                                "emitted_at": datetime.now(timezone.utc).isoformat(),
                                "blind_review": True,
                            },
                        ))
            _persist_db.commit()
            persisted_revision = current_revision
            persisted_tenant_id = str(row.tenant_id or "")
            persisted_workload_class = str(row.workload_class or "interactive")
            persisted_hash = (
                quality.get("segments_hash") if isinstance(quality, dict) else None
            )
        finally:
            _persist_db.close()
        try:
            from ops_metrics import increment
            increment(f"{persisted_workload_class}_transcription_completed")
        except Exception:
            pass
        # Quality analysis is isolated from the latency-sensitive
        # transcription/bg_preview fleet.  It is suggestion-only and OCC-bound
        # to the exact revision/hash persisted above.
        if (
            isinstance(quality, dict)
            and quality.get("decision") != "pass"
            and quality.get("unsafe_windows")
        ):
            try:
                from queue_jobs import enqueue_transcription_quality
                enqueue_transcription_quality(
                    job_id, expected_revision=persisted_revision,
                    expected_segments_hash=persisted_hash or "",
                    filename=filename, tenant_id=persisted_tenant_id,
                )
            except Exception as enqueue_exc:
                logger.warning(
                    "[QUALITY-QUEUE] enqueue declined job=%s error_type=%s",
                    job_id, _safe_exception_code(enqueue_exc),
                )
        # The batch reference is persisted inside transcription_quality and
        # bound to audio SHA/revision above.  The legacy top-level text remains
        # response-only for backwards compatibility.
        if reference_lyrics:
            logger.info("[TRANSCRIBE-WORKER] job=%s ref_lyrics=%d chars (no persistido aún)",
                        job_id, len(reference_lyrics))
    except Exception as exc:
        logger.warning(
            "[TRANSCRIBE-WORKER] failed to persist final state error_type=%s",
            _safe_exception_code(exc),
        )
        return _fail(
            job_id,
            "No pudimos guardar la evidencia de la transcripción. Reintentá.",
        )
    return result


# Códigos de fallo que NO tiene sentido reintentar: son deterministas en el
# wall-clock, no baches transitorios. Si una corrida agotó su presupuesto de
# 900s, la siguiente va a agotar los mismos 900s — reintentarla sólo quema
# otro turno de worker y vuelve a pagar Replicate para tirar el resultado.
# Incidente 2026-08-26 (UMG Chile): el mismo job corrió 3 veces (21:47, 22:18,
# 22:52), las tres pagaron demucs + whisperX, y la 3ª siguió trabajando con el
# job YA en estado terminal ("[TIMING] set_timing_source skipped — job is in
# terminal state 'transcription_failed'").
#
# Lo que SÍ se reintenta: red, 5xx y cualquier otro error transitorio, que es
# el caso para el que se puso `Retry(max=2)` originalmente ("whisper hiccup").
_NON_RETRYABLE_ERROR_CODES = frozenset({
    "transcription_deadline",   # presupuesto de wall-clock agotado
    "transcription_cancelled",  # predicción cancelada por deadline
})

# Fragmentos que identifican un fallo por deadline en el texto de la excepción.
# `JobTimeoutException` es la death penalty de RQ; el `TimeoutError` con
# "exceeded wall-clock budget" lo emite `replicate_budget`.
_DEADLINE_ERROR_FRAGMENTS = (
    "jobtimeoutexception",
    "exceeded wall-clock budget",
    "task exceeded maximum timeout",
)


def classify_error_code(exc_or_msg) -> str:
    """Mapea una excepción (o su texto) al `error_code` que se persiste.

    Devuelve uno de `_NON_RETRYABLE_ERROR_CODES` cuando el fallo es un
    agotamiento de presupuesto, o "transcription_unknown" en cualquier otro
    caso (que sigue siendo reintentable).
    """
    text = str(exc_or_msg or "").lower()
    if any(f in text for f in _DEADLINE_ERROR_FRAGMENTS):
        return "transcription_deadline"
    if "cancel" in text and "prediction" in text:
        return "transcription_cancelled"
    return "transcription_unknown"


def _should_discard_retry(job_id: str) -> bool:
    """True si este job ya falló por una causa que reintentar no arregla.

    Lee el estado persistido en vez de inspeccionar la excepción del intento
    anterior: RQ no le pasa nada al reintento, y el work-horse pudo haber
    muerto por SIGKILL sin dejar rastro en memoria.

    Fail-open a propósito: si no podemos leer el job, dejamos correr el
    reintento. Un trabajo repetido es mucho más barato que negarle a un
    operador una transcripción que sí habría salido.
    """
    try:
        from database import SessionLocal
        from jobs import get_job_model
        db = SessionLocal()
        try:
            row = get_job_model(db, job_id)
            if row is None:
                return False
            if str(row.status or "") != "transcription_failed":
                return False
            return str(row.error_code or "") in _NON_RETRYABLE_ERROR_CODES
        finally:
            db.close()
    except Exception as exc:
        logger.warning(
            "[TRANSCRIBE-WORKER] no pude evaluar el guard de reintento "
            "job=%s error_type=%s — dejo correr el reintento",
            job_id, _safe_exception_code(exc),
        )
        return False


def _fail(job_id: str, error_msg: str, tb: str = "",
          error_code: str = "") -> dict:
    """Marca el job como transcription_failed con un mensaje para el frontend.

    ``tb`` se conserva sólo por compatibilidad de firma y se descarta. Un
    traceback puede incluir audio paths, respuestas ASR o letras.

    ``error_code`` decide si un reintento de RQ vuelve a hacer el trabajo o lo
    descarta — ver `_should_discard_retry`.
    """
    from jobs import update_job
    try:
        update_job(
            job_id,
            status="transcription_failed",
            current_step="error",
            error=error_msg[:500],
            error_code=(error_code or classify_error_code(error_msg))[:64],
        )
    except Exception as exc:
        logger.warning(
            "[TRANSCRIBE-WORKER] failed to persist error job=%s error_type=%s",
            job_id, _safe_exception_code(exc),
        )
    _settle_failed_retranscription(job_id)
    return {"job_id": job_id, "status": "transcription_failed", "error": error_msg}


def _settle_failed_retranscription(job_id: str) -> None:
    """A failed forced-language attempt leaves the previous text in review.

    Best effort: the status endpoint settles it lazily too (RQ kill/reaper).
    """
    try:
        from database import Job, SessionLocal
        from editor_retranscription import settle_stalled
        db = SessionLocal()
        try:
            job = db.query(Job).filter(Job.job_id == job_id).with_for_update().first()
            if job is not None and settle_stalled(db, job):
                db.commit()
            else:
                db.rollback()
        finally:
            db.close()
    except Exception as exc:
        logger.warning(
            "[retranscribe] could not settle failed attempt job=%s error_type=%s",
            job_id, _safe_exception_code(exc),
        )
