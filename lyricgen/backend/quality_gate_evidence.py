"""Recompute Quality V6 audio-coverage metrics without a new provider call.

The quality job used to copy ``metrics`` forward. When the worker had skipped
coverage because raw ASR words were missing, that copy froze
``quality_evidence_unavailable`` forever. This module either measures the
four required fields from words already in memory, or returns an explicit
``not_evaluated`` / ``error`` marker with those fields omitted. It never
invents a coverage of 1.0.
"""
from __future__ import annotations

COVERAGE_FIELDS = (
    "audio_coverage", "asr_word_coverage", "voiced_coverage", "voiced_total_s",
    "uncovered_spans", "uncovered_seconds", "worst_span_s", "text_mismatches",
    "voiced_gaps", "voiced_gap_s",
    "independent_witness_words", "independent_audio_coverage",
    "independent_text_mismatches", "independent_uncovered_spans",
    "independent_uncovered_seconds",
    "evidence_status", "evidence_reason", "voiced_gaps_measured",
)

REQUIRED_FIELDS = (
    "audio_coverage", "uncovered_seconds", "text_mismatches", "voiced_gap_s",
)


def fresh_coverage_metrics(segments, *, words=None, independent_words=None,
                           stem_path: str | None = None,
                           audio_duration: float | None = None,
                           previous: dict | None = None,
                           live_hint: bool = False,
                           rescue_skipped=None) -> dict:
    """Return metrics for ``evaluate`` without reusing coverage numbers.

    Non-coverage keys on ``previous`` (language, is_live, …) are preserved.
    The four coverage fields are either freshly measured or absent.
    """
    base = {
        key: value for key, value in dict(previous or {}).items()
        if key not in COVERAGE_FIELDS
    }
    usable = [word for word in (words or []) if isinstance(word, dict)]
    if not usable:
        base["evidence_status"] = "not_evaluated"
        base["evidence_reason"] = "asr_words_unavailable"
        base["voiced_gaps_measured"] = False
        return base
    try:
        from audio_coverage import (
            audio_coverage, summarize, text_mismatches, uncovered_spans,
        )
        summary = summarize(
            segments, usable, stem_path=stem_path,
            audio_duration=audio_duration, live_hint=live_hint,
            rescue_skipped=rescue_skipped,
        )
    except Exception:
        base["evidence_status"] = "error"
        base["evidence_reason"] = "coverage_measurement_failed"
        base["voiced_gaps_measured"] = False
        return base
    if not isinstance(summary, dict) or not set(REQUIRED_FIELDS).issubset(summary):
        base["evidence_status"] = "error"
        base["evidence_reason"] = "coverage_measurement_incomplete"
        base["voiced_gaps_measured"] = False
        return base
    base.update(summary)
    base["voiced_gaps_measured"] = summary.get("voiced_coverage") is not None
    base["evidence_status"] = "available"
    base["evidence_reason"] = None
    if audio_duration is not None:
        try:
            base["audio_duration_s"] = round(float(audio_duration), 3)
        except (TypeError, ValueError):
            pass
    witness = [word for word in (independent_words or []) if isinstance(word, dict)]
    if witness:
        try:
            gaps = uncovered_spans(segments, witness)
            base["independent_witness_words"] = len(witness)
            base["independent_audio_coverage"] = audio_coverage(segments, witness)
            base["independent_text_mismatches"] = len(text_mismatches(segments, witness))
            base["independent_uncovered_spans"] = len(gaps)
            base["independent_uncovered_seconds"] = round(sum(
                max(0.0, float(end) - float(start)) for start, end, _count in gaps
            ), 3)
        except Exception:
            # Primary coverage is still real. Losing the witness is not a
            # reason to pretend the primary measurement did not happen.
            pass
    return base
