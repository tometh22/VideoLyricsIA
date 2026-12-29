"""Attest catalogue lyrics against an audio-first ASR transcript.

Catalogue text is a candidate.  This module decides whether the independent
audio-first word sequence supports using that candidate for local vocabulary
correction or whole-song alignment.  It emits metrics only, never lyric text.
"""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
import math
import re
import unicodedata
from typing import Any, Mapping, Sequence

from evidence_contracts import privacy_fingerprint
from reference_window import find_reference_window


_TRUSTED_SOURCES = {
    "human_verified", "user_verified", "accepted_delivery", "licensed_provider",
}
_STOP = {
    "a", "al", "de", "del", "el", "en", "es", "la", "las", "lo", "los",
    "o", "por", "que", "se", "si", "su", "un", "una", "y",
    "a", "an", "and", "are", "at", "for", "in", "is", "it", "of", "on",
    "the", "to", "you",
}
# Audio fragment rule (demos of ~30 s, Shorts, Canvas).  Catalogue text
# describes the whole song, so measuring coverage against all of it rejects
# every fragment (8-24 % coverage on 15 production demos, 16-Nov-2026, while
# 85-100 % of the fragment's ASR was contained in the lyric).  When the audio
# is at most FRAGMENT_MAX_AUDIO_S long, its ASR timeline is complete and the
# ASR has at most FRAGMENT_MAX_TOKEN_RATIO of the reference's content tokens,
# the metrics are measured on the window of consecutive reference lines that
# best matches the ASR (``reference_window``; a wrong song scores ~0.39 and is
# not windowed).  A windowed reference can at most attest VOCABULARY: it never
# authorizes whole-song forced alignment, because the rest of the reference is
# by definition not in this audio.  Full-length audio is never windowed.
FRAGMENT_MAX_AUDIO_S = 120.0
FRAGMENT_MAX_TOKEN_RATIO = 0.5


def _tokens(value: Any, *, include_stop_words: bool = False) -> list[str]:
    normalized = unicodedata.normalize("NFKD", str(value or "").casefold())
    normalized = "".join(
        char for char in normalized if unicodedata.category(char) != "Mn"
    )
    return [
        token for token in re.findall(r"[^\W_]+", normalized, re.UNICODE)
        if include_stop_words or token not in _STOP
    ]


def _segments_text(segments: Sequence[Mapping[str, Any]]) -> str:
    return " ".join(
        str(segment.get("text") or segment.get("t") or "")
        for segment in segments if isinstance(segment, Mapping)
    )


def _multiset_overlap(left: list[str], right: list[str]) -> int:
    return sum((Counter(left) & Counter(right)).values())


def _finite(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def assess_reference_attestation(
    reference_text: str,
    asr_segments: Sequence[Mapping[str, Any]],
    *,
    reference_source: str = "catalog_unverified",
    audio_duration_s: float | None = None,
    is_live: bool = False,
) -> dict[str, Any]:
    reference_tokens = _tokens(reference_text)
    asr_tokens = _tokens(_segments_text(asr_segments))
    duration = _finite(audio_duration_s)
    ends = [
        value for value in (
            _finite(segment.get("end", segment.get("e")))
            for segment in asr_segments if isinstance(segment, Mapping)
        ) if value is not None
    ]
    last_end = max(ends, default=0.0)
    trailing_gap = max(0.0, duration - last_end) if duration else None
    timeline_observed = bool(
        duration is None
        or trailing_gap is not None
        and trailing_gap <= max(45.0, 0.20 * duration)
    )

    window = None
    if (
        duration is not None
        and duration <= FRAGMENT_MAX_AUDIO_S
        and timeline_observed
        and asr_tokens
        and len(asr_tokens) <= FRAGMENT_MAX_TOKEN_RATIO * len(reference_tokens)
    ):
        reference_lines = str(reference_text or "").splitlines()
        window = find_reference_window(reference_lines, _segments_text(asr_segments))
        if window is not None:
            reference_tokens = _tokens("\n".join(
                reference_lines[window["start_line"]:window["end_line"]]
            ))
    overlap = _multiset_overlap(reference_tokens, asr_tokens)
    asr_containment = overlap / len(asr_tokens) if asr_tokens else 0.0
    reference_coverage = overlap / len(reference_tokens) if reference_tokens else 0.0
    ordered_similarity = SequenceMatcher(None, reference_tokens, asr_tokens).ratio()
    # A repeated chorus can dominate whole-song averages while a verse is
    # missing or unrelated. Do not let that average authorize rebucketing all
    # timed words into the reference's lines. Small ASR spelling/mishearing
    # differences remain eligible; a run of four unsupported content words in
    # either sequence requires audio-owned structure. This is a conservative
    # routing guard, not a claim that the ASR is the correct lyric.
    unmatched_runs = [
        max(reference_end - reference_start, asr_end - asr_start)
        for tag, reference_start, reference_end, asr_start, asr_end
        in SequenceMatcher(
            None, reference_tokens, asr_tokens, autojunk=False,
        ).get_opcodes()
        if tag != "equal"
    ]
    longest_unmatched_run = max(unmatched_runs, default=0)
    structure_supported = longest_unmatched_run < 4
    attestation_score = (
        0.45 * ordered_similarity
        + 0.35 * asr_containment
        + 0.20 * reference_coverage
    )

    trusted = str(reference_source or "") in _TRUSTED_SOURCES
    independently_attested = bool(
        len(reference_tokens) >= 4
        and len(asr_tokens) >= 4
        and attestation_score >= 0.62
        and asr_containment >= 0.62
        and reference_coverage >= 0.50
    )
    local_vocabulary_supported = bool(
        trusted
        or independently_attested
        or (
            attestation_score >= 0.56
            and asr_containment >= 0.65
            and reference_coverage >= 0.35
        )
    )
    global_alignment_supported = bool(
        local_vocabulary_supported
        and window is None
        and not is_live
        and timeline_observed
        and reference_coverage >= 0.60
        and ordered_similarity >= 0.52
        and structure_supported
    )
    if trusted:
        status = "trusted"
    elif independently_attested:
        status = "independently_attested"
    elif local_vocabulary_supported:
        status = "local_vocabulary_only"
    else:
        status = "unsafe_without_witness"
    reasons = []
    if not local_vocabulary_supported:
        reasons.append("reference_text_not_attested")
    if not timeline_observed:
        reasons.append("asr_timeline_incomplete")
    if is_live:
        reasons.append("live_structure_requires_local_alignment")
    if not structure_supported:
        reasons.append("reference_contains_unmatched_passage")
    if window is not None:
        reasons.append("reference_window_fragment")
    if local_vocabulary_supported and not global_alignment_supported and not is_live:
        reasons.append("global_structure_not_attested")

    return {
        "schema_version": "reference-asr-attestation-v1",
        "reference_source": reference_source,
        "text_status": status,
        "allow_vocabulary_reconciliation": local_vocabulary_supported,
        "allow_global_forced_alignment": global_alignment_supported,
        "require_local_alignment": not global_alignment_supported,
        "reasons": reasons,
        "metrics": {
            # Line wrapping is editorial, not evidence of another recording.
            # Keep all words here: the content-token score omits stop words.
            "normalized_text_matches": bool(
                _tokens(reference_text, include_stop_words=True)
                and _tokens(reference_text, include_stop_words=True)
                == _tokens(_segments_text(asr_segments), include_stop_words=True)
            ),
            "reference_token_count": len(reference_tokens),
            "asr_token_count": len(asr_tokens),
            "ordered_similarity": round(ordered_similarity, 6),
            "asr_token_containment": round(asr_containment, 6),
            "reference_token_coverage": round(reference_coverage, 6),
            "attestation_score": round(attestation_score, 6),
            "longest_unmatched_content_run": longest_unmatched_run,
            "timeline_observed": timeline_observed,
            "trailing_gap_s": round(trailing_gap, 6) if trailing_gap is not None else None,
            # "window": coverage measured on the reference lines this audio
            # fragment sings (see FRAGMENT_MAX_AUDIO_S), not on the song.
            "coverage_scope": "window" if window is not None else "song",
            "reference_window": (
                {key: window[key] for key in (
                    "start_line", "end_line", "score", "reference_lines",
                )} if window is not None else None
            ),
        },
        "identities": {
            # Catalogue lyrics are low-entropy copyrighted text.  Plain
            # SHA-256 would be dictionary-reversible, so identities abstain
            # unless the deployment has a strong HMAC key configured.
            "reference_fingerprint": privacy_fingerprint(
                "reference-attestation-candidate", reference_text,
            ),
            "asr_fingerprint": privacy_fingerprint(
                "reference-attestation-asr", _segments_text(asr_segments),
            ),
        },
    }


def reference_gate_action(
    report: Mapping[str, Any] | None,
    *,
    mode: str,
    is_live: bool,
) -> str:
    """Choose the mutation policy without conflating text and structure.

    ``observe`` never changes output.  In ``enforce`` a studio catalogue may
    only own whole-song reconciliation when both its vocabulary and structure
    were independently attested.  Live recordings may use an attested
    catalogue locally, but their performance order always remains audio-owned.
    """
    normalized_mode = str(mode or "off").strip().lower()
    if normalized_mode not in {"observe", "enforce"} or not report:
        return "disabled"
    if normalized_mode == "observe":
        return "observe"
    if not bool(report.get("allow_vocabulary_reconciliation")):
        return "audio_first"
    if is_live:
        return "local_only"
    if not bool(report.get("allow_global_forced_alignment")):
        return "audio_first"
    return "reference_allowed"


def effective_reference_gate_mode(
    configured_mode: str,
    *,
    reference_source: str | None,
    reference_required: bool,
) -> str:
    """Never let a catalogue lyric bypass independent audio attestation.

    ``observe`` remains available for non-catalogue diagnostics. External
    lyrics can replace heard words only after the ASR witness supports both
    their vocabulary and whole-song structure.
    """
    source = str(reference_source or "").strip().lower()
    if reference_required or source in {"lrclib", "genius", "gemini"}:
        return "enforce"
    return str(configured_mode or "off").strip().lower()


# --- Public-lyrics (LRCLIB) gate, validated 01-Dec-2026 ---------------------
# The structural attestation above was designed for catalogue sheets and is
# too strict for community lyrics: on 60 unseen approved campaign songs it let
# 13 of 53 LRCLIB lyrics through and left text errors unchanged (12.0 -> 12.1
# per 100 approved words). The rule below was pre-registered on 24 catalogue
# songs and validated on those 60: use the public lyric only when its
# duration matches the upload and its words are close to what the audio-first
# ASR heard (word edit distance), otherwise keep the audio transcription.
# Result with Genly's own ASR as witness: 12.0 -> 10.0 errors per 100 words;
# the alignment step still declines (and keeps the ASR) when the text does
# not fit the audio.
LRCLIB_MAX_EDIT_RATIO = 0.35
LRCLIB_MAX_DURATION_DELTA_S = 5.0


def _word_edit_distance(left: Sequence[str], right: Sequence[str]) -> int:
    previous = list(range(len(right) + 1))
    for i, token in enumerate(left, 1):
        current = [i] + [0] * len(right)
        for j, other in enumerate(right, 1):
            current[j] = min(
                previous[j] + 1,
                current[j - 1] + 1,
                previous[j - 1] + (token != other),
            )
        previous = current
    return previous[-1]


def assess_public_lyrics_gate(
    reference_text: str,
    asr_segments: Sequence[Mapping[str, Any]],
    *,
    reference_duration_s: float | None,
    audio_duration_s: float | None,
    max_edit_ratio: float = LRCLIB_MAX_EDIT_RATIO,
    max_duration_delta_s: float = LRCLIB_MAX_DURATION_DELTA_S,
) -> dict[str, Any]:
    """Decide whether a public (LRCLIB) lyric may author the song's text.

    Edit ratio = word-level Levenshtein distance between the audio-first ASR
    and the public lyric, divided by the ASR word count (all words, accents
    folded). Missing durations fail closed: without them a studio lyric can
    land on a live cut or a radio edit, the failure that retired the old
    LRCLIB fast path in May 2026.
    """
    asr_words = _tokens(_segments_text(asr_segments), include_stop_words=True)
    reference_words = _tokens(reference_text, include_stop_words=True)
    reference_duration = _finite(reference_duration_s)
    audio_duration = _finite(audio_duration_s)
    duration_delta = (
        abs(reference_duration - audio_duration)
        if reference_duration is not None and audio_duration is not None
        else None
    )
    edit_ratio = (
        _word_edit_distance(asr_words, reference_words) / len(asr_words)
        if asr_words else None
    )
    reasons = []
    if duration_delta is None:
        reasons.append("duration_unknown")
    elif duration_delta > max_duration_delta_s:
        reasons.append("duration_mismatch")
    if len(asr_words) < 4 or len(reference_words) < 4:
        reasons.append("too_few_words")
    elif edit_ratio is None or edit_ratio > max_edit_ratio:
        reasons.append("asr_disagrees")
    return {
        "schema_version": "public-lyrics-gate-v1",
        "allowed": not reasons,
        "reasons": reasons,
        "metrics": {
            "duration_delta_s": round(duration_delta, 3) if duration_delta is not None else None,
            "edit_ratio": round(edit_ratio, 6) if edit_ratio is not None else None,
            "asr_word_count": len(asr_words),
            "reference_word_count": len(reference_words),
            "max_edit_ratio": max_edit_ratio,
            "max_duration_delta_s": max_duration_delta_s,
        },
    }
