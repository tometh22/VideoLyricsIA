"""Gate C — deterministic post-render QA in shadow mode.

Reads an already-rendered MP4 (or frames already extracted from one) and
records ``genly.quality_gate.v1`` findings. It never starts a render, never
mutates lyrics or delivery state, and never calls a paid model.

The delivery runtime turns the gate on with ``QUALITY_GATE_C_ENABLED`` and
stops it with ``QUALITY_GATE_C_KILL``. Multimodal OCR is a fallback only:
``QUALITY_GATE_C_OCR_FALLBACK`` may invoke an injected callback, and this
module does not import or call Gemini.
"""
from __future__ import annotations

import math
import os
import tempfile
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

SCHEMA = "genly.quality_gate.v1"
DETECTOR_VIS = "C-VIS@1"
DETECTOR_TIME = "C-TIME@1"
STATES = ("PASS", "WARN", "REVIEW", "NOT_EVALUATED", "ERROR")

# Infrastructure failures outrank an incomplete check, which outranks a
# human-review defect. A defect still wins over "we did not look", so a
# clipped line is not hidden behind a sample the cap dropped. PASS is only
# the aggregate when every contributing state is PASS.
_STATE_RANK = {
    "PASS": 0,
    "WARN": 1,
    "NOT_EVALUATED": 2,
    "REVIEW": 3,
    "ERROR": 4,
}
_NON_PASS_ERROR = frozenset({
    "frame_extract_failed", "infrastructure_error", "invalid_state",
})
_TRUTHY = {"1", "true", "yes", "on", "shadow"}

# Probes sit on the 150 ms bound used for appearance vs the approved line.
LEAD_S = 0.15
LATE_S = 0.15
INK_DELTA = 18.0
MIN_COMPONENT_AREA = 12
MAX_TEXT_COVERAGE = 0.45
MIN_HEIGHT_RATIO = 0.028
CONTRAST_REVIEW = 3.0
CONTRAST_WARN = 4.5
NOT_VISIBLE_COVERAGE = 0.0008
INCONCLUSIVE_COVERAGE = 0.002
REFLOW_SHIFT_RATIO = 0.08
REFLOW_HEIGHT_RATIO = 0.35
MAX_ANALYZE_WIDTH = 960
DEFAULT_MAX_FRAMES = 48
_MAX_T = 6 * 3600


@dataclass(frozen=True)
class GateThresholds:
    lead_s: float = LEAD_S
    late_s: float = LATE_S
    min_height_ratio: float = MIN_HEIGHT_RATIO
    contrast_review: float = CONTRAST_REVIEW
    contrast_warn: float = CONTRAST_WARN
    not_visible_coverage: float = NOT_VISIBLE_COVERAGE
    inconclusive_coverage: float = INCONCLUSIVE_COVERAGE
    reflow_shift_ratio: float = REFLOW_SHIFT_RATIO
    reflow_height_ratio: float = REFLOW_HEIGHT_RATIO
    max_frames: int = DEFAULT_MAX_FRAMES


def _truthy(name: str, environ: Mapping[str, str] | None = None) -> bool:
    source = os.environ if environ is None else environ
    return str(source.get(name, "")).strip().lower() in _TRUTHY


def shadow_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Kill switch. Off unless explicitly enabled, and a kill flag always wins."""
    if _truthy("QUALITY_GATE_C_KILL", environ):
        return False
    return _truthy("QUALITY_GATE_C_ENABLED", environ)


def ocr_fallback_enabled(environ: Mapping[str, str] | None = None) -> bool:
    return _truthy("QUALITY_GATE_C_OCR_FALLBACK", environ)


def aggregate_state(states: Sequence[str]) -> str:
    """Worst state. Empty input is NOT_EVALUATED, never PASS."""
    ranked = [item for item in states if item in _STATE_RANK]
    if not ranked:
        return "NOT_EVALUATED"
    return max(ranked, key=lambda item: _STATE_RANK[item])


def _clock(ms: int | None) -> str | None:
    if ms is None:
        return None
    total = max(0, int(ms) // 1000)
    return f"{total // 60}:{total % 60:02d}"


def _seconds(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _asset_hash(value: str | None) -> str | None:
    if not value:
        return None
    text = str(value)
    return text if text.startswith("sha256:") else f"sha256:{text}"


def _context(
    *,
    job_id: str,
    delivery_id: Any,
    asset_hash: str | None,
    pipeline_version: str | None,
    renderer_version: str | None,
) -> dict[str, Any]:
    return {
        "job_id": str(job_id or ""),
        "delivery_id": delivery_id,
        "asset_hash": _asset_hash(asset_hash),
        "pipeline_version": str(pipeline_version or "unknown"),
        "renderer_version": str(renderer_version or "unknown"),
    }


def make_finding(
    *,
    state: str,
    reason_code: str,
    category: str,
    detector_version: str,
    start_ms: int | None,
    end_ms: int | None,
    evidence: Mapping[str, Any] | None,
    ctx: Mapping[str, Any],
    recommended_action: str | None = None,
    processing_time_ms: int = 0,
) -> dict[str, Any]:
    """Build one v1 finding. ERROR and NOT_EVALUATED cannot be stored as PASS."""
    if state not in STATES:
        state = "ERROR"
        reason_code = "invalid_state"
    if state == "PASS" and reason_code in _NON_PASS_ERROR:
        state = "ERROR"
    elif state == "PASS" and reason_code not in {"visual_pass", "timing_pass"}:
        state = "NOT_EVALUATED"
    severity = {
        "PASS": "info",
        "WARN": "warn",
        "REVIEW": "review",
        "NOT_EVALUATED": "info",
        "ERROR": "critical",
    }[state]
    if recommended_action is None:
        if state == "PASS":
            recommended_action = "none"
        elif category == "timing" and start_ms is not None and end_ms is not None:
            recommended_action = f"listen {_clock(start_ms)}–{_clock(end_ms)}"
        elif start_ms is not None:
            recommended_action = f"review frame {_clock(start_ms)}"
        else:
            recommended_action = "none"
    return {
        "schema": SCHEMA,
        "job_id": ctx.get("job_id") or "",
        "delivery_id": ctx.get("delivery_id"),
        "asset_hash": ctx.get("asset_hash"),
        "pipeline_version": ctx.get("pipeline_version") or "unknown",
        "renderer_version": ctx.get("renderer_version") or "unknown",
        "detector_version": detector_version,
        "gate": "C",
        "category": category,
        "reason_code": reason_code,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "severity": severity,
        "state": state,
        "evidence": dict(evidence or {}),
        "confidence_calibration_status": "uncalibrated",
        "recommended_action": recommended_action,
        "incremental_cost_usd": 0.0,
        "processing_time_ms": max(0, int(processing_time_ms)),
        "shadow": True,
        "blocking": False,
    }


def infrastructure_error_bundle(exc: BaseException, **ctx_kwargs: Any) -> dict[str, Any]:
    ctx = _context(
        job_id=str(ctx_kwargs.get("job_id") or ""),
        delivery_id=ctx_kwargs.get("delivery_id"),
        asset_hash=ctx_kwargs.get("asset_hash"),
        pipeline_version=ctx_kwargs.get("pipeline_version"),
        renderer_version=ctx_kwargs.get("renderer_version"),
    )
    item = make_finding(
        state="ERROR",
        reason_code="infrastructure_error",
        category="visual",
        detector_version=DETECTOR_VIS,
        start_ms=None,
        end_ms=None,
        evidence={"exception_type": type(exc).__name__},
        ctx=ctx,
        recommended_action="none",
    )
    return _bundle([item], ctx, processing_time_ms=0, sample_count=0, line_count=0)


def _bundle(
    items: Sequence[Mapping[str, Any]],
    ctx: Mapping[str, Any],
    *,
    processing_time_ms: int,
    sample_count: int,
    line_count: int,
) -> dict[str, Any]:
    states = [str(item.get("state")) for item in items]
    state = aggregate_state(states)
    counts = {name: sum(item == name for item in states) for name in STATES}
    cost = 0.0
    for item in items:
        try:
            cost += float(item.get("incremental_cost_usd") or 0.0)
        except (TypeError, ValueError):
            cost += 0.0
    # Items already carry 0 for the deterministic path. Summing them stays 0
    # unless an explicit OCR fallback callback reported its own cost.
    return {
        "schema": SCHEMA,
        "gate": "C",
        "mode": "shadow",
        "blocking": False,
        "mutates_delivery": False,
        "rerender": False,
        "state": state,
        "job_id": ctx.get("job_id") or "",
        "delivery_id": ctx.get("delivery_id"),
        "asset_hash": ctx.get("asset_hash"),
        "pipeline_version": ctx.get("pipeline_version") or "unknown",
        "renderer_version": ctx.get("renderer_version") or "unknown",
        "detector_version": f"{DETECTOR_VIS}+{DETECTOR_TIME}",
        "confidence_calibration_status": "uncalibrated",
        "incremental_cost_usd": round(cost, 6),
        "processing_time_ms": max(0, int(processing_time_ms)),
        "summary": {
            "counts": counts,
            "sample_count": sample_count,
            "line_count": line_count,
        },
        "items": [dict(item) for item in items],
    }


def _rel_luminance(value: float) -> float:
    channel = min(1.0, max(0.0, float(value) / 255.0))
    if channel <= 0.04045:
        return channel / 12.92
    return ((channel + 0.055) / 1.055) ** 2.4


def contrast_ratio(ink: float, surround: float) -> float:
    lighter = max(_rel_luminance(ink), _rel_luminance(surround))
    darker = min(_rel_luminance(ink), _rel_luminance(surround))
    return (lighter + 0.05) / (darker + 0.05)


def analyze_frame(image: Any) -> dict[str, Any]:
    """Deterministic ink geometry for one RGB frame. No model, no OCR."""
    import numpy as np
    from PIL import Image

    rgb_image = image.convert("RGB")
    if rgb_image.width > MAX_ANALYZE_WIDTH:
        height = max(1, int(round(rgb_image.height * (MAX_ANALYZE_WIDTH / rgb_image.width))))
        rgb_image = rgb_image.resize((MAX_ANALYZE_WIDTH, height), Image.Resampling.BILINEAR)
    rgb = np.asarray(rgb_image, dtype=np.float32)
    height, width = rgb.shape[:2]
    luma = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
    background = float(np.median(luma))
    ink = np.abs(luma - background) >= INK_DELTA
    components = _components(ink)
    min_word_width = max(8, int(0.025 * width))
    scene_edge_h = max(2, int(round(0.004 * height)))
    kept = []
    for item in components:
        if item["area"] < MIN_COMPONENT_AREA:
            continue
        box_h = item["y1"] - item["y0"]
        box_w = item["x1"] - item["x0"]
        if box_h <= scene_edge_h and box_w >= int(0.92 * width):
            continue
        kept.append(item)
    coverage = float(sum(item["area"] for item in kept) / max(1, width * height))
    unreliable = coverage > MAX_TEXT_COVERAGE or any(
        item["area"] / max(1, width * height) > 0.40 for item in kept
    )
    for item in kept:
        item["height_ratio"] = (item["y1"] - item["y0"]) / float(height)
        item["width_ratio"] = (item["x1"] - item["x0"]) / float(width)
        item["counts_for_height"] = (item["x1"] - item["x0"]) >= min_word_width
        item["clipped"] = (
            item["x0"] <= 0 or item["y0"] <= 0
            or item["x1"] >= width or item["y1"] >= height
        )
        item["contrast"] = _ring_contrast(luma, ink, item)
        item["cx"] = ((item["x0"] + item["x1"]) / 2.0) / float(width)
        item["cy"] = ((item["y0"] + item["y1"]) / 2.0) / float(height)
    primary = max(kept, key=lambda item: item["area"]) if kept else None
    return {
        "width": width,
        "height": height,
        "coverage": 0.0 if unreliable else coverage,
        "unreliable": unreliable,
        "clipped": any(item["clipped"] for item in kept) and not unreliable,
        "components": [] if unreliable else kept,
        "primary": None if unreliable else primary,
        "background": background,
    }


def _components(ink: Any) -> list[dict[str, Any]]:
    import numpy as np

    height, width = ink.shape
    rows = ink.any(axis=1)
    found: list[dict[str, Any]] = []
    y = 0
    while y < height:
        if not rows[y]:
            y += 1
            continue
        y0 = y
        while y < height and rows[y]:
            y += 1
        y1 = y
        band = ink[y0:y1]
        cols = band.any(axis=0)
        gap = max(3, int(0.015 * width))
        run_start = None
        runs: list[tuple[int, int]] = []
        for x, on in enumerate(cols.tolist()):
            if on and run_start is None:
                run_start = x
            if not on and run_start is not None:
                runs.append((run_start, x))
                run_start = None
        if run_start is not None:
            runs.append((run_start, width))
        merged: list[list[int]] = []
        for x0, x1 in runs:
            if merged and x0 - merged[-1][1] < gap:
                merged[-1][1] = x1
            else:
                merged.append([x0, x1])
        for x0, x1 in merged:
            sub = band[:, x0:x1]
            if not sub.any():
                continue
            local_rows = sub.any(axis=1)
            ys = np.flatnonzero(local_rows)
            local_cols = sub.any(axis=0)
            xs = np.flatnonzero(local_cols)
            if ys.size == 0 or xs.size == 0:
                continue
            found.append({
                "x0": int(x0 + xs[0]),
                "y0": int(y0 + ys[0]),
                "x1": int(x0 + xs[-1] + 1),
                "y1": int(y0 + ys[-1] + 1),
                "area": int(sub.sum()),
            })
    return found


def _ring_contrast(luma: Any, ink: Any, box: Mapping[str, int]) -> float | None:
    import numpy as np

    height, width = luma.shape
    pad = max(2, int(round(0.01 * min(width, height))))
    x0 = max(0, int(box["x0"]) - pad)
    y0 = max(0, int(box["y0"]) - pad)
    x1 = min(width, int(box["x1"]) + pad)
    y1 = min(height, int(box["y1"]) + pad)
    region_ink = ink[y0:y1, x0:x1]
    region = luma[y0:y1, x0:x1]
    if region_ink.any():
        ink_values = region[region_ink]
    else:
        ink_values = luma[int(box["y0"]):int(box["y1"]), int(box["x0"]):int(box["x1"])].reshape(-1)
    surround = region[~region_ink]
    if surround.size < 5:
        corners = np.concatenate([
            luma[0, :], luma[-1, :], luma[:, 0], luma[:, -1],
        ])
        edge_ink = np.concatenate([
            ink[0, :], ink[-1, :], ink[:, 0], ink[:, -1],
        ])
        surround = corners[~edge_ink]
    if ink_values.size < 5 or surround.size < 5:
        return None
    return float(contrast_ratio(float(np.median(ink_values)), float(np.median(surround))))


def _line_records(segments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    records = []
    for index, segment in enumerate(segments or []):
        if not isinstance(segment, Mapping):
            records.append({"index": index, "valid": False, "start": None, "end": None, "words": []})
            continue
        start = _seconds(segment.get("start"))
        end = _seconds(segment.get("end", segment.get("end_s")))
        words = []
        for word in segment.get("words") or []:
            if not isinstance(word, Mapping):
                continue
            onset = _seconds(word.get("start", word.get("start_s")))
            if onset is None:
                continue
            words.append({"start": onset, "text": str(word.get("word") or word.get("text") or "")})
        fade_in = _seconds(segment.get("fade_in"))
        if fade_in is None:
            fade_in = _seconds(segment.get("fade_in_s"))
        fade_out = _seconds(segment.get("fade_out"))
        if fade_out is None:
            fade_out = _seconds(segment.get("fade_out_s"))
        valid = start is not None and end is not None and end > start
        records.append({
            "index": index,
            "valid": valid,
            "start": start,
            "end": end,
            "words": words[:4],
            "fade_in": fade_in,
            "fade_out": fade_out,
        })
    return records


def _clamp_t(value: float) -> float:
    return min(_MAX_T, max(0.0, value))


def plan_timeline(
    segments: Sequence[Mapping[str, Any]] | None,
    flagged_windows: Sequence[Mapping[str, Any]] | None = None,
    *,
    thresholds: GateThresholds | None = None,
) -> dict[str, Any]:
    """Choose frame times on an existing render. Does not decode or render."""
    limits = thresholds or GateThresholds()
    lines = _line_records(list(segments or []))
    samples: list[dict[str, Any]] = []

    def add(t: float | None, role: str, line: Mapping[str, Any] | None, **extra: Any) -> None:
        if t is None:
            return
        samples.append({
            "t": round(_clamp_t(t), 3),
            "role": role,
            "line_index": None if line is None else line["index"],
            "segment_start": None if line is None else line.get("start"),
            "segment_end": None if line is None else line.get("end"),
            **extra,
        })

    for line in lines:
        if not line["valid"]:
            continue
        start = float(line["start"])
        end = float(line["end"])
        add(start - limits.lead_s, "pre_onset", line)
        add(start, "onset", line)
        add(start + limits.late_s, "post_onset", line)
        add((start + end) / 2.0, "hold", line)
        add(max(start, end - 0.05), "pre_exit", line)
        if line.get("fade_in") and line["fade_in"] > 0:
            add(start + min(line["fade_in"], end - start) / 2.0, "fade_in", line)
        if line.get("fade_out") and line["fade_out"] > 0:
            add(end - min(line["fade_out"], end - start) / 2.0, "fade_out", line)
        for word in line["words"]:
            add(word["start"], "word_onset", line, word=word["text"])

    for window in flagged_windows or []:
        if not isinstance(window, Mapping):
            continue
        start = _seconds(window.get("start", window.get("start_s")))
        end = _seconds(window.get("end", window.get("end_s")))
        if start is None:
            continue
        when = start if end is None else (start + end) / 2.0
        line_index = window.get("segment_index", window.get("line_index"))
        line = next((item for item in lines if item["index"] == line_index), None)
        if line is None:
            line = next((item for item in lines if item["valid"] and item["start"] <= when <= item["end"]), None)
        add(when, "flagged", line if line and line["valid"] else None)

    tiers = (
        {"onset"},
        {"pre_onset", "post_onset"},
        {"hold", "pre_exit"},
        {"fade_in", "fade_out", "flagged"},
        {"word_onset"},
    )
    chosen: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for tier in tiers:
        tier_samples = [item for item in samples if item["role"] in tier]
        tier_samples.sort(key=lambda item: (item["line_index"] is None, item["line_index"] or 0, item["t"], item["role"]))
        for item in tier_samples:
            key = (item["line_index"], item["role"], item["t"], item.get("word"))
            if key in seen:
                continue
            if len(chosen) >= limits.max_frames:
                break
            seen.add(key)
            chosen.append(item)
        if len(chosen) >= limits.max_frames:
            break
    chosen.sort(key=lambda item: (item["t"], item["line_index"] is None, item["line_index"] or 0, item["role"]))
    return {
        "samples": chosen,
        "lines": lines,
        "dropped": max(0, len(samples) - len(chosen)),
    }


def _primary(analysis: Mapping[str, Any]) -> Mapping[str, Any] | None:
    primary = analysis.get("primary")
    return primary if isinstance(primary, Mapping) else None


def _visible(analysis: Mapping[str, Any], limits: GateThresholds) -> bool:
    if analysis.get("unreliable") or analysis.get("error"):
        return False
    return float(analysis.get("coverage") or 0) >= limits.inconclusive_coverage


def _line_span(line: Mapping[str, Any]) -> tuple[int | None, int | None]:
    start = line.get("start")
    end = line.get("end")
    if start is None or end is None:
        return None, None
    return int(round(float(start) * 1000)), int(round(float(end) * 1000))


def evaluate_observations(
    observations: Sequence[Mapping[str, Any]],
    lines: Sequence[Mapping[str, Any]],
    *,
    ctx: Mapping[str, Any],
    thresholds: GateThresholds | None = None,
) -> list[dict[str, Any]]:
    """Turn analyzed frames into C-VIS and C-TIME findings."""
    limits = thresholds or GateThresholds()
    findings: list[dict[str, Any]] = []
    by_line: dict[int, list[Mapping[str, Any]]] = {}
    loose: list[Mapping[str, Any]] = []
    for observation in observations:
        index = observation.get("line_index")
        if isinstance(index, int) and any(line["index"] == index for line in lines):
            by_line.setdefault(index, []).append(observation)
        else:
            loose.append(observation)

    for line in lines:
        if not line.get("valid"):
            start_ms, end_ms = _line_span(line)
            findings.append(make_finding(
                state="NOT_EVALUATED", reason_code="invalid_segment", category="visual",
                detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
                evidence={"line_index": line.get("index")}, ctx=ctx,
                recommended_action="none",
            ))
            continue
        observations_for_line = by_line.get(line["index"], [])
        visual, timing = _evaluate_line(
            line, observations_for_line, lines, ctx=ctx, thresholds=limits,
        )
        findings.extend(visual)
        findings.extend(timing)

    for observation in loose:
        findings.extend(_evaluate_loose(observation, ctx=ctx, thresholds=limits))

    if not lines and not observations:
        findings.append(make_finding(
            state="NOT_EVALUATED", reason_code="no_timeline", category="visual",
            detector_version=DETECTOR_VIS, start_ms=None, end_ms=None,
            evidence={}, ctx=ctx, recommended_action="none",
        ))
    return findings


def _sample_issue(analysis: Mapping[str, Any], limits: GateThresholds) -> tuple[str, str] | None:
    if analysis.get("error"):
        return "ERROR", "frame_extract_failed"
    if analysis.get("unreliable"):
        return "NOT_EVALUATED", "ink_mask_unreliable"
    coverage = float(analysis.get("coverage") or 0)
    if coverage < limits.not_visible_coverage:
        return "REVIEW", "text_not_visible"
    if coverage < limits.inconclusive_coverage:
        return "REVIEW", "deterministic_inconclusive"
    return None


def _geometry_findings(
    line: Mapping[str, Any],
    observations: Sequence[Mapping[str, Any]],
    *,
    ctx: Mapping[str, Any],
    thresholds: GateThresholds,
) -> list[dict[str, Any]]:
    start_ms, end_ms = _line_span(line)
    expected_roles = {"onset", "post_onset", "hold", "pre_exit", "word_onset"}
    relevant = [
        item for item in observations
        if item.get("role") in expected_roles or item.get("role") in {"fade_in", "fade_out", "flagged"}
    ]
    clipped_at: list[float] = []
    low_contrast: list[dict[str, Any]] = []
    warn_contrast: list[dict[str, Any]] = []
    short: list[dict[str, Any]] = []
    absent = 0
    inconclusive = 0
    visible = 0
    expected = 0
    errors = 0
    unreliable = 0
    for observation in relevant:
        analysis = observation.get("analysis") or {}
        role = observation.get("role")
        expects_text = role in expected_roles
        if expects_text:
            expected += 1
        if analysis.get("error"):
            errors += 1
            continue
        if analysis.get("unreliable"):
            unreliable += 1
            continue
        issue = _sample_issue(analysis, thresholds)
        if issue and issue[1] == "text_not_visible":
            if expects_text:
                absent += 1
            continue
        if issue and issue[1] == "deterministic_inconclusive":
            inconclusive += 1
            continue
        if _visible(analysis, thresholds):
            visible += 1
        if analysis.get("clipped"):
            clipped_at.append(float(observation.get("t") or 0))
        for component in analysis.get("components") or []:
            if not component.get("counts_for_height"):
                continue
            if float(component.get("height_ratio") or 0) < thresholds.min_height_ratio:
                short.append({
                    "t": observation.get("t"),
                    "height_ratio": round(float(component["height_ratio"]), 4),
                })
            ratio = component.get("contrast")
            if ratio is None:
                continue
            payload = {"t": observation.get("t"), "contrast": round(float(ratio), 3)}
            if float(ratio) < thresholds.contrast_review:
                low_contrast.append(payload)
            elif float(ratio) < thresholds.contrast_warn:
                warn_contrast.append(payload)

    findings: list[dict[str, Any]] = []
    if not relevant:
        # A line the frame cap never visited must not be certified as a pass.
        return [make_finding(
            state="NOT_EVALUATED", reason_code="visual_not_sampled", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"], "samples": 0}, ctx=ctx,
            recommended_action="none",
        )]
    if errors and visible == 0 and not clipped_at:
        findings.append(make_finding(
            state="ERROR", reason_code="frame_extract_failed", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"]}, ctx=ctx, recommended_action="none",
        ))
        return findings
    if unreliable and visible == 0 and not clipped_at and not short:
        findings.append(make_finding(
            state="NOT_EVALUATED", reason_code="ink_mask_unreliable", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"]}, ctx=ctx, recommended_action="none",
        ))
        return findings
    if clipped_at:
        findings.append(make_finding(
            state="REVIEW", reason_code="clipped_or_offscreen_text", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"], "seconds": clipped_at[:8]}, ctx=ctx,
        ))
    if short:
        findings.append(make_finding(
            state="REVIEW", reason_code="text_height_below_floor", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"], "samples": short[:8],
                      "floor_ratio": thresholds.min_height_ratio}, ctx=ctx,
        ))
    if low_contrast:
        findings.append(make_finding(
            state="REVIEW", reason_code="low_local_contrast", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"], "samples": low_contrast[:8]}, ctx=ctx,
        ))
    elif warn_contrast:
        findings.append(make_finding(
            state="WARN", reason_code="low_local_contrast", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"], "samples": warn_contrast[:8]}, ctx=ctx,
        ))
    if expected and absent == expected and visible == 0 and inconclusive == 0:
        findings.append(make_finding(
            state="REVIEW", reason_code="text_not_visible", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"], "samples": expected}, ctx=ctx,
        ))
    elif expected and visible == 0 and inconclusive:
        findings.append(make_finding(
            state="REVIEW", reason_code="deterministic_inconclusive", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"]}, ctx=ctx,
        ))
    stability = _stability_finding(line, observations, ctx=ctx, thresholds=thresholds)
    if stability is not None:
        findings.append(stability)
    if not findings:
        findings.append(make_finding(
            state="PASS", reason_code="visual_pass", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"], "samples": len(relevant)}, ctx=ctx,
        ))
    return findings


def _stability_finding(
    line: Mapping[str, Any],
    observations: Sequence[Mapping[str, Any]],
    *,
    ctx: Mapping[str, Any],
    thresholds: GateThresholds,
) -> dict[str, Any] | None:
    start_ms, end_ms = _line_span(line)
    wanted = ("onset", "hold", "pre_exit")
    boxes = []
    present = {item.get("role") for item in observations}
    sampled = [role for role in wanted if role in present]
    if len(sampled) < 2:
        if sampled:
            return make_finding(
                state="NOT_EVALUATED", reason_code="stability_not_sampled", category="visual",
                detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
                evidence={"line_index": line["index"], "roles": sampled}, ctx=ctx,
                recommended_action="none",
            )
        return None
    for role in sampled:
        observation = next(item for item in observations if item.get("role") == role)
        analysis = observation.get("analysis") or {}
        primary = _primary(analysis)
        if analysis.get("error"):
            return make_finding(
                state="ERROR", reason_code="frame_extract_failed", category="visual",
                detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
                evidence={"line_index": line["index"], "role": role}, ctx=ctx,
                recommended_action="none",
            )
        if not primary or not _visible(analysis, thresholds):
            return make_finding(
                state="NOT_EVALUATED", reason_code="stability_not_sampled", category="visual",
                detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
                evidence={"line_index": line["index"], "role": role}, ctx=ctx,
                recommended_action="none",
            )
        boxes.append(primary)
    shifts = []
    height_changes = []
    for earlier, later in zip(boxes, boxes[1:]):
        shifts.append(math.hypot(float(earlier["cx"]) - float(later["cx"]), float(earlier["cy"]) - float(later["cy"])))
        earlier_h = float(earlier.get("height_ratio") or 0)
        later_h = float(later.get("height_ratio") or 0)
        height_changes.append(abs(earlier_h - later_h) / max(earlier_h, later_h, 1e-6))
    evidence = {
        "line_index": line["index"],
        "shift": round(max(shifts), 4) if shifts else 0.0,
        "height_change": round(max(height_changes), 4) if height_changes else 0.0,
    }
    if evidence["shift"] > thresholds.reflow_shift_ratio or evidence["height_change"] > thresholds.reflow_height_ratio:
        return make_finding(
            state="REVIEW", reason_code="reflow_unstable", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=end_ms,
            evidence=evidence, ctx=ctx,
        )
    return None


def _other_line_covers(lines: Sequence[Mapping[str, Any]], line: Mapping[str, Any], moment: float) -> bool:
    """True when another approved line still owns this timestamp.

    A pre-onset probe 150 ms before the current line often lands inside the
    previous line. Ink there is that line, not an early entrance of this one.
    """
    for other in lines:
        if not other.get("valid") or other.get("index") == line.get("index"):
            continue
        start, end = other.get("start"), other.get("end")
        if start is None or end is None:
            continue
        if float(start) <= float(moment) < float(end):
            return True
    return False


def _timing_finding(
    line: Mapping[str, Any],
    observations: Sequence[Mapping[str, Any]],
    lines: Sequence[Mapping[str, Any]],
    *,
    ctx: Mapping[str, Any],
    thresholds: GateThresholds,
) -> dict[str, Any]:
    start_ms, end_ms = _line_span(line)
    by_role = {item.get("role"): item for item in observations}
    pre = by_role.get("pre_onset")
    onset = by_role.get("onset")
    post = by_role.get("post_onset")

    def failed(observation: Mapping[str, Any] | None) -> bool:
        return bool(observation and (observation.get("analysis") or {}).get("error"))

    if any(failed(item) for item in (pre, onset, post) if item is not None) and onset and failed(onset):
        return make_finding(
            state="ERROR", reason_code="frame_extract_failed", category="timing",
            detector_version=DETECTOR_TIME, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"]}, ctx=ctx, recommended_action="none",
        )
    if not onset or not pre or not post:
        return make_finding(
            state="NOT_EVALUATED", reason_code="timing_not_sampled", category="timing",
            detector_version=DETECTOR_TIME, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"]}, ctx=ctx, recommended_action="none",
        )

    def shows(observation: Mapping[str, Any] | None) -> bool:
        if observation is None:
            return False
        return _visible(observation.get("analysis") or {}, thresholds)

    start = float(line["start"])
    pre_t = float(pre.get("t") or (start - thresholds.lead_s))
    # The pre-onset frame of a back-to-back line still shows the previous line.
    # That ink is not a measurement of this line's entrance.
    pre_belongs_to_other = shows(pre) and _other_line_covers(lines, line, pre_t)
    ignored = {"pre_onset_ignored": "other_line_active"} if pre_belongs_to_other else {}

    def finish(finding: dict[str, Any]) -> dict[str, Any]:
        if ignored:
            finding["evidence"] = {**finding["evidence"], **ignored}
        return finding

    if shows(pre) and not pre_belongs_to_other:
        offset_ms = int(round((pre_t - start) * 1000))
        return make_finding(
            state="REVIEW", reason_code="appearance_early", category="timing",
            detector_version=DETECTOR_TIME, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"], "offset_ms": offset_ms, "offset_bound": "at_or_before"},
            ctx=ctx,
        )
    if shows(onset):
        return finish(make_finding(
            state="PASS", reason_code="timing_pass", category="timing",
            detector_version=DETECTOR_TIME, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"], "offset_ms": 0, "offset_bound": "by_onset"},
            ctx=ctx,
        ))
    if shows(post):
        offset_ms = int(round((float(post.get("t") or (start + thresholds.late_s)) - start) * 1000))
        return finish(make_finding(
            state="WARN", reason_code="appearance_late", category="timing",
            detector_version=DETECTOR_TIME, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"], "offset_ms": offset_ms, "offset_bound": "at_or_before"},
            ctx=ctx,
        ))
    later = [
        item for item in observations
        if item.get("role") in {"hold", "word_onset", "pre_exit"}
        and float(item.get("t") or 0) > start + thresholds.late_s
        and shows(item)
    ]
    if later:
        earliest = min(later, key=lambda item: float(item.get("t") or 0))
        offset_ms = int(round((float(earliest.get("t") or 0) - start) * 1000))
        return finish(make_finding(
            state="REVIEW", reason_code="appearance_late", category="timing",
            detector_version=DETECTOR_TIME, start_ms=start_ms, end_ms=end_ms,
            evidence={"line_index": line["index"], "offset_ms": offset_ms, "offset_bound": "at_or_before"},
            ctx=ctx,
        ))
    return finish(make_finding(
        state="NOT_EVALUATED", reason_code="text_not_confirmed", category="timing",
        detector_version=DETECTOR_TIME, start_ms=start_ms, end_ms=end_ms,
        evidence={"line_index": line["index"]}, ctx=ctx, recommended_action="none",
    ))


def _evaluate_line(
    line: Mapping[str, Any],
    observations: Sequence[Mapping[str, Any]],
    lines: Sequence[Mapping[str, Any]] = (),
    *,
    ctx: Mapping[str, Any],
    thresholds: GateThresholds,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    visual = _geometry_findings(line, observations, ctx=ctx, thresholds=thresholds)
    # Stability NOT_EVALUATED must not erase a real visual PASS/REVIEW pair:
    # it is already included. Timing is separate.
    timing = [_timing_finding(line, observations, lines, ctx=ctx, thresholds=thresholds)]
    # A visual PASS plus a stability NOT_EVALUATED should not claim the line
    # fully passed. Drop the synthetic PASS when another visual finding exists.
    if any(item["state"] != "PASS" for item in visual):
        visual = [item for item in visual if item["reason_code"] != "visual_pass"]
    return visual, timing


def _evaluate_loose(
    observation: Mapping[str, Any],
    *,
    ctx: Mapping[str, Any],
    thresholds: GateThresholds,
) -> list[dict[str, Any]]:
    analysis = observation.get("analysis") or {}
    start_ms = int(round(float(observation.get("t") or 0) * 1000))
    if analysis.get("error"):
        return [make_finding(
            state="ERROR", reason_code="frame_extract_failed", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=start_ms,
            evidence={"role": observation.get("role")}, ctx=ctx, recommended_action="none",
        )]
    if analysis.get("unreliable"):
        return [make_finding(
            state="NOT_EVALUATED", reason_code="ink_mask_unreliable", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=start_ms,
            evidence={"role": observation.get("role")}, ctx=ctx, recommended_action="none",
        )]
    if not _visible(analysis, thresholds):
        return [make_finding(
            state="NOT_EVALUATED", reason_code="flagged_window_without_line", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=start_ms,
            evidence={"role": observation.get("role")}, ctx=ctx, recommended_action="none",
        )]
    if analysis.get("clipped"):
        return [make_finding(
            state="REVIEW", reason_code="clipped_or_offscreen_text", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=start_ms,
            evidence={"role": "flagged"}, ctx=ctx,
        )]
    return [make_finding(
        state="PASS", reason_code="visual_pass", category="visual",
        detector_version=DETECTOR_VIS, start_ms=start_ms, end_ms=start_ms,
        evidence={"role": "flagged"}, ctx=ctx,
    )]


def load_extract_frame() -> Callable[..., None]:
    """Reuse the golden-render frame grabber. Import is local to avoid scripts on startup."""
    import sys
    from pathlib import Path

    scripts = Path(__file__).resolve().parent / "scripts"
    scripts_text = str(scripts)
    if scripts_text not in sys.path:
        sys.path.insert(0, scripts_text)
    from golden_render import extract_frame
    return extract_frame


def ffmpeg_frame_loader(video_path: str, second: float) -> Any:
    """Decode one frame from an existing file. Never re-encodes the asset."""
    from PIL import Image

    extract = load_extract_frame()
    handle, dest = tempfile.mkstemp(suffix=".png")
    os.close(handle)
    try:
        extract(video_path, second, dest)
        with Image.open(dest) as image:
            return image.convert("RGB")
    finally:
        try:
            os.remove(dest)
        except OSError:
            pass


def _analyze_observation(observation: Mapping[str, Any]) -> dict[str, Any]:
    row = dict(observation)
    if row.get("error"):
        row["analysis"] = {"error": row["error"], "coverage": 0.0, "unreliable": False, "components": []}
        return row
    image = row.get("image")
    if image is None:
        row["analysis"] = {"error": "empty_frame", "coverage": 0.0, "unreliable": False, "components": []}
        return row
    try:
        row["analysis"] = analyze_frame(image)
    except Exception as exc:
        row["analysis"] = {
            "error": type(exc).__name__, "coverage": 0.0, "unreliable": False, "components": [],
        }
    return row


def _apply_ocr_fallback(
    findings: list[dict[str, Any]],
    *,
    ctx: Mapping[str, Any],
    ocr_callback: Callable[..., Any] | None,
    environ: Mapping[str, str] | None,
) -> list[dict[str, Any]]:
    inconclusive = [item for item in findings if item.get("reason_code") == "deterministic_inconclusive"]
    if not inconclusive or not ocr_fallback_enabled(environ):
        return findings
    if ocr_callback is None:
        start = inconclusive[0].get("start_ms")
        end = inconclusive[0].get("end_ms")
        findings.append(make_finding(
            state="NOT_EVALUATED", reason_code="ocr_fallback_unconfigured", category="visual",
            detector_version=DETECTOR_VIS, start_ms=start, end_ms=end,
            evidence={"windows": len(inconclusive)}, ctx=ctx, recommended_action="none",
        ))
        return findings
    extra = ocr_callback(inconclusive) or []
    for item in extra:
        if isinstance(item, Mapping):
            findings.append(dict(item))
    return findings


def run_gate_c(
    *,
    video_path: str | None = None,
    segments: Sequence[Mapping[str, Any]] | None = None,
    job_id: str = "",
    delivery_id: Any = None,
    asset_hash: str | None = None,
    pipeline_version: str | None = None,
    renderer_version: str | None = None,
    flagged_windows: Sequence[Mapping[str, Any]] | None = None,
    prepared_frames: Sequence[Mapping[str, Any]] | None = None,
    frame_loader: Callable[[str, float], Any] | None = None,
    ocr_callback: Callable[..., Any] | None = None,
    thresholds: GateThresholds | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Run Gate C. ``prepared_frames`` skips ffmpeg; a path is only decoded, never rendered."""
    started = time.perf_counter()
    ctx = _context(
        job_id=job_id, delivery_id=delivery_id, asset_hash=asset_hash,
        pipeline_version=pipeline_version, renderer_version=renderer_version,
    )
    limits = thresholds or GateThresholds()
    if environ and environ.get("QUALITY_GATE_C_MAX_FRAMES"):
        try:
            limits = GateThresholds(max_frames=max(1, int(environ["QUALITY_GATE_C_MAX_FRAMES"])))
        except (TypeError, ValueError):
            limits = thresholds or GateThresholds()
    elif os.environ.get("QUALITY_GATE_C_MAX_FRAMES") and thresholds is None and environ is None:
        try:
            limits = GateThresholds(max_frames=max(1, int(os.environ["QUALITY_GATE_C_MAX_FRAMES"])))
        except (TypeError, ValueError):
            limits = GateThresholds()
    try:
        return _run_gate_c(
            video_path=video_path, segments=segments, ctx=ctx,
            flagged_windows=flagged_windows, prepared_frames=prepared_frames,
            frame_loader=frame_loader, ocr_callback=ocr_callback,
            thresholds=limits, environ=environ, started=started,
        )
    except Exception as exc:
        bundle = infrastructure_error_bundle(exc, **ctx)
        bundle["processing_time_ms"] = int((time.perf_counter() - started) * 1000)
        return bundle


def _run_gate_c(
    *,
    video_path: str | None,
    segments: Sequence[Mapping[str, Any]] | None,
    ctx: Mapping[str, Any],
    flagged_windows: Sequence[Mapping[str, Any]] | None,
    prepared_frames: Sequence[Mapping[str, Any]] | None,
    frame_loader: Callable[[str, float], Any] | None,
    ocr_callback: Callable[..., Any] | None,
    thresholds: GateThresholds,
    environ: Mapping[str, str] | None,
    started: float,
) -> dict[str, Any]:
    plan = plan_timeline(segments, flagged_windows, thresholds=thresholds)
    lines = plan["lines"]
    if prepared_frames is not None:
        observations = [_analyze_observation(item) for item in prepared_frames]
    else:
        if not lines and not plan["samples"]:
            item = make_finding(
                state="NOT_EVALUATED", reason_code="no_timeline", category="visual",
                detector_version=DETECTOR_VIS, start_ms=None, end_ms=None,
                evidence={}, ctx=ctx, recommended_action="none",
            )
            return _bundle([item], ctx, processing_time_ms=_elapsed(started), sample_count=0, line_count=0)
        if not video_path or not os.path.isfile(video_path):
            item = make_finding(
                state="NOT_EVALUATED", reason_code="asset_missing", category="visual",
                detector_version=DETECTOR_VIS, start_ms=None, end_ms=None,
                evidence={"video_present": bool(video_path and os.path.isfile(video_path or ""))},
                ctx=ctx, recommended_action="none",
            )
            return _bundle(
                [item], ctx, processing_time_ms=_elapsed(started),
                sample_count=0, line_count=len(lines),
            )
        loader = frame_loader or ffmpeg_frame_loader
        decoded: dict[float, Any] = {}
        observations = []
        for sample in plan["samples"]:
            moment = float(sample["t"])
            if moment not in decoded:
                try:
                    decoded[moment] = {"image": loader(video_path, moment)}
                except Exception as exc:
                    decoded[moment] = {"error": type(exc).__name__}
            observations.append(_analyze_observation({**sample, **decoded[moment]}))
    findings = evaluate_observations(observations, lines, ctx=ctx, thresholds=thresholds)
    findings = _apply_ocr_fallback(findings, ctx=ctx, ocr_callback=ocr_callback, environ=environ)
    if not findings:
        findings.append(make_finding(
            state="NOT_EVALUATED", reason_code="no_timeline", category="visual",
            detector_version=DETECTOR_VIS, start_ms=None, end_ms=None,
            evidence={}, ctx=ctx, recommended_action="none",
        ))
    return _bundle(
        findings, ctx, processing_time_ms=_elapsed(started),
        sample_count=len(observations), line_count=len(lines),
    )


def _elapsed(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def self_test() -> dict[str, Any]:
    """Synthetic frames only. CI can run this without a database or a master video."""
    from PIL import Image, ImageDraw

    def frame(paint) -> Image.Image:
        image = Image.new("RGB", (320, 180), (24, 24, 28))
        paint(ImageDraw.Draw(image))
        return image

    def obs(image, role, t, line_index=0):
        return {
            "image": image, "role": role, "t": t, "line_index": line_index,
            "segment_start": 1.0, "segment_end": 3.0,
        }

    text = frame(lambda draw: draw.rectangle((80, 76, 240, 112), fill=(245, 245, 245)))
    missing = frame(lambda draw: None)
    clipped = frame(lambda draw: draw.rectangle((40, 0, 280, 36), fill=(250, 250, 250)))
    tiny = frame(lambda draw: draw.rectangle((80, 88, 200, 90), fill=(250, 250, 250)))
    faint = frame(lambda draw: draw.rectangle((80, 76, 240, 112), fill=(214, 214, 214)))
    # Background for the faint case must sit close to the glyphs.
    faint = Image.new("RGB", (320, 180), (196, 196, 196))
    ImageDraw.Draw(faint).rectangle((80, 76, 240, 112), fill=(214, 214, 214))
    left = frame(lambda draw: draw.rectangle((16, 70, 120, 110), fill=(245, 245, 245)))
    right = frame(lambda draw: draw.rectangle((190, 70, 300, 110), fill=(245, 245, 245)))
    speck = frame(lambda draw: draw.rectangle((156, 86, 164, 94), fill=(255, 255, 255)))

    def run(frames):
        return run_gate_c(
            job_id="self-test",
            segments=[{"start": 1.0, "end": 3.0, "text": "hola"}],
            prepared_frames=frames,
            ocr_callback=None,
        )

    cases = {
        "visible_on_time": run([
            obs(missing, "pre_onset", 0.85),
            obs(text, "onset", 1.0),
            obs(text, "post_onset", 1.15),
            obs(text, "hold", 2.0),
            obs(text, "pre_exit", 2.95),
        ]),
        "clipped": run([
            obs(missing, "pre_onset", 0.85),
            obs(clipped, "onset", 1.0),
            obs(clipped, "post_onset", 1.15),
            obs(clipped, "hold", 2.0),
            obs(clipped, "pre_exit", 2.95),
        ]),
        "tiny": run([
            obs(missing, "pre_onset", 0.85),
            obs(tiny, "onset", 1.0),
            obs(tiny, "post_onset", 1.15),
            obs(tiny, "hold", 2.0),
            obs(tiny, "pre_exit", 2.95),
        ]),
        "faint": run([
            obs(missing, "pre_onset", 0.85),
            obs(faint, "onset", 1.0),
            obs(faint, "post_onset", 1.15),
            obs(faint, "hold", 2.0),
            obs(faint, "pre_exit", 2.95),
        ]),
        "reflow": run([
            obs(missing, "pre_onset", 0.85),
            obs(left, "onset", 1.0),
            obs(left, "post_onset", 1.15),
            obs(right, "hold", 2.0),
            obs(right, "pre_exit", 2.95),
        ]),
        "early": run([
            obs(text, "pre_onset", 0.85),
            obs(text, "onset", 1.0),
            obs(text, "post_onset", 1.15),
            obs(text, "hold", 2.0),
            obs(text, "pre_exit", 2.95),
        ]),
        "late": run([
            obs(missing, "pre_onset", 0.85),
            obs(missing, "onset", 1.0),
            obs(missing, "post_onset", 1.15),
            obs(text, "hold", 2.0),
            obs(text, "pre_exit", 2.95),
        ]),
        "speck": run([
            obs(missing, "pre_onset", 0.85),
            obs(speck, "onset", 1.0),
            obs(speck, "post_onset", 1.15),
            obs(speck, "hold", 2.0),
            obs(speck, "pre_exit", 2.95),
        ]),
    }
    expected = {
        "visible_on_time": "PASS",
        "clipped": "REVIEW",
        "tiny": "REVIEW",
        "faint": "REVIEW",
        "reflow": "REVIEW",
        "early": "REVIEW",
        "late": "REVIEW",
        "speck": "REVIEW",
    }
    reasons = {
        name: sorted({item["reason_code"] for item in bundle["items"]})
        for name, bundle in cases.items()
    }
    failures = []
    for name, state in expected.items():
        bundle = cases[name]
        if bundle["state"] != state:
            failures.append(f"{name}: state {bundle['state']} != {state} ({reasons[name]})")
        if bundle["incremental_cost_usd"] != 0.0:
            failures.append(f"{name}: cost {bundle['incremental_cost_usd']}")
        if bundle["blocking"] or bundle["rerender"]:
            failures.append(f"{name}: shadow contract broken")
        if any(item["state"] in {"ERROR", "NOT_EVALUATED"} and item["state"] == "PASS" for item in bundle["items"]):
            failures.append(f"{name}: promoted non-pass")
    if "clipped_or_offscreen_text" not in reasons["clipped"]:
        failures.append(f"clipped reasons {reasons['clipped']}")
    if "text_height_below_floor" not in reasons["tiny"]:
        failures.append(f"tiny reasons {reasons['tiny']}")
    if "low_local_contrast" not in reasons["faint"]:
        failures.append(f"faint reasons {reasons['faint']}")
    if "reflow_unstable" not in reasons["reflow"]:
        failures.append(f"reflow reasons {reasons['reflow']}")
    if "appearance_early" not in reasons["early"]:
        failures.append(f"early reasons {reasons['early']}")
    if "appearance_late" not in reasons["late"]:
        failures.append(f"late reasons {reasons['late']}")
    if "deterministic_inconclusive" not in reasons["speck"]:
        failures.append(f"speck reasons {reasons['speck']}")
    if cases["visible_on_time"]["state"] == "PASS" and any(
        item["state"] in {"ERROR", "NOT_EVALUATED"} for item in cases["visible_on_time"]["items"]
    ):
        failures.append("pass bundle contains a non-pass item")
    missing = run_gate_c(video_path="/tmp/genly-gate-c-missing.mp4", segments=[{"start": 1.0, "end": 2.0, "text": "a"}], job_id="missing")
    if missing["state"] != "NOT_EVALUATED" or missing["items"][0]["reason_code"] != "asset_missing":
        failures.append(f"missing asset {missing['state']}")
    if failures:
        raise AssertionError("; ".join(failures))
    return {
        "ok": True,
        "cases": {name: {"state": bundle["state"], "reasons": reasons[name]} for name, bundle in cases.items()},
        "incremental_cost_usd": 0.0,
    }
