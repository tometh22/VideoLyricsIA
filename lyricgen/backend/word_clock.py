"""Single contract for per-word clocks on a lyric line.

A line's ``words`` may drive karaoke / word-timed looks when they still
spell the visible text and overlap the line window. Clocks that no longer
match the text, have broken times, or landed on another part of the song
are stale: they are dropped and the line is marked so a later aligner can
refill them.

A first word more than ``WORD_ONSET_SKEW_S`` after ``segment.start`` is a
late onset. That gap is normal when a caption opens early so the viewer
can read it, and word-timed looks must still paint that word on its sung
onset. The same gap is stale after a text edit, merge, split, or resize
that moved the window away from the clocks: those mutations drop the
words. Pre-render flags every late onset and re-aligns the window; freshly
aligned clocks replace the old ones when the aligner returns a usable set.
"""
from __future__ import annotations

import logging
import math
import unicodedata
from typing import Any

logger = logging.getLogger("genly.word_clock")

WORD_ONSET_SKEW_S = 0.5
WINDOW_EPS_S = 1e-4
SUNG_GAP_S = 3.0


def norm_token(text: Any) -> str:
    out = unicodedata.normalize("NFC", str(text or "")).lower()
    return "".join(ch for ch in out if ch.isalnum())


def display_tokens(text: Any) -> list[str]:
    return [tok for tok in (norm_token(part) for part in str(text or "").split()) if tok]


def word_tokens(words: Any) -> list[str]:
    if not isinstance(words, list):
        return []
    out = []
    for word in words:
        if isinstance(word, dict):
            tok = norm_token(word.get("word", ""))
        else:
            tok = norm_token(word)
        if tok:
            out.append(tok)
    return out


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def word_clock_issue(segment: dict | None) -> str | None:
    """Return why ``words`` cannot be trusted, or None when they are current.

    Empty-text rows are ignored: they never paint a lyric.
    """
    if not isinstance(segment, dict):
        return "invalid_segment"
    text = str(segment.get("text") or "").strip()
    if not text:
        return None
    words = segment.get("words")
    if not isinstance(words, list) or not words:
        return "missing_words"
    tokens = display_tokens(text)
    got = word_tokens(words)
    if not tokens or tokens != got:
        return "token_mismatch"
    start = _finite(segment.get("start"))
    end = _finite(segment.get("end"))
    if start is None or end is None or end <= start:
        return "invalid_clocks"
    previous = start
    first_start = None
    for word in words:
        if not isinstance(word, dict):
            return "invalid_clocks"
        ws = _finite(word.get("start"))
        we = _finite(word.get("end"))
        if ws is None or we is None or we <= ws:
            return "invalid_clocks"
        # 50 ms of aligner jitter between neighbouring words is still usable;
        # the renderer already clamps monotonicity at paint time.
        if ws + 0.05 < previous:
            return "invalid_clocks"
        if first_start is None:
            first_start = ws
        previous = max(previous, we)
    # Words may overrun a caption that ends too soon; the consistency pass
    # uses that overrun to extend the line. Zero overlap means the clocks
    # belong to another part of the song.
    span_start = min(_finite(word.get("start")) for word in words)
    span_end = max(_finite(word.get("end")) for word in words)
    if min(end, span_end) - max(start, span_start) <= 0:
        return "temporally_offset"
    return None


def onset_skew_s(segment: dict | None) -> float | None:
    """Seconds from ``segment.start`` to the first word, or None."""
    if not isinstance(segment, dict):
        return None
    words = segment.get("words")
    if not isinstance(words, list) or not words or not isinstance(words[0], dict):
        return None
    start = _finite(segment.get("start"))
    first = _finite(words[0].get("start"))
    if start is None or first is None:
        return None
    return first - start


def onset_is_late(segment: dict | None) -> bool:
    skew = onset_skew_s(segment)
    return skew is not None and skew > WORD_ONSET_SKEW_S


def words_are_current(segment: dict | None) -> bool:
    if not isinstance(segment, dict):
        return False
    if not str(segment.get("text") or "").strip():
        return False
    if segment.get("words_stale"):
        return False
    return word_clock_issue(segment) is None


def sanitize_segment_words(segment: dict) -> dict:
    """Drop stale clocks and mark the line. Current clocks pass through."""
    row = dict(segment)
    text = str(row.get("text") or "").strip()
    if not text:
        return row
    issue = word_clock_issue(row)
    if issue is None and not row.get("words_stale"):
        return row
    if issue is None and row.get("words_stale"):
        # A stale mark means these clocks must not drive the renderer, even
        # when the tokens still happen to match the visible text.
        row.pop("words", None)
        row["words_stale"] = True
        return row
    # A line that never carried clocks stays wordless. Only drop and mark
    # rows whose existing `words` no longer match the visible contract.
    if issue == "missing_words" and not row.get("words"):
        return row
    row.pop("words", None)
    row["words_stale"] = True
    return row


def sanitize_segments_words(segments: list | None) -> list:
    if not isinstance(segments, list):
        return []
    return [
        sanitize_segment_words(segment) if isinstance(segment, dict) else segment
        for segment in segments
    ]


def _sung_spans(segments: list, extra_spans: list | None = None) -> list[tuple[float, float]]:
    spans: list[tuple[float, float]] = []
    for segment in segments or []:
        if not isinstance(segment, dict):
            continue
        for word in segment.get("words") or []:
            if not isinstance(word, dict):
                continue
            start, end = _finite(word.get("start")), _finite(word.get("end"))
            if start is None or end is None or end <= start:
                continue
            spans.append((start, end))
    for span in extra_spans or []:
        if isinstance(span, dict):
            start, end = _finite(span.get("start")), _finite(span.get("end"))
        elif isinstance(span, (list, tuple)) and len(span) >= 2:
            start, end = _finite(span[0]), _finite(span[1])
        else:
            continue
        if start is None or end is None or end <= start:
            continue
        spans.append((start, end))
    spans.sort()
    merged: list[tuple[float, float]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1] + 0.05:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _lyric_intervals(segments: list) -> list[tuple[float, float]]:
    intervals = []
    for segment in segments or []:
        if not isinstance(segment, dict):
            continue
        if not str(segment.get("text") or "").strip():
            continue
        start, end = _finite(segment.get("start")), _finite(segment.get("end"))
        if start is None or end is None or end <= start:
            continue
        intervals.append((start, end))
    intervals.sort()
    return intervals


def uncovered_sung_gaps(
    segments: list,
    extra_spans: list | None = None,
    *,
    min_gap_s: float = SUNG_GAP_S,
) -> list[dict]:
    """Sung stretches of at least ``min_gap_s`` with no lyric line covering them."""
    lyrics = _lyric_intervals(segments)
    gaps = []
    for sung_start, sung_end in _sung_spans(segments, extra_spans):
        cursor = sung_start
        for line_start, line_end in lyrics:
            if line_end <= cursor:
                continue
            if line_start >= sung_end:
                break
            if line_start - cursor >= min_gap_s:
                gaps.append({
                    "start": round(cursor, 3),
                    "end": round(line_start, 3),
                    "duration": round(line_start - cursor, 3),
                })
            cursor = max(cursor, line_end)
            if cursor >= sung_end:
                break
        if sung_end - cursor >= min_gap_s:
            gaps.append({
                "start": round(cursor, 3),
                "end": round(sung_end, 3),
                "duration": round(sung_end - cursor, 3),
            })
    return gaps


def inspect_pre_render(segments: list, extra_sung_spans: list | None = None) -> dict:
    """Deterministic lyric-clock report used immediately before an MP4 render."""
    issues = []
    for index, segment in enumerate(segments or []):
        if not isinstance(segment, dict):
            continue
        text = str(segment.get("text") or "").strip()
        if not text:
            continue
        issue = word_clock_issue(segment)
        if issue is None and onset_is_late(segment):
            issue = "late_onset"
        if issue:
            issues.append({
                "index": index,
                "code": issue,
                "start": segment.get("start"),
                "end": segment.get("end"),
                "text": text[:80],
            })
    gaps = uncovered_sung_gaps(segments, extra_sung_spans)
    for gap in gaps:
        issues.append({
            "index": None,
            "code": "sung_gap_without_lyrics",
            "start": gap["start"],
            "end": gap["end"],
            "text": "",
        })
    counts: dict[str, int] = {}
    for issue in issues:
        counts[issue["code"]] = counts.get(issue["code"], 0) + 1
    return {
        "ok": not issues,
        "issues": issues,
        "counts": counts,
        "sung_gaps": gaps,
    }


def realign_stale_windows(segments: list, audio_path: str | None, *, job_id: str = "") -> list:
    """Re-align only lines whose clocks are missing or stale, via local CTC.

    Declines quietly when CTC is off, the audio is missing, or a window is
    outside the aligner's range. Never raises: a failed line stays wordless
    so the renderer can synthesize from the line window.
    """
    if not segments or not audio_path:
        return segments
    try:
        import os
        if not os.path.exists(audio_path):
            return segments
        import ctc_align
    except Exception as exc:  # noqa: BLE001 — render must continue
        logger.info("[WORD-CLOCK] CTC unavailable (%s)", type(exc).__name__)
        return segments

    out = []
    repaired = 0
    for segment in segments:
        if not isinstance(segment, dict):
            out.append(segment)
            continue
        text = str(segment.get("text") or "").strip()
        late = onset_is_late(segment)
        if not text or (words_are_current(segment) and not segment.get("words_stale") and not late):
            out.append(segment)
            continue
        start = _finite(segment.get("start"))
        end = _finite(segment.get("end"))
        if start is None or end is None:
            out.append(sanitize_segment_words(segment))
            continue
        try:
            proposal = ctc_align.align_line(audio_path, text, start, end, job_id=job_id)
        except Exception as exc:  # noqa: BLE001
            logger.info("[WORD-CLOCK] CTC line align failed (%s)", type(exc).__name__)
            out.append(sanitize_segment_words(segment))
            continue
        words = proposal.get("words") if isinstance(proposal, dict) else None
        candidate = dict(segment)
        if isinstance(words, list) and words:
            candidate["words"] = words
            candidate.pop("words_stale", None)
            if words_are_current(candidate):
                out.append(candidate)
                repaired += 1
                continue
        # A late onset whose clocks still match the text is acoustic evidence
        # until a fresh alignment replaces it. Dropping it would paint the
        # word at the line start, before it is sung.
        if words_are_current(segment) and not segment.get("words_stale"):
            out.append(segment)
            continue
        out.append(sanitize_segment_words(segment))
    if repaired:
        logger.info("[WORD-CLOCK] CTC re-aligned %d stale window(s)", repaired)
    return out


def prepare_segments_for_render(
    segments: list,
    audio_path: str | None = None,
    *,
    job_id: str = "",
    extra_sung_spans: list | None = None,
) -> tuple[list, dict]:
    """Inspect, drop stale clocks, then re-align only the broken windows."""
    report = inspect_pre_render(segments, extra_sung_spans)
    prepared = sanitize_segments_words(segments)
    if audio_path:
        prepared = realign_stale_windows(prepared, audio_path, job_id=job_id)
    remaining = inspect_pre_render(prepared, extra_sung_spans)
    report["remaining"] = remaining
    if report["issues"] or remaining["issues"]:
        logger.warning(
            "[PRE-RENDER] word-clock issues before=%s remaining=%s",
            report.get("counts"), remaining.get("counts"),
        )
    return prepared, report
