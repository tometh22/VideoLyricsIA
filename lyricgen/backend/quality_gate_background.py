"""Sensitive-background detector (Gate B, chosen image, not the MP4).

Looks at the background the operator already picked and asks the same Gemini
vision client the repo uses for extended background QC. It flags people,
weapons, and blood/violence.

Starts in ``shadow``: a hit is a visible alert and does not block publication.
``QUALITY_GATE_BACKGROUND_MODE=enforce`` is wired and blocks those hits.
``QUALITY_GATE_BACKGROUND_KILL=1`` forces ``shadow`` immediately, no code deploy.

A failed or unreadable call is ``ERROR`` or ``NOT_EVALUATED``, never ``PASS``.
One still frame per asset. The result is cached by the sha256 of the bytes
sent to the model so a republish does not pay again.

Cost ceiling (recorded on the first call as ``incremental_cost_usd``):
Gemini 2.5 Flash, one image. About 600 input tokens at $0.30/1M plus about
150 output tokens at $2.50/1M is roughly $0.0006. We record $0.001 so the
ledger never undercounts a successful call. A cache hit records 0.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import time
from typing import Any, Callable

logger = logging.getLogger("genly.quality_gate")

DETECTOR_VERSION = "B-SENS@1"
SCHEMA = "genly.quality_gate.v1"
MODE_ENV = "QUALITY_GATE_BACKGROUND_MODE"
KILL_ENV = "QUALITY_GATE_BACKGROUND_KILL"
COST_ENV = "QUALITY_GATE_BACKGROUND_USD_PER_CALL"
# Gemini 2.5 Flash public rates, one still, thinking off. Ceiling, not a quote.
DEFAULT_USD_PER_CALL = 0.001
_MAX_BYTES = 8_000_000
_MEMORY: dict[str, tuple[float, dict]] = {}
_FAIL_TTL_S = 60.0

PROMPT = (
    "Look at this music-video background. Reply with JSON only. "
    "people=true when a real person or a realistic human figure is visible, "
    "including a soldier, a face, a crowd or a body. "
    "weapon=true when a firearm, a blade presented as a weapon, or an explosive "
    "is visible. "
    "violence=true when blood, a wound, gore, or a violent act is visible. "
    "Red light, paint, wine or fabric alone is not violence. "
    '{"people":true,"weapon":false,"violence":false,"notes":"what is visible"}'
)

_LABELS = {
    "people": "El fondo muestra una persona.",
    "weapon": "El fondo muestra un arma.",
    "violence": "El fondo muestra sangre o violencia.",
}


def clear_memory_cache() -> None:
    _MEMORY.clear()


def background_mode() -> str:
    """``off`` | ``shadow`` | ``enforce``. The kill switch forces shadow.

    Unknown values stay shadow so a typo cannot start blocking.
    """
    killed = os.getenv(KILL_ENV, "").strip().lower() in {
        "1", "true", "yes", "on", "kill",
    }
    if killed:
        return "shadow"
    raw = os.getenv(MODE_ENV, "shadow").strip().lower()
    if raw in {"0", "off", "false", "no", "disabled"}:
        return "off"
    if raw in {"enforce", "block", "blocking"}:
        return "enforce"
    return "shadow"


def call_cost_usd() -> float:
    try:
        value = float(os.getenv(COST_ENV, str(DEFAULT_USD_PER_CALL)))
    except (TypeError, ValueError):
        value = DEFAULT_USD_PER_CALL
    return round(min(0.05, max(0.0, value)), 6)


def background_key(job: Any) -> str:
    key = str(getattr(job, "bg_r2_key_cached", None) or "").strip()
    if key:
        return key
    params = getattr(job, "render_params", None)
    if isinstance(params, dict):
        return str(params.get("bg_r2_key") or params.get("background_key") or "").strip()
    return ""


def evaluate_image(image_bytes: bytes, *, vision: Callable[..., Any] | None = None,
                   mime_type: str = "image/jpeg") -> dict:
    """Classify one image. ``vision`` receives the bytes and returns text or a dict.

    Never returns PASS when the call or the parse fails.
    """
    payload = bytes(image_bytes or b"")
    if not payload:
        return _bundle("NOT_EVALUATED", "background_bytes_missing", cost=0.0, cached=False)
    if len(payload) > _MAX_BYTES:
        return _bundle("NOT_EVALUATED", "background_asset_too_large", cost=0.0, cached=False)
    digest = hashlib.sha256(payload).hexdigest()
    asset_hash = f"sha256:{digest}"
    cached = _memory_get(digest)
    if cached is not None:
        return _as_cache_hit(cached, asset_hash)
    caller = vision or default_vision
    try:
        raw = caller(payload, mime_type=mime_type)
        parsed = _parse(raw)
    except Exception as exc:
        logger.warning(
            "[QUALITY-GATE] background vision failed error_type=%s",
            type(exc).__name__,
        )
        bundle = _bundle(
            "ERROR", "background_vision_failed", cost=0.0, cached=False,
            asset_hash=asset_hash, detail=type(exc).__name__,
        )
        _memory_put(digest, bundle, ttl=_FAIL_TTL_S)
        return bundle
    bundle = _from_flags(parsed, asset_hash=asset_hash, cost=call_cost_usd())
    _memory_put(digest, bundle, ttl=None if bundle["state"] in {"PASS", "REVIEW"} else _FAIL_TTL_S)
    return bundle


def preview_job(job: Any) -> dict:
    """Cache-only view. Does not download and does not call the model."""
    mode = background_mode()
    if mode == "off":
        return _off()
    cached = _job_cache_get(job)
    if cached is None:
        if not background_key(job):
            return _absent(mode)
        return _bundle(
            "NOT_EVALUATED", "background_not_scanned", cost=0.0, cached=False,
            mode=mode,
            detail="El fondo elegido todavía no se revisó.",
        )
    return _retarget(cached, mode)


def scan_job(job: Any, *, vision: Callable[..., Any] | None = None,
             loader: Callable[[Any], tuple[bytes, str] | None] | None = None) -> dict:
    """Scan the chosen background once per asset hash and remember the result."""
    mode = background_mode()
    if mode == "off":
        return _off()
    cached = _job_cache_get(job)
    if cached is not None and cached.get("state") in {"PASS", "REVIEW"}:
        # A repeat publish of the same asset does not pay the vision call again.
        return _as_cache_hit(cached, str(cached.get("asset_hash") or ""))
    read = loader or default_loader
    try:
        loaded = read(job)
    except Exception as exc:
        logger.warning(
            "[QUALITY-GATE] background load failed error_type=%s",
            type(exc).__name__,
        )
        loaded = None
    if not loaded:
        if not background_key(job):
            return _absent(mode)
        bundle = _bundle(
            "NOT_EVALUATED", "background_asset_unavailable", cost=0.0,
            cached=False, mode=mode,
        )
        return bundle
    payload, mime = loaded
    bundle = evaluate_image(payload, vision=vision, mime_type=mime or "image/jpeg")
    bundle = _retarget(bundle, mode)
    # Failures stay in the short memory cache only, so the next publish retries.
    if bundle.get("asset_hash") and bundle.get("state") in {"PASS", "REVIEW"}:
        _job_cache_put(job, bundle)
    return bundle


def default_vision(image_bytes: bytes, *, mime_type: str = "image/jpeg") -> str:
    """One Gemini Flash call. Imported lazily so tests never load the pipeline."""
    from google import genai
    from pipeline import _call_with_timeout, _get_genai_client

    client = _get_genai_client()
    response = _call_with_timeout(
        lambda: client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                genai.types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                PROMPT,
            ],
            config=genai.types.GenerateContentConfig(
                temperature=0.0,
                max_output_tokens=200,
                thinking_config=genai.types.ThinkingConfig(thinking_budget=0),
            ),
        ),
        timeout_s=20.0,
        label="QUALITY_GATE_BACKGROUND",
    )
    return response.text or ""


def default_loader(job: Any) -> tuple[bytes, str] | None:
    key = background_key(job)
    if not key:
        return None
    import storage

    suffix = os.path.splitext(key)[1].lower() or ".bin"
    fd, path = tempfile.mkstemp(prefix="qg-bg-", suffix=suffix)
    os.close(fd)
    frame = None
    try:
        if not storage.download_object(key, path):
            return None
        return _bytes_for_model(path)
    finally:
        for candidate in (path, frame):
            if candidate:
                try:
                    os.remove(candidate)
                except OSError:
                    pass


def _bytes_for_model(path: str) -> tuple[bytes, str] | None:
    ext = os.path.splitext(path)[1].lower()
    if ext in {".jpg", ".jpeg", ".png", ".webp"}:
        with open(path, "rb") as handle:
            payload = handle.read(_MAX_BYTES + 1)
        mime = "image/png" if ext == ".png" else "image/webp" if ext == ".webp" else "image/jpeg"
        return payload, mime
    frame = f"{path}.jpg"
    import subprocess
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-ss", "1", "-i", path, "-frames:v", "1", "-q:v", "5", frame],
            check=True, capture_output=True, timeout=20,
        )
    except Exception:
        return None
    try:
        with open(frame, "rb") as handle:
            payload = handle.read(_MAX_BYTES + 1)
    finally:
        try:
            os.remove(frame)
        except OSError:
            pass
    if not payload:
        return None
    return payload, "image/jpeg"


def _parse(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        data = raw
    else:
        match = re.search(r"\{.*\}", str(raw or ""), re.DOTALL)
        if not match:
            raise ValueError("vision_unparsed")
        data = json.loads(match.group())
    if not isinstance(data, dict):
        raise ValueError("vision_not_object")
    flags = {}
    for name in ("people", "weapon", "violence"):
        value = data.get(name)
        flags[name] = value if isinstance(value, bool) else None
    notes = str(data.get("notes") or "").strip()[:240]
    return {"flags": flags, "notes": notes}


def _from_flags(parsed: dict, *, asset_hash: str, cost: float) -> dict:
    flags = parsed["flags"]
    notes = parsed.get("notes") or ""
    hits = [name for name, value in flags.items() if value is True]
    unknown = [name for name, value in flags.items() if value is None]
    items = []
    for name in hits:
        items.append(_item(
            "REVIEW", f"sensitive_background_{name}",
            message=_LABELS[name], notes=notes, asset_hash=asset_hash,
        ))
    if unknown and not hits:
        items.append(_item(
            "NOT_EVALUATED", "background_categories_missing",
            message="El control del fondo no contestó todas las categorías.",
            notes=",".join(unknown), asset_hash=asset_hash,
        ))
    elif unknown:
        items.append(_item(
            "NOT_EVALUATED", "background_categories_missing",
            message="Parte del control del fondo no contestó.",
            notes=",".join(unknown), asset_hash=asset_hash,
        ))
    if not items:
        items.append(_item(
            "PASS", "background_sensitivity_clear",
            message="El fondo no muestra personas, armas ni sangre.",
            notes=notes, asset_hash=asset_hash,
        ))
    state = _worst(item["state"] for item in items)
    if hits:
        state = "REVIEW"
    bundle = {
        "schema": SCHEMA,
        "gate": "B",
        "detector_version": DETECTOR_VERSION,
        "mode": background_mode(),
        "state": state,
        "blocked": False,
        "asset_hash": asset_hash,
        "cached": False,
        "incremental_cost_usd": cost,
        "items": items,
        "alerts": [item for item in items if item["state"] == "REVIEW"],
        "warnings": [item for item in items if item["state"] in {"NOT_EVALUATED", "ERROR"}],
    }
    if bundle["items"]:
        bundle["items"][0]["incremental_cost_usd"] = bundle["incremental_cost_usd"]
    return _retarget(bundle, bundle["mode"])


def _retarget(bundle: dict, mode: str) -> dict:
    """Apply the current mode. A cached PASS is still PASS; a hit blocks only in enforce."""
    view = dict(bundle)
    view["mode"] = mode
    alerts = [dict(item) for item in (bundle.get("alerts") or []) if item.get("state") == "REVIEW"]
    if not alerts:
        alerts = [dict(item) for item in (bundle.get("items") or []) if item.get("state") == "REVIEW"]
    warnings = [dict(item) for item in (bundle.get("warnings") or [])]
    if not warnings:
        warnings = [
            dict(item) for item in (bundle.get("items") or [])
            if item.get("state") in {"NOT_EVALUATED", "ERROR"}
        ]
    view["alerts"] = alerts
    view["warnings"] = warnings
    view["blocked"] = mode == "enforce" and bool(alerts)
    view["state"] = bundle.get("state") or "NOT_EVALUATED"
    if view["state"] == "PASS" and (alerts or warnings):
        view["state"] = "REVIEW" if alerts else warnings[0]["state"]
    return view


def _bundle(state: str, reason: str, *, cost: float, cached: bool,
            mode: str | None = None, asset_hash: str | None = None,
            detail: str = "") -> dict:
    message = detail or {
        "background_bytes_missing": "No llegaron bytes del fondo para revisar.",
        "background_asset_too_large": "El fondo pesa demasiado para revisarlo en este control.",
        "background_not_scanned": "El fondo elegido todavía no se revisó.",
        "background_asset_unavailable": "No se pudo leer el fondo elegido.",
        "background_vision_failed": "El control del fondo falló y no se toma como aprobado.",
    }.get(reason, "El fondo no se pudo evaluar.")
    item = _item(state, reason, message=message, notes=detail, asset_hash=asset_hash)
    alerts = [item] if state == "REVIEW" else []
    warnings = [item] if state in {"NOT_EVALUATED", "ERROR"} else []
    current = mode or background_mode()
    return {
        "schema": SCHEMA,
        "gate": "B",
        "detector_version": DETECTOR_VERSION,
        "mode": current,
        "state": state,
        "blocked": current == "enforce" and state == "REVIEW",
        "asset_hash": asset_hash,
        "cached": cached,
        "incremental_cost_usd": cost,
        "items": [item],
        "alerts": alerts,
        "warnings": warnings,
    }


def _item(state: str, reason: str, *, message: str, notes: str,
          asset_hash: str | None) -> dict:
    if state not in {"PASS", "WARN", "REVIEW", "NOT_EVALUATED", "ERROR"}:
        state = "ERROR"
    return {
        "schema": SCHEMA,
        "gate": "B",
        "detector_version": DETECTOR_VERSION,
        "category": "background_sensitivity",
        "reason_code": reason,
        "state": state,
        "severity": "review" if state == "REVIEW" else "critical" if state == "ERROR" else "info",
        "message": message,
        "notes": notes or None,
        "asset_hash": asset_hash,
        "incremental_cost_usd": 0.0,
        "recommended_action": "review the chosen background" if state == "REVIEW" else "none",
    }


def _absent(mode: str) -> dict:
    """No chosen background. That is not a pass and not an alert."""
    return {
        "schema": SCHEMA,
        "gate": "B",
        "detector_version": DETECTOR_VERSION,
        "mode": mode,
        "state": "ABSENT",
        "blocked": False,
        "asset_hash": None,
        "cached": False,
        "incremental_cost_usd": 0.0,
        "items": [],
        "alerts": [],
        "warnings": [],
    }


def _off() -> dict:
    return _absent("off") | {"state": "OFF"}


def _worst(states) -> str:
    rank = {"ERROR": 0, "REVIEW": 1, "NOT_EVALUATED": 2, "WARN": 3, "PASS": 4}
    best = 4
    seen = False
    for state in states:
        seen = True
        best = min(best, rank.get(str(state), 0))
    if not seen:
        return "NOT_EVALUATED"
    for name, value in rank.items():
        if value == best:
            return name
    return "ERROR"


def _as_cache_hit(bundle: dict, asset_hash: str) -> dict:
    view = dict(bundle)
    view["cached"] = True
    view["asset_hash"] = asset_hash
    view["incremental_cost_usd"] = 0.0
    view["paid_on_first_call_usd"] = bundle.get("incremental_cost_usd") or 0.0
    return _retarget(view, background_mode())


def _memory_get(digest: str) -> dict | None:
    row = _MEMORY.get(digest)
    if not row:
        return None
    expires, bundle = row
    if expires is not None and expires < time.time():
        _MEMORY.pop(digest, None)
        return None
    return bundle


def _memory_put(digest: str, bundle: dict, *, ttl: float | None) -> None:
    expires = None if ttl is None else time.time() + ttl
    _MEMORY[digest] = (expires, bundle)


def _quality(job: Any) -> dict:
    raw = getattr(job, "transcription_quality", None)
    return dict(raw) if isinstance(raw, dict) else {}


def _job_cache_get(job: Any) -> dict | None:
    quality = _quality(job)
    cache = quality.get("background_sensitivity_cache")
    if not isinstance(cache, dict):
        return None
    key = background_key(job)
    digest = cache.get(f"key:{key}") if key else None
    if not digest:
        return None
    found = cache.get(digest)
    return dict(found) if isinstance(found, dict) else None


def _job_cache_put(job: Any, bundle: dict) -> None:
    asset = str(bundle.get("asset_hash") or "")
    digest = asset.split(":", 1)[-1]
    if len(digest) != 64:
        return
    if bundle.get("state") not in {"PASS", "REVIEW"}:
        return
    quality = _quality(job)
    cache = dict(quality.get("background_sensitivity_cache") or {})
    stored = dict(bundle)
    stored["cached"] = True
    cache[digest] = stored
    key = background_key(job)
    if key:
        cache[f"key:{key}"] = digest
    quality["background_sensitivity_cache"] = cache
    quality["quality_gate_background"] = stored
    job.transcription_quality = quality
