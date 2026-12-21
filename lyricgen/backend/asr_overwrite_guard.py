"""Keep high-confidence ASR text when a later pass disagrees with what was heard.

Catalog merge and text-correction may replace a line with reference lyrics.
When the acoustic word scores average at least 0.70 and the replacement
shares fewer than 40% of the heard tokens, the heard line stays and the
row is flagged for review instead of being overwritten silently.
"""
from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger("genly.asr_overwrite_guard")

SCORE_FLOOR = 0.70
CONTAINMENT_FLOOR = 0.40
REVIEW_REASON = "asr_overwrite_blocked"

_TOKEN_RE = re.compile(r"[^a-z0-9áéíóúüñ\s]", re.IGNORECASE)


def _tokens(text: Any) -> set[str]:
    cleaned = _TOKEN_RE.sub(" ", str(text or "").lower())
    return {tok for tok in cleaned.split() if tok}


def mean_word_score(segment: dict | None) -> float | None:
    if not isinstance(segment, dict):
        return None
    scores = []
    for word in segment.get("words") or []:
        if not isinstance(word, dict):
            continue
        raw = word.get("score", word.get("confidence"))
        if isinstance(raw, (int, float)):
            scores.append(float(raw))
    if not scores:
        return None
    return sum(scores) / len(scores)


def replacement_disagrees(heard: Any, proposed: Any) -> bool:
    heard_text = str(heard or "").strip()
    proposed_text = str(proposed or "").strip()
    if not heard_text or heard_text == proposed_text:
        return False
    heard_tok = _tokens(heard_text)
    if not heard_tok:
        return False
    containment = len(heard_tok & _tokens(proposed_text)) / len(heard_tok)
    return containment < CONTAINMENT_FLOOR


def _flag(segment: dict, proposed_text: str) -> dict:
    row = dict(segment)
    row["review"] = True
    reasons = list(row.get("review_reasons") or [])
    if REVIEW_REASON not in reasons:
        reasons.append(REVIEW_REASON)
    row["review_reasons"] = reasons
    row["asr_overwrite_blocked"] = True
    row["rejected_replacement_text"] = proposed_text
    return row


def protect_heard_segment(heard: dict, proposed: dict) -> dict:
    """Return ``proposed``, or the heard line flagged for review."""
    if not isinstance(heard, dict) or not isinstance(proposed, dict):
        return proposed
    score = mean_word_score(heard)
    if score is None or score < SCORE_FLOOR:
        return proposed
    heard_text = str(heard.get("text") or "")
    proposed_text = str(proposed.get("text") or "")
    if not replacement_disagrees(heard_text, proposed_text):
        return proposed
    kept = dict(heard)
    # Keep the heard clocks and text; copy non-lyric metadata from the proposal
    # only when the heard row does not already carry it.
    for key, value in proposed.items():
        if key in {"text", "words", "start", "end", "review", "review_reasons"}:
            continue
        kept.setdefault(key, value)
    logger.info(
        "[ASR-GUARD] kept high-confidence ASR %r (score=%.2f) instead of %r",
        heard_text[:60], score, proposed_text[:60],
    )
    return _flag(kept, proposed_text)


def _overlap(a: dict, b: dict) -> float:
    try:
        start = max(float(a.get("start", 0)), float(b.get("start", 0)))
        end = min(float(a.get("end", 0)), float(b.get("end", 0)))
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, end - start)


def protect_catalog_segments(aligned_segments: list, heard_segments: list) -> tuple[list, int]:
    """Restore high-confidence ASR lines that catalog alignment overwrote."""
    heard = [row for row in (heard_segments or []) if isinstance(row, dict)]
    blocked = 0
    out = []
    for segment in aligned_segments or []:
        if not isinstance(segment, dict):
            out.append(segment)
            continue
        best = None
        best_overlap = 0.0
        for candidate in heard:
            overlap = _overlap(segment, candidate)
            if overlap > best_overlap:
                best_overlap = overlap
                best = candidate
        if best is None or best_overlap <= 0:
            out.append(segment)
            continue
        protected = protect_heard_segment(best, segment)
        if protected.get("asr_overwrite_blocked"):
            blocked += 1
        out.append(protected)
    return out, blocked
