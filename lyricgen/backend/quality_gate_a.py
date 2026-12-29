"""Gate A lyric QA in shadow mode.

Detectors record findings. They do not rewrite lyrics, timestamps, renders,
approvals, or delivery state, and they do not call a paid model.
"""
from __future__ import annotations

import math
import os
import time
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Iterable, Mapping

from quality_gate_schema import (
    build_record, cap_actionable, song_document, top_n_limit,
)

_VOCAL_TOKENS = {
    "na", "nah", "la", "oh", "uh", "ah", "eh", "wo", "hey", "yeah", "ooh",
    "uhoh", "wooh", "nana", "ohoh", "lala", "eheh", "ahah", "wow", "uhuh",
    "wooh", "ohoh",
}
_COMPOUND_VOCALS = {
    "uhoh", "wooh", "nana", "ohoh", "lala", "eheh", "ahah", "ohoh", "uhuh",
}
_SAVE_REASONS = {"migration", "restore", "autosave", "approve"}
# Hyphen-like separators. "jet-set" has to match "jet set"; deleting the
# hyphen used to glue the halves into one token that never matched.
_HYPHENS = set("-‐‑‒–—−")
# A reference phrase is present when some editor window of about the same
# length matches at least this ratio. 0.70 keeps the Fluye near-misses
# (0.73–0.94) and still flags "y que sigas siempre así" vs "el que sigue
# siempre así" (0.67).
_PHRASE_SIMILARITY = 0.70
# Distinctive function words. Shared ones (de, que, a, o, se) stay out: one
# of those must not decide the language. A line is "clearly" one language
# only with two or more markers and a strict majority.
_ES_MARKERS = {
    "el", "la", "los", "las", "del", "al", "en", "con", "lo", "como",
    "tu", "su", "pero", "hay", "tambien", "y",
}
_PT_MARKERS = {
    "nao", "voce", "voces", "ao", "aos", "na", "no", "nas", "do", "da",
    "dos", "das", "sao", "tem", "eu", "em", "assim", "pra", "pela",
    "pelo", "pelas", "pelos", "estou", "muito", "agora", "ja", "uma",
}
_EN_MARKERS = {
    "the", "and", "of", "to", "you", "we", "my", "your", "this", "but",
    "if", "with", "that", "for", "is", "it", "in", "i",
}
_LANGUAGE_MARKERS = {"es": _ES_MARKERS, "pt": _PT_MARKERS, "en": _EN_MARKERS}


def pipeline_release() -> str:
    return str(
        os.environ.get("RELEASE")
        or os.environ.get("RAILWAY_GIT_COMMIT_SHA")
        or "unknown"
    )[:64]


def asset_hash_of(value: str | None) -> str | None:
    raw = str(value or "").strip()
    if raw.startswith("sha256:"):
        return raw[:80]
    if len(raw) == 64 and all(ch in "0123456789abcdef" for ch in raw.lower()):
        return f"sha256:{raw.lower()}"
    return None


def calibration_status_of(quality: Mapping[str, Any] | None) -> str:
    calibration = (quality or {}).get("risk_calibration") if isinstance(quality, Mapping) else None
    calibration = calibration if isinstance(calibration, Mapping) else {}
    if calibration.get("calibrated") and calibration.get("calibration_id"):
        return f"calibrated@{calibration.get('calibration_id')}"[:80]
    return "uncalibrated"


def identity_for(job: Any = None, *, job_id: str = "", delivery_id: Any = None,
                 asset_hash: str | None = None,
                 calibration: str = "uncalibrated") -> dict[str, Any]:
    release = pipeline_release()
    resolved_job = job_id or str(getattr(job, "job_id", "") or "")
    resolved_delivery = delivery_id
    if resolved_delivery is None:
        resolved_delivery = getattr(job, "delivery_id", None)
    resolved_hash = asset_hash
    if resolved_hash is None and job is not None:
        resolved_hash = asset_hash_of(getattr(job, "input_audio_sha256", None))
    return {
        "job_id": resolved_job,
        "delivery_id": resolved_delivery,
        "asset_hash": resolved_hash,
        "pipeline_version": release,
        "renderer_version": release,
        "confidence_calibration_status": calibration or "uncalibrated",
    }


def build_gate_a(*, identity: Mapping[str, Any], segments=None,
                 previous_segments=None, reference_text: str = "",
                 asr_words=None, metrics: Mapping[str, Any] | None = None,
                 evidence_evaluation: Mapping[str, Any] | None = None,
                 retry_stats: Mapping[str, Any] | None = None,
                 save_reason: str | None = None,
                 detectors: Iterable[str] | None = None) -> dict[str, Any]:
    """Run the requested Gate A detectors and return a v1 song document."""
    from quality_rollout import detector_enabled

    selected = set(detectors) if detectors is not None else {
        "A-EVIDENCE", "A-WINDOWS", "A-REG", "A-WT", "A-VOC", "A-REP",
        "A-REF", "A-ALERTS",
    }
    items: list[dict] = []
    runners = (
        ("A-EVIDENCE", lambda: _evidence_items(
            identity, metrics or {}, evidence_evaluation or {},
        )),
        ("A-WINDOWS", lambda: _window_items(identity, retry_stats or {})),
        ("A-REG", lambda: _regression_items(
            identity, previous_segments, segments, reference_text,
            asr_words, save_reason,
        )),
        ("A-WT", lambda: _word_timing_items(identity, segments)),
        ("A-VOC", lambda: _vocalization_items(
            identity, segments, reference_text, metrics or {},
            evidence_evaluation or {},
        )),
        ("A-REP", lambda: _repetition_items(identity, segments, reference_text)),
        ("A-REF", lambda: _reference_items(
            identity, segments, reference_text, asr_words,
        )),
    )
    for code, runner in runners:
        if code not in selected or not detector_enabled(code):
            continue
        started = time.perf_counter()
        try:
            found = runner()
        except Exception:
            found = [_failed(identity, code)]
        elapsed = int((time.perf_counter() - started) * 1000)
        for item in found:
            item["processing_time_ms"] = item.get("processing_time_ms") or elapsed
        items.extend(found)
    full_state_items = list(items)
    suppressed = 0
    if "A-ALERTS" in selected and detector_enabled("A-ALERTS"):
        items, suppressed = cap_actionable(items, limit=top_n_limit())
    document = song_document(
        identity, items, suppressed_count=suppressed,
        extra={
            "song_state": _worst_state(full_state_items),
            "resolution_rate": (retry_stats or {}).get("resolution_rate"),
        },
    )
    return document


def attach_transcription_gate(quality: dict, *, result: Mapping[str, Any] | None,
                              job_id: str) -> dict:
    """Stamp ``quality['quality_gate']`` after the final lyric evaluation.

    The legacy V6 ``decision`` is left untouched so render and delivery
    policy keep their current meaning. The v1 document is the shadow verdict.
    """
    if not isinstance(quality, dict):
        return quality
    result = result or {}
    reference = str(result.get("reference_lyrics") or "")
    if not reference:
        try:
            from language_review import reference_text_of
            reference = reference_text_of(quality)
        except Exception:
            reference = ""
    identity = identity_for(
        job_id=job_id,
        asset_hash=asset_hash_of(str(result.get("audio_sha256") or "")),
        calibration=calibration_status_of(quality),
    )
    quality["quality_gate"] = build_gate_a(
        identity=identity,
        segments=result.get("segments") or [],
        reference_text=reference,
        asr_words=result.get("_asr_words") or [],
        metrics=quality.get("metrics") or {},
        evidence_evaluation=quality.get("evidence_evaluation") or {},
        retry_stats=quality.get("retry") or {},
        detectors=("A-EVIDENCE", "A-WINDOWS", "A-WT", "A-VOC", "A-REP", "A-REF", "A-ALERTS"),
    )
    return quality


def _worst_state(items: list[dict]) -> str:
    from quality_gate_schema import rollup_state
    return rollup_state(item.get("state") for item in items)


def _failed(identity, code: str) -> dict:
    return build_record(
        identity, detector_version=f"{code}@1", category="detector",
        reason_code="detector_failed", state="ERROR",
        infrastructure_error=True,
        recommended_action="none",
        evidence={"detector": code},
    )


def _evidence_items(identity, metrics: Mapping[str, Any],
                    evaluation: Mapping[str, Any]) -> list[dict]:
    metric_status = str(metrics.get("evidence_status") or "").lower()
    status = str(evaluation.get("state") or "").upper()
    if not status:
        status = {
            "error": "ERROR", "not_evaluated": "NOT_EVALUATED",
            "available": "AVAILABLE",
        }.get(metric_status, "")
    reason = str(
        evaluation.get("reason") or metrics.get("evidence_reason") or ""
    )
    if status in {"ERROR", "NOT_EVALUATED"}:
        missing = status != "ERROR"
        errored = not missing
        return [build_record(
            identity, detector_version="A-EVIDENCE@1", category="audio_coverage",
            reason_code=reason or ("coverage_measurement_failed" if errored else "asr_words_unavailable"),
            state="ERROR" if errored else "NOT_EVALUATED",
            evidence_missing=missing, infrastructure_error=errored,
            recommended_action="none",
            evidence={"evidence_status": metrics.get("evidence_status") or status.lower() or "not_evaluated"},
        )]
    if not _has_measurement(metrics) and status != "AVAILABLE":
        return [build_record(
            identity, detector_version="A-EVIDENCE@1", category="audio_coverage",
            reason_code=reason or "coverage_metrics_missing",
            state="NOT_EVALUATED", evidence_missing=True,
            evidence={"evidence_status": "not_evaluated"},
        )]
    audio = _f(metrics.get("audio_coverage"), default=None)
    voiced = _f(metrics.get("voiced_gap_s"), default=0.0)
    uncovered = _f(metrics.get("uncovered_seconds"), default=0.0)
    mismatches = int(metrics.get("text_mismatches") or 0)
    evidence = {
        "audio_coverage": audio,
        "voiced_gap_s": voiced,
        "uncovered_seconds": uncovered,
        "text_mismatches": mismatches,
        "voiced_gaps_measured": bool(
            evaluation.get("voiced_gaps_measured")
            if evaluation.get("voiced_gaps_measured") is not None
            else metrics.get("voiced_gaps_measured")
        ),
    }
    if (
        (audio is not None and audio < 0.80)
        or voiced >= 10.0 or uncovered >= 8.0 or mismatches
    ):
        return [build_record(
            identity, detector_version="A-EVIDENCE@1", category="audio_coverage",
            reason_code="measured_coverage_risk", state="REVIEW", severity="review",
            recommended_action="review measured coverage",
            evidence=evidence,
        )]
    if (audio is not None and audio < 0.90) or voiced >= 3.0 or uncovered >= 3.0:
        return [build_record(
            identity, detector_version="A-EVIDENCE@1", category="audio_coverage",
            reason_code="measured_coverage_warning", state="WARN", severity="warn",
            recommended_action="review measured coverage",
            evidence=evidence,
        )]
    return [build_record(
        identity, detector_version="A-EVIDENCE@1", category="audio_coverage",
        reason_code="coverage_measured", state="PASS",
        evidence=evidence,
    )]


def _window_items(identity, retry_stats: Mapping[str, Any]) -> list[dict]:
    if not retry_stats or not retry_stats.get("attempted"):
        return [build_record(
            identity, detector_version="A-WINDOWS@1", category="consensus_windows",
            reason_code="consensus_not_run", state="NOT_EVALUATED",
            evidence_missing=True, evidence={"attempted": False},
        )]
    rate = retry_stats.get("resolution_rate")
    considered = retry_stats.get("parent_windows_total")
    if considered is None:
        considered = retry_stats.get("windows_considered")
    evidence = {
        "resolution_rate": rate,
        "windows_considered": considered,
        "windows_resolved": retry_stats.get("windows_resolved"),
        "windows_selected": retry_stats.get("windows_selected"),
        "selection_policy": retry_stats.get("selection_policy"),
        "consensus_resolution_rate": retry_stats.get("consensus_resolution_rate"),
    }
    if rate is None:
        return [build_record(
            identity, detector_version="A-WINDOWS@1", category="consensus_windows",
            reason_code="resolution_rate_unavailable", state="NOT_EVALUATED",
            evidence_missing=True, evidence=evidence,
        )]
    if float(rate) <= 0.0 and int(considered or 0) > 0:
        return [build_record(
            identity, detector_version="A-WINDOWS@1", category="consensus_windows",
            reason_code="unresolved_windows", state="WARN", severity="warn",
            recommended_action="inspect top windows",
            evidence=evidence,
        )]
    return [build_record(
        identity, detector_version="A-WINDOWS@1", category="consensus_windows",
        reason_code="windows_resolved", state="PASS", evidence=evidence,
    )]


def _regression_items(identity, previous, current, reference_text: str,
                      asr_words, save_reason: str | None) -> list[dict]:
    if save_reason not in _SAVE_REASONS:
        return []
    if previous is None:
        return [build_record(
            identity, detector_version="A-REG@1", category="version_regression",
            reason_code="no_prior_version", state="PASS",
            evidence={"checkpoint": save_reason, "compared": False},
        )]
    dropped = _dropped_lines(previous, current)
    if not dropped:
        return [build_record(
            identity, detector_version="A-REG@1", category="version_regression",
            reason_code="no_text_regression", state="PASS",
            evidence={"checkpoint": save_reason, "dropped_lines": 0},
        )]
    reference_tokens = _tokens(reference_text)
    asr_tokens = _word_stream_tokens(asr_words)
    if not reference_tokens and not asr_tokens:
        return [build_record(
            identity, detector_version="A-REG@1", category="version_regression",
            reason_code="regression_sources_unavailable", state="NOT_EVALUATED",
            evidence_missing=True,
            evidence={"checkpoint": save_reason, "dropped_lines": len(dropped)},
        )]
    findings = []
    reference_text_norm = " ".join(reference_tokens)
    asr_text_norm = " ".join(asr_tokens)
    for line, segment in dropped:
        in_reference = bool(line) and line in reference_text_norm
        in_asr = bool(line) and line in asr_text_norm
        if not in_reference and not in_asr:
            continue
        findings.append(build_record(
            identity, detector_version="A-REG@1", category="version_regression",
            reason_code="valid_text_regressed", state="REVIEW", severity="review",
            start_ms=_segment_ms(segment, "start"),
            end_ms=_segment_ms(segment, "end"),
            recommended_action="restore dropped line",
            evidence={
                "checkpoint": save_reason,
                "matched_reference": in_reference,
                "matched_asr": in_asr,
                "dropped_text": line[:180],
            },
        ))
    if findings:
        return findings
    return [build_record(
        identity, detector_version="A-REG@1", category="version_regression",
        reason_code="dropped_text_not_in_sources", state="PASS",
        evidence={"checkpoint": save_reason, "dropped_lines": len(dropped)},
    )]


def _word_timing_items(identity, segments) -> list[dict]:
    rows = [segment for segment in (segments or []) if isinstance(segment, dict)]
    if not rows:
        return [build_record(
            identity, detector_version="A-WT@1", category="word_timing",
            reason_code="no_lines", state="NOT_EVALUATED", evidence_missing=True,
            evidence={"lines": 0},
        )]
    findings = []
    checked = 0
    for segment in rows:
        display = _tokens(str(segment.get("text") or ""))
        if not display:
            continue
        checked += 1
        raw_words = segment.get("words")
        if raw_words is None:
            raw_words = segment.get("word_tokens")
        if not isinstance(raw_words, list) or not raw_words:
            findings.append(build_record(
                identity, detector_version="A-WT@1", category="word_timing",
                reason_code="missing_word_timestamps", state="REVIEW",
                severity="review",
                start_ms=_segment_ms(segment, "start"),
                end_ms=_segment_ms(segment, "end"),
                recommended_action="re-align line",
                evidence={
                    "display_tokens": display[:12],
                    "word_tokens": [],
                },
            ))
            continue
        word_tokens = []
        for word in raw_words:
            word_tokens.extend(_tokens(_word_text(word)))
        if not _word_times_are_usable(raw_words):
            findings.append(build_record(
                identity, detector_version="A-WT@1", category="word_timing",
                reason_code="word_timestamps_invalid", state="REVIEW",
                severity="review",
                start_ms=_segment_ms(segment, "start"),
                end_ms=_segment_ms(segment, "end"),
                recommended_action="re-align line",
                evidence={
                    "display_tokens": display[:12],
                    "word_tokens": word_tokens[:12],
                    "timestamps_usable": False,
                },
            ))
            continue
        if word_tokens != display:
            findings.append(build_record(
                identity, detector_version="A-WT@1", category="word_timing",
                reason_code="stale_word_timings", state="REVIEW",
                severity="critical",
                start_ms=_segment_ms(segment, "start"),
                end_ms=_segment_ms(segment, "end"),
                recommended_action="re-align line",
                evidence={
                    "display_tokens": display[:12],
                    "word_tokens": word_tokens[:12],
                },
            ))
    if not checked:
        return [build_record(
            identity, detector_version="A-WT@1", category="word_timing",
            reason_code="no_display_text", state="NOT_EVALUATED",
            evidence_missing=True, evidence={"lines": len(rows)},
        )]
    if findings:
        return findings
    return [build_record(
        identity, detector_version="A-WT@1", category="word_timing",
        reason_code="word_timings_match_display", state="PASS",
        evidence={"lines_checked": checked},
    )]


def _vocalization_items(identity, segments, reference_text: str,
                        metrics: Mapping[str, Any],
                        evaluation: Mapping[str, Any]) -> list[dict]:
    output = " ".join(_tokens(" ".join(
        str(segment.get("text") or "") for segment in (segments or [])
        if isinstance(segment, dict)
    )))
    reference_runs = _vocalization_runs(_tokens(reference_text))
    findings = []
    for run in reference_runs:
        phrase = " ".join(run)
        if phrase and phrase not in output:
            findings.append(build_record(
                identity, detector_version="A-VOC@1", category="vocalization",
                reason_code="omitted_reference_vocalization", state="REVIEW",
                severity="review", recommended_action="listen",
                evidence={
                    "reference_vocalization": phrase[:80],
                    "invents_text": False,
                    "auto_insert": False,
                },
            ))
    measured = evaluation.get("voiced_gaps_measured")
    if measured is None:
        measured = metrics.get("voiced_gaps_measured")
    if measured is None:
        measured = metrics.get("voiced_coverage") is not None
    voiced_s = _f(metrics.get("voiced_gap_s"), default=None)
    if measured and voiced_s is not None and voiced_s >= 3.0:
        findings.append(build_record(
            identity, detector_version="A-VOC@1", category="vocalization",
            reason_code="voiced_singing_gap", state="REVIEW", severity="review",
            recommended_action="listen",
            evidence={
                "voiced_gap_s": voiced_s,
                "voiced_gaps": metrics.get("voiced_gaps"),
                "invents_text": False,
                "auto_insert": False,
            },
        ))
    if findings:
        return findings
    if not reference_text and not measured:
        return [build_record(
            identity, detector_version="A-VOC@1", category="vocalization",
            reason_code="vocal_evidence_unavailable", state="NOT_EVALUATED",
            evidence_missing=True,
            evidence={"invents_text": False, "auto_insert": False},
        )]
    return [build_record(
        identity, detector_version="A-VOC@1", category="vocalization",
        reason_code="no_omitted_vocalization", state="PASS",
        evidence={"invents_text": False, "reference_runs": len(reference_runs)},
    )]


def _repetition_items(identity, segments, reference_text: str) -> list[dict]:
    if not str(reference_text or "").strip():
        return [build_record(
            identity, detector_version="A-REP@1", category="repetition",
            reason_code="reference_unavailable", state="NOT_EVALUATED",
            evidence_missing=True, evidence={},
        )]
    reference_counts = _line_counts(reference_text)
    output_tokens = _output_tokens(segments)
    repeated = {line: count for line, count in reference_counts.items() if count >= 2}
    if not repeated:
        return [build_record(
            identity, detector_version="A-REP@1", category="repetition",
            reason_code="no_repeated_reference_phrase", state="PASS",
            evidence={"reference_lines": len(reference_counts)},
        )]
    findings = []
    for line, reference_count in repeated.items():
        output_count = _contiguous_count(output_tokens, line.split())
        if output_count >= reference_count:
            continue
        start_ms, end_ms = _phrase_span(segments, line)
        findings.append(build_record(
            identity, detector_version="A-REP@1", category="repetition",
            reason_code="missing_repetition", state="REVIEW", severity="review",
            start_ms=start_ms, end_ms=end_ms,
            recommended_action="listen for missing repetition",
            evidence={
                "phrase": line[:180],
                "reference_count": reference_count,
                "output_count": output_count,
                "missing_count": reference_count - output_count,
            },
        ))
    if findings:
        return findings
    return [build_record(
        identity, detector_version="A-REP@1", category="repetition",
        reason_code="repetitions_match_reference", state="PASS",
        evidence={"repeated_phrases": len(repeated)},
    )]


def _reference_items(identity, segments, reference_text: str, asr_words) -> list[dict]:
    items = []
    if not str(reference_text or "").strip():
        items.append(build_record(
            identity, detector_version="A-REF@1", category="reference_phrase",
            reason_code="reference_unavailable", state="NOT_EVALUATED",
            evidence_missing=True, evidence={},
        ))
        items.append(build_record(
            identity, detector_version="A-REFVER@1", category="reference_version",
            reason_code="reference_unavailable", state="NOT_EVALUATED",
            evidence_missing=True, evidence={},
        ))
        return items
    reference_counts = _line_counts(reference_text)
    output_tokens = _output_tokens(segments)
    reference_lines = _nonempty_lines(reference_text)
    editor_lines = _segment_lines(segments)
    missing = []
    for line, reference_count in reference_counts.items():
        if reference_count != 1:
            continue
        needle = line.split()
        if len(needle) < 4:
            continue
        # Near-misses ("todo al final" / "todo final", "jet-set" / "jet set")
        # are the same line. Only a weak match is a missing phrase.
        if _best_token_similarity(output_tokens, needle) >= _PHRASE_SIMILARITY:
            continue
        # A Portuguese line the client asked for is not a missing Spanish
        # reference. Skip only when both sides are clearly different languages.
        if _cross_language_line(line, reference_lines, editor_lines):
            continue
        missing.append(line)
    if missing:
        for line in missing:
            items.append(build_record(
                identity, detector_version="A-REF@1", category="reference_phrase",
                reason_code="missing_reference_phrase", state="REVIEW",
                severity="review", recommended_action="compare line to reference",
                evidence={"phrase": line[:180], "auto_apply": False},
            ))
    else:
        items.append(build_record(
            identity, detector_version="A-REF@1", category="reference_phrase",
            reason_code="reference_phrases_present", state="PASS",
            evidence={"reference_lines": len(reference_counts)},
        ))
    asr_tokens = _word_stream_tokens(asr_words)
    output_tokens = _tokens(" ".join(
        str(segment.get("text") or "") for segment in (segments or [])
        if isinstance(segment, dict)
    ))
    reference_tokens = _tokens(reference_text)
    if len(asr_tokens) < 8:
        items.append(build_record(
            identity, detector_version="A-REFVER@1", category="reference_version",
            reason_code="asr_unavailable_for_version_check", state="NOT_EVALUATED",
            evidence_missing=True, evidence={"asr_tokens": len(asr_tokens)},
        ))
        return items
    ref_overlap = _jaccard(reference_tokens, asr_tokens)
    out_overlap = _jaccard(output_tokens, asr_tokens)
    evidence = {
        "reference_asr_jaccard": round(ref_overlap, 3),
        "output_asr_jaccard": round(out_overlap, 3),
        "auto_apply": False,
    }
    if len(reference_tokens) >= 8 and out_overlap >= 0.55 and ref_overlap <= 0.35:
        items.append(build_record(
            identity, detector_version="A-REFVER@1", category="reference_version",
            reason_code="reference_audio_version_mismatch", state="WARN",
            severity="warn", recommended_action="compare reference to audio master",
            evidence=evidence,
        ))
    else:
        items.append(build_record(
            identity, detector_version="A-REFVER@1", category="reference_version",
            reason_code="reference_agrees_with_audio", state="PASS",
            evidence=evidence,
        ))
    return items


def _has_measurement(metrics: Mapping[str, Any]) -> bool:
    return all(metrics.get(key) is not None for key in (
        "audio_coverage", "uncovered_seconds", "text_mismatches", "voiced_gap_s",
    ))


def _dropped_lines(previous, current) -> list[tuple[str, dict | None]]:
    previous_rows = _text_rows(previous)
    current_counts: dict[str, int] = {}
    for text, _segment in _text_rows(current):
        current_counts[text] = current_counts.get(text, 0) + 1
    seen: dict[str, int] = {}
    dropped = []
    for text, segment in previous_rows:
        if len(text.split()) < 3:
            continue
        seen[text] = seen.get(text, 0) + 1
        if seen[text] > current_counts.get(text, 0):
            dropped.append((text, segment))
    return dropped


def _text_rows(segments) -> list[tuple[str, dict | None]]:
    rows = []
    for segment in segments or []:
        if not isinstance(segment, dict):
            continue
        text = " ".join(_tokens(str(segment.get("text") or "")))
        if text:
            rows.append((text, segment))
    return rows


def _line_counts(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for line in str(text or "").splitlines():
        normalized = " ".join(_tokens(line))
        if len(normalized.split()) < 3:
            continue
        counts[normalized] = counts.get(normalized, 0) + 1
    return counts


def _phrase_span(segments, phrase: str) -> tuple[int | None, int | None]:
    """Span of the first contiguous match, even when a line is split across cards."""
    needle = phrase.split()
    pairs = _token_segments(segments)
    if not needle or len(needle) > len(pairs):
        return None, None
    width = len(needle)
    for index in range(len(pairs) - width + 1):
        if [token for token, _segment in pairs[index:index + width]] != needle:
            continue
        covered = [segment for _token, segment in pairs[index:index + width]]
        starts = [value for value in (_segment_ms(segment, "start") for segment in covered) if value is not None]
        ends = [value for value in (_segment_ms(segment, "end") for segment in covered) if value is not None]
        return (min(starts) if starts else None, max(ends) if ends else None)
    return None, None


def _output_tokens(segments) -> list[str]:
    return [token for token, _segment in _token_segments(segments)]


def _token_segments(segments) -> list[tuple[str, dict]]:
    pairs = []
    for segment in segments or []:
        if not isinstance(segment, dict):
            continue
        for token in _tokens(str(segment.get("text") or "")):
            pairs.append((token, segment))
    return pairs


def _contiguous_count(tokens: list[str], needle: list[str]) -> int:
    """Non-overlapping occurrences of ``needle`` in order, across card boundaries."""
    if not needle or len(needle) > len(tokens):
        return 0
    count = 0
    index = 0
    width = len(needle)
    while index <= len(tokens) - width:
        if tokens[index:index + width] == needle:
            count += 1
            index += width
        else:
            index += 1
    return count


def _word_times_are_usable(words) -> bool:
    """True only when every token has a finite, ordered start and end."""
    previous_start = None
    saw = False
    for word in words or []:
        if not isinstance(word, dict):
            return False
        try:
            start = float(word.get("start"))
            end = float(word.get("end"))
        except (TypeError, ValueError):
            return False
        if not math.isfinite(start) or not math.isfinite(end) or end <= start:
            return False
        if previous_start is not None and start + 1e-6 < previous_start:
            return False
        previous_start = start
        saw = True
    return saw


def _vocalization_runs(tokens: list[str]) -> list[tuple[str, ...]]:
    runs: list[tuple[str, ...]] = []
    current: list[str] = []
    for token in tokens:
        if token in _VOCAL_TOKENS:
            current.append(token)
            continue
        if current:
            runs.extend(_accept_vocal_run(current))
            current = []
    if current:
        runs.extend(_accept_vocal_run(current))
    # Unique, stable order.
    seen = set()
    unique = []
    for run in runs:
        if run not in seen:
            seen.add(run)
            unique.append(run)
    return unique


def _accept_vocal_run(tokens: list[str]) -> list[tuple[str, ...]]:
    if len(tokens) >= 2 or (len(tokens) == 1 and tokens[0] in _COMPOUND_VOCALS):
        return [tuple(tokens)]
    return []


def _word_stream_tokens(words) -> list[str]:
    tokens = []
    for word in words or []:
        tokens.extend(_tokens(_word_text(word)))
    return tokens


def _word_text(word: Any) -> str:
    if isinstance(word, str):
        return word
    if isinstance(word, dict):
        return str(word.get("word") or word.get("text") or word.get("token") or "")
    return ""


def _tokens(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFD", str(text or "").lower())
    cleaned = []
    for char in normalized:
        if unicodedata.category(char) == "Mn":
            continue
        if char in _HYPHENS:
            cleaned.append("-")
        elif char.isalnum() or char.isspace():
            cleaned.append(char)
    tokens = []
    for word in "".join(cleaned).split():
        parts = [part for part in word.split("-") if part]
        if not parts:
            continue
        joined = "".join(parts)
        # "uh-oh" stays the vocal token the detector already knows. "jet-set"
        # splits, so it can match the editor's "jet set".
        if len(parts) > 1 and joined in _VOCAL_TOKENS:
            tokens.append(joined)
        else:
            tokens.extend(parts)
    return tokens


def _nonempty_lines(text: str) -> list[str]:
    lines = []
    for line in str(text or "").splitlines():
        normalized = " ".join(_tokens(line))
        if normalized:
            lines.append(normalized)
    return lines


def _segment_lines(segments) -> list[str]:
    lines = []
    for segment in segments or []:
        if not isinstance(segment, dict):
            continue
        normalized = " ".join(_tokens(str(segment.get("text") or "")))
        if normalized:
            lines.append(normalized)
    return lines


def _best_token_similarity(haystack: list[str], needle: list[str]) -> float:
    """Best SequenceMatcher ratio of ``needle`` against a nearby window.

    The window width is the phrase length ±2, so a dropped or added word
    ("todo al final" vs "todo final") still lands on the same line.
    """
    if not needle or not haystack:
        return 0.0
    if _contiguous_count(haystack, needle) > 0:
        return 1.0
    best = 0.0
    width_min = max(1, len(needle) - 2)
    width_max = len(needle) + 2
    limit = len(haystack)
    for width in range(width_min, width_max + 1):
        if width > limit:
            continue
        for start in range(limit - width + 1):
            ratio = SequenceMatcher(
                None, needle, haystack[start:start + width], autojunk=False,
            ).ratio()
            if ratio > best:
                best = ratio
                if best >= 1.0:
                    return best
    return best


def _line_language(tokens: list[str]) -> str | None:
    unique = set(tokens)
    scores = {
        lang: len(unique & markers) for lang, markers in _LANGUAGE_MARKERS.items()
    }
    best = max(scores, key=scores.get)
    best_score = scores[best]
    others = sum(score for lang, score in scores.items() if lang != best)
    if best_score >= 2 and best_score > others:
        return best
    return None


def _cross_language_line(line: str, reference_lines: list[str], editor_lines: list[str]) -> bool:
    """True when the editor line in the same slot is clearly another language."""
    try:
        index = reference_lines.index(line)
    except ValueError:
        return False
    if index < 0 or index >= len(editor_lines):
        return False
    reference_language = _line_language(line.split())
    editor_language = _line_language(editor_lines[index].split())
    return bool(
        reference_language and editor_language
        and reference_language != editor_language
    )


def _token(text: str) -> str:
    tokens = _tokens(text)
    return tokens[0] if tokens else ""


def _jaccard(left: list[str], right: list[str]) -> float:
    a, b = set(left), set(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _segment_ms(segment: Mapping[str, Any] | None, key: str) -> int | None:
    if not isinstance(segment, Mapping):
        return None
    try:
        return int(round(float(segment.get(key)) * 1000))
    except (TypeError, ValueError):
        return None


def _f(value, default=None):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number
