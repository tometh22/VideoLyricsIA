"""Gate B — visual preflight, shadow only.

Runs after the ASS document is built and before FFmpeg. It measures the
document against the approved segments and writes findings. It does not
block a render and it does not rewrite the ASS.

Detectors
- B-ASS: onset, overlap, early exit, invalid durations, synthesized clocks
- B-PROF: client aesthetic preferences (WARN, never a ban)
- B-CAP: cap height in px, safe area, how many words are on screen at once
- B-LB: a line whose break changes while it is on screen
"""
from __future__ import annotations

import os
import re
import time
import unicodedata
from dataclasses import dataclass, field

import ass_render
import lyric_looks as looks
import quality_gate_v1 as qg
from client_aesthetic_profiles import (
    AestheticProfile,
    is_clean_sans,
    resolve_profile,
    weight_outside_medium_bold,
)

# Early appearance against the approved clock. The designed leads (30 ms
# perceptual onset, 60 ms entrance) sit under the warn line.
EARLY_WARN_S = 0.150
EARLY_REVIEW_S = 0.300
OVERLAP_REVIEW_S = 0.100
EARLY_EXIT_S = 0.100
# Cap-height floors in real pixels, not \\fs. Uncalibrated: small caps warn,
# only a clearly unreadable cap is a review.
CAP_WARN_PX = 14.0
CAP_REVIEW_PX = 8.0
SAFE_INSET = 0.04

_DRAWING = re.compile(r"\\p[1-9]")
_FS = re.compile(r"\\fs(\d+(?:\.\d+)?)")
_FN = re.compile(r"\\fn([^\\}]+)")
_POS = re.compile(r"\\pos\((-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)\)")
_MOVE = re.compile(
    r"\\move\((-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)"
)
_REVEAL = re.compile(r"\\t\((\d+),(\d+),[^)]*\\alpha&H00&")
_EXIT = re.compile(r"\\t\((\d+),(\d+),[^)]*\\alpha&HFF&")
_CLIP = re.compile(r"\\clip\(")

_FONT_INDEX: dict[str, str] | None = None


@dataclass
class Run:
    text: str
    fs: float
    font: str
    tags: str


@dataclass
class Event:
    layer: int
    start: float | None
    end: float | None
    text: str
    raw: str
    tokens: list[str] = field(default_factory=list)
    runs: list[Run] = field(default_factory=list)
    positions: list[tuple[float, float]] = field(default_factory=list)
    break_count: int = 1
    clipped: bool = False
    segment: int | None = None
    # (token, appear, disappear, exit_at or None) — one row per word in the event
    words: list[tuple[str, float, float, float | None]] = field(default_factory=list)


@dataclass
class LineClock:
    index: int
    start: float
    end: float
    display: str
    tokens: list[str]
    timings: list[dict]
    source: str  # aligned | synthesized | empty
    places_words: bool


def _norm_token(tok: str) -> str:
    text = unicodedata.normalize("NFC", tok or "").lower()
    return "".join(ch for ch in text if ch.isalnum())


def _font_index(extra: list[str] | None = None) -> dict[str, str]:
    global _FONT_INDEX
    if _FONT_INDEX is None:
        built: dict[str, str] = {}
        fonts_dir = looks._FONTS_DIR
        try:
            names = os.listdir(fonts_dir)
        except OSError:
            names = []
        for name in names:
            if not name.lower().endswith((".ttf", ".otf")):
                continue
            path = os.path.join(fonts_dir, name)
            _remember_font(built, path)
        _FONT_INDEX = built
    index = dict(_FONT_INDEX)
    for path in extra or []:
        if path:
            _remember_font(index, path)
    return index


def _remember_font(index: dict[str, str], path: str) -> None:
    if not path or not os.path.exists(path):
        return
    try:
        family, _bold = ass_render.font_family(path)
    except Exception:
        family = ""
    if family:
        index.setdefault(family.strip().lower(), path)
    stem = os.path.splitext(os.path.basename(path))[0].lower().replace("-", " ")
    index.setdefault(stem, path)


def _resolve_font(index: dict[str, str], name: str, fallback: str) -> str:
    folded = (name or "").strip().lower()
    if folded and folded in index:
        return index[folded]
    head = folded.split(",")[0].strip()
    if head and head in index:
        return index[head]
    return fallback


def _display_text(seg: dict, look: looks.Look | None, case_fn) -> str:
    raw = seg.get("text") or ""
    if look is not None and look.force_case == "original":
        fn = None
    elif look is not None and look.force_case == "lower":
        fn = str.lower
    else:
        fn = case_fn
    return ass_render._clean_display_text(raw, fn)


def _places_words(look: looks.Look | None, animation: str) -> bool:
    if animation in ("karaoke", "word_reveal"):
        return True
    if look is None:
        return False
    if look.layout in looks.WORD_TIMED_LAYOUTS:
        return True
    if look.motion in looks.WORD_MOTIONS:
        return True
    return False


def _phrase_ahead(look: looks.Look | None, animation: str) -> bool:
    """Karaoke paints the whole phrase in the unsung colour before the fill.
    word_reveal and word-timed looks do not: each word has its own onset."""
    if animation == "word_reveal":
        return False
    if animation == "karaoke":
        return True
    if look is not None and _places_words(look, animation) and animation != "karaoke":
        return False
    return looks.shows_phrase_ahead(look) or animation not in ("karaoke", "word_reveal")


def _parse_style(ass_text: str) -> dict:
    info = {"width": 1920, "height": 1080, "font": "Montserrat", "fs": 80.0,
            "margin_l": 20.0, "margin_r": 20.0, "bold": False}
    for line in ass_text.splitlines():
        if line.startswith("PlayResX:"):
            info["width"] = int(float(line.split(":", 1)[1].strip() or 1920))
        elif line.startswith("PlayResY:"):
            info["height"] = int(float(line.split(":", 1)[1].strip() or 1080))
        elif line.startswith("Style:"):
            parts = line.split(",", 22)
            # Style: Name, Fontname, Fontsize, ... Bold is field 8 (index 7)
            if len(parts) >= 3:
                info["font"] = parts[1].strip()
                try:
                    info["fs"] = float(parts[2])
                except ValueError:
                    pass
            if len(parts) >= 8:
                info["bold"] = parts[7].strip() in ("-1", "1")
            if len(parts) >= 21:
                try:
                    info["margin_l"] = float(parts[19])
                    info["margin_r"] = float(parts[20])
                except ValueError:
                    pass
    return info


def _runs(text: str, default_fs: float, default_font: str) -> list[Run]:
    fs = default_fs
    font = default_font
    out: list[Run] = []
    parts = re.split(r"(\{[^{}]*\})", text)
    pending = ""
    for part in parts:
        if part.startswith("{") and part.endswith("}"):
            tags = part[1:-1]
            pending += tags
            found_fs = _FS.search(tags)
            if found_fs:
                fs = float(found_fs.group(1))
            found_fn = _FN.search(tags)
            if found_fn:
                font = found_fn.group(1).strip()
            continue
        if part:
            out.append(Run(part, fs, font, pending))
            pending = ""
    return out


def _plain_tokens(text: str) -> list[str]:
    plain = text.replace("\\N", " ").replace("\\n", " ").replace("\\h", " ")
    return [tok for tok in plain.split() if tok]


def _break_count(text: str) -> int:
    return text.count("\\N") + text.count("\\n") + 1


def _positions(tags: str) -> list[tuple[float, float]]:
    found = [(float(x), float(y)) for x, y in _POS.findall(tags)]
    for x1, y1, x2, y2 in _MOVE.findall(tags):
        found.append((float(x1), float(y1)))
        found.append((float(x2), float(y2)))
    return found


def _word_times(tags: str, start: float, end: float) -> tuple[float, float, float | None]:
    """Visible onset, disappearance, and the moment an exit fade begins."""
    reveal = _REVEAL.search(tags)
    appear = start + (int(reveal.group(1)) / 1000.0 if reveal else 0.0)
    exits = list(_EXIT.finditer(tags))
    exit_at = None
    disappear = end
    if exits:
        ex0 = int(exits[-1].group(1))
        exit_at = start + ex0 / 1000.0
        if ex0 > 0:
            disappear = min(end, exit_at)
    return appear, disappear, exit_at


def parse_lyric_events(ass_text: str, style: dict) -> tuple[list[Event], list[dict]]:
    """Lyric dialogue events, plus any event whose clock itself is invalid.

    Drawings (scrims, strokes, cards) are not lyric text. A lyric event with
    a missing or reversed clock is returned in the second list so it can be
    a finding instead of a silent skip.
    """
    lyrics: list[Event] = []
    invalid: list[dict] = []
    for raw_line in ass_text.splitlines():
        if not raw_line.startswith("Dialogue:"):
            continue
        parts = raw_line.split(",", 9)
        if len(parts) < 10:
            invalid.append({"reason": "unreadable_event", "raw": raw_line[:180]})
            continue
        try:
            layer = int(parts[0].split(":", 1)[1].strip())
        except ValueError:
            invalid.append({"reason": "unreadable_event", "raw": raw_line[:180]})
            continue
        start = _parse_time(parts[1])
        end = _parse_time(parts[2])
        text = parts[9]
        if start is None or end is None:
            invalid.append({"reason": "unreadable_event", "layer": layer, "raw": raw_line[:180]})
            continue
        if end < start:
            invalid.append({"reason": "negative_duration", "layer": layer,
                            "start": start, "end": end})
            continue
        if end == start:
            invalid.append({"reason": "zero_duration", "layer": layer,
                            "start": start, "end": end})
            continue
        if _DRAWING.search(text) or layer >= 5:
            # Strokes, scrims, letterbox and the title card are not lyrics.
            continue
        runs = _runs(text, float(style["fs"]), str(style["font"]))
        tokens: list[str] = []
        words: list[tuple[str, float, float, float | None]] = []
        positions: list[tuple[float, float]] = []
        clipped = False
        for run in runs:
            positions.extend(_positions(run.tags))
            if _CLIP.search(run.tags):
                clipped = True
            run_tokens = _plain_tokens(run.text)
            appear, disappear, exit_at = _word_times(run.tags, start, end)
            for tok in run_tokens:
                tokens.append(tok)
                words.append((tok, appear, disappear, exit_at))
        if not tokens:
            continue
        lyrics.append(Event(
            layer=layer, start=start, end=end, text=text, raw=raw_line,
            tokens=tokens, runs=runs, positions=positions,
            break_count=_break_count(text), clipped=clipped, words=words,
        ))
    return lyrics, invalid


def _parse_time(ts: str) -> float | None:
    try:
        h, m, s = ts.strip().split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    except (ValueError, IndexError):
        return None


def _assign_segments(events: list[Event], clocks: list[LineClock]) -> None:
    for event in events:
        ev = [_norm_token(t) for t in event.tokens if _norm_token(t)]
        if not ev or event.start is None:
            continue
        best: int | None = None
        best_score = 0.0
        for clock in clocks:
            seg = [_norm_token(t) for t in clock.tokens if _norm_token(t)]
            if not seg:
                continue
            overlap = len(set(ev) & set(seg))
            if overlap <= 0:
                continue
            score = overlap + (0.5 if clock.start - 0.25 <= event.start <= clock.end + 0.25 else 0.0)
            if score > best_score:
                best_score = score
                best = clock.index
        event.segment = best


def _clocks(segments: list[dict], look, case_fn, animation: str) -> list[LineClock]:
    out: list[LineClock] = []
    places = _places_words(look, animation)
    for i, seg in enumerate(segments or []):
        try:
            start = float(seg.get("start", 0.0))
            end = float(seg.get("end", 0.0))
        except (TypeError, ValueError):
            continue
        display = _display_text(seg, look, case_fn)
        if not display or end <= start:
            continue
        timings, source = ass_render.word_timings_with_source(
            display, start, end, seg.get("words"),
        )
        out.append(LineClock(
            index=len(out), start=start, end=end, display=display,
            tokens=display.split(), timings=timings, source=source,
            places_words=places,
        ))
    return out


def _ms(seconds: float | None) -> int | None:
    if seconds is None:
        return None
    return int(round(seconds * 1000))


def _early_state(delta_s: float) -> str | None:
    if delta_s > EARLY_REVIEW_S:
        return "REVIEW"
    if delta_s > EARLY_WARN_S:
        return "WARN"
    return None


def _base(ctx: dict, digest: str) -> dict:
    return {
        "job_id": ctx.get("job_id") or "",
        "delivery_id": ctx.get("delivery_id"),
        "asset_hash_value": digest,
    }


def _kill(code: str, version: str, category: str, ctx: dict, digest: str) -> dict:
    return qg.finding(
        category=category, reason_code="kill_switch", state="NOT_EVALUATED",
        detector_version=version, evidence={"detector": code},
        recommended_action="none", **_base(ctx, digest),
    )


def _detector_error(version: str, category: str, ctx: dict, digest: str) -> dict:
    return qg.finding(
        category=category, reason_code="detector_error", state="ERROR",
        detector_version=version,
        evidence={"error_type": "exception"},
        recommended_action="rerun visual preflight",
        **_base(ctx, digest),
    )


def _saturation(hex_color: str) -> float | None:
    text = (hex_color or "").strip()
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", text):
        return None
    r = int(text[1:3], 16) / 255.0
    g = int(text[3:5], 16) / 255.0
    b = int(text[5:7], 16) / 255.0
    peak = max(r, g, b)
    if peak <= 0:
        return 0.0
    return (peak - min(r, g, b)) / peak


# An entrance event ends where its exit event begins. That join, and a
# centisecond of ASS rounding, is still one occurrence. A later repeat of
# the same word is not.
_SAME_OCCURRENCE_GAP_S = 0.02


def _visible_occurrences(events: list[Event]) -> dict[str, list[dict]]:
    """One visibility span per sung occurrence of a token.

    Entrance and exit events of the same occurrence merge. A second copy in
    the same event, or a later repeat, stays its own occurrence, in onset
    order. Matching by text alone would glue "no" at 1 s to "no" at 3 s and
    call the second one two seconds early.
    """
    spans_by_key: dict[str, list[tuple]] = {}
    for event_i, event in enumerate(events):
        if event.start is None or event.end is None:
            continue
        seen_here: dict[str, int] = {}
        for tok, appear, disappear, exit_at in event.words:
            key = _norm_token(tok)
            if not key:
                continue
            seen_here[key] = seen_here.get(key, 0) + 1
            spans_by_key.setdefault(key, []).append(
                (appear, disappear, exit_at, event_i, seen_here[key])
            )
    grouped: dict[str, list[dict]] = {}
    for key, spans in spans_by_key.items():
        spans.sort(key=lambda item: (item[0], item[3], item[4]))
        groups: list[dict] = []
        for appear, disappear, exit_at, event_i, _ord in spans:
            placed = False
            for group in groups:
                if event_i in group["events"]:
                    continue
                overlaps = any(
                    appear < end - _SAME_OCCURRENCE_GAP_S
                    and start < disappear - _SAME_OCCURRENCE_GAP_S
                    for start, end in group["intervals"]
                )
                if overlaps:
                    continue
                continues = (
                    appear <= group["disappear"] + _SAME_OCCURRENCE_GAP_S
                    and disappear >= group["appear"] - _SAME_OCCURRENCE_GAP_S
                )
                if not continues:
                    continue
                group["appear"] = min(group["appear"], appear)
                group["disappear"] = max(group["disappear"], disappear)
                if exit_at is not None:
                    prev = group["exit_at"]
                    group["exit_at"] = exit_at if prev is None else min(prev, exit_at)
                group["events"].add(event_i)
                group["intervals"].append((appear, disappear))
                placed = True
                break
            if placed:
                continue
            groups.append({
                "appear": appear,
                "disappear": disappear,
                "exit_at": exit_at,
                "events": {event_i},
                "intervals": [(appear, disappear)],
            })
        groups.sort(key=lambda group: (group["appear"], group["disappear"]))
        grouped[key] = groups
    return grouped


def _b_ass(events, invalid, clocks, look, animation, ctx, digest) -> list[dict]:
    version = "B-ASS@1"
    if not qg.detector_enabled("B_ASS"):
        return [_kill("B_ASS", version, "ass_timing", ctx, digest)]
    findings: list[dict] = []
    base = _base(ctx, digest)
    phrase = _phrase_ahead(look, animation)
    for item in invalid:
        reason = item["reason"]
        state = "ERROR" if reason == "unreadable_event" else "REVIEW"
        findings.append(qg.finding(
            category="ass_timing", reason_code=reason, state=state,
            detector_version=version,
            evidence={k: v for k, v in item.items() if k != "raw"},
            start_ms=_ms(item.get("start")), end_ms=_ms(item.get("end")),
            recommended_action="drop the event; a lyric needs a positive duration",
            **base,
        ))
    for clock in clocks:
        if clock.places_words and clock.source == "synthesized":
            findings.append(qg.finding(
                category="word_timing", reason_code="synthetic_word_timings",
                state="WARN", detector_version=version,
                evidence={
                    "display_tokens": clock.tokens[:12],
                    "source": "synthesized",
                    "affects_placement": True,
                },
                start_ms=_ms(clock.start), end_ms=_ms(clock.end),
                recommended_action="re-align this line; the render invented word timings",
                **base,
            ))
        elif clock.places_words and clock.source == "empty":
            findings.append(qg.finding(
                category="word_timing", reason_code="word_timings_unusable",
                state="REVIEW", detector_version=version,
                evidence={"display_tokens": clock.tokens[:12], "source": "empty"},
                start_ms=_ms(clock.start), end_ms=_ms(clock.end),
                recommended_action="re-align this line; its word clock was rejected",
                **base,
            ))
        elif clock.source == "synthesized":
            findings.append(qg.finding(
                category="word_timing", reason_code="word_timing_source",
                state="PASS", detector_version=version,
                evidence={
                    "source": "synthesized",
                    "affects_placement": False,
                    "phrase_ahead": True,
                },
                start_ms=_ms(clock.start), end_ms=_ms(clock.end),
                recommended_action="none",
                **base,
            ))
        owned = [e for e in events if e.segment == clock.index and e.start is not None and e.end is not None]
        if not owned:
            if clock.places_words and clock.tokens:
                findings.append(qg.finding(
                    category="ass_timing", reason_code="word_not_visible",
                    state="REVIEW", detector_version=version,
                    evidence={"display_tokens": clock.tokens[:12]},
                    start_ms=_ms(clock.start), end_ms=_ms(clock.end),
                    recommended_action="show the line at its approved time",
                    **base,
                ))
            continue
        if phrase:
            appear = min(e.start for e in owned)
            disappear = max(e.end for e in owned)
            delta = clock.start - appear
            state = _early_state(delta)
            if state:
                findings.append(qg.finding(
                    category="ass_timing", reason_code="early_line_onset",
                    state=state, detector_version=version,
                    evidence={
                        "phrase_ahead": True,
                        "early_ms": int(round(delta * 1000)),
                        "display_tokens": clock.tokens[:12],
                    },
                    start_ms=_ms(appear), end_ms=_ms(clock.start),
                    recommended_action="move the line event back to its approved start",
                    **base,
                ))
            if clock.end - disappear > EARLY_EXIT_S:
                findings.append(qg.finding(
                    category="ass_timing", reason_code="early_disappearance",
                    state="REVIEW", detector_version=version,
                    evidence={
                        "phrase_ahead": True,
                        "early_ms": int(round((clock.end - disappear) * 1000)),
                    },
                    start_ms=_ms(disappear), end_ms=_ms(clock.end),
                    recommended_action="hold the line until its approved end",
                    **base,
                ))
            continue
        seen_by_key = _visible_occurrences(owned)
        approved_by_key: dict[str, list[dict]] = {}
        for timing in clock.timings:
            timing_key = _norm_token(str(timing.get("word", "")))
            if timing_key:
                approved_by_key.setdefault(timing_key, []).append(timing)
        cursor: dict[str, int] = {}
        for token in clock.tokens:
            key = _norm_token(token)
            if not key:
                continue
            nth = cursor.get(key, 0)
            cursor[key] = nth + 1
            approved_list = approved_by_key.get(key, [])
            seen_list = seen_by_key.get(key, [])
            approved = approved_list[nth] if nth < len(approved_list) else None
            seen = seen_list[nth] if nth < len(seen_list) else None
            if approved is None or seen is None:
                if clock.places_words and key:
                    findings.append(qg.finding(
                        category="ass_timing", reason_code="word_not_visible",
                        state="REVIEW", detector_version=version,
                        evidence={"display_tokens": [token]},
                        start_ms=_ms(clock.start), end_ms=_ms(clock.end),
                        recommended_action="show the word at its sung onset, or drop it from the line",
                        **base,
                    ))
                continue
            delta = float(approved["start"]) - seen["appear"]
            state = _early_state(delta)
            if state:
                findings.append(qg.finding(
                    category="ass_timing", reason_code="early_word_onset",
                    state=state, detector_version=version,
                    evidence={
                        "phrase_ahead": False,
                        "early_ms": int(round(delta * 1000)),
                        "display_tokens": [token],
                    },
                    start_ms=_ms(seen["appear"]), end_ms=_ms(approved["start"]),
                    recommended_action="keep the word at its sung onset; shrink the exit instead",
                    **base,
                ))
            vocal_end = float(approved["end"])
            if vocal_end - seen["disappear"] > EARLY_EXIT_S:
                findings.append(qg.finding(
                    category="ass_timing", reason_code="early_disappearance",
                    state="REVIEW", detector_version=version,
                    evidence={
                        "display_tokens": [token],
                        "early_ms": int(round((vocal_end - seen["disappear"]) * 1000)),
                    },
                    start_ms=_ms(seen["disappear"]), end_ms=_ms(vocal_end),
                    recommended_action="hold the word until the vocal ends",
                    **base,
                ))
            exit_at = seen["exit_at"]
            if exit_at is not None and float(approved["start"]) - exit_at > EARLY_EXIT_S:
                findings.append(qg.finding(
                    category="ass_timing", reason_code="exit_before_vocal",
                    state="REVIEW", detector_version=version,
                    evidence={
                        "display_tokens": [token],
                        "early_ms": int(round((float(approved["start"]) - exit_at) * 1000)),
                    },
                    start_ms=_ms(exit_at), end_ms=_ms(approved["start"]),
                    recommended_action="start the exit after the word is sung",
                    **base,
                ))
    if look is not None and look.layout == "chat":
        findings.append(qg.finding(
            category="ass_timing", reason_code="intentional_overlap",
            state="PASS", detector_version=version,
            evidence={"layout": "chat"},
            recommended_action="none", **base,
        ))
    else:
        spans = []
        for clock in clocks:
            owned = [e for e in events if e.segment == clock.index and e.start is not None and e.end is not None]
            if not owned:
                continue
            spans.append((clock.index, min(e.start for e in owned), max(e.end for e in owned)))
        for i, (ia, a0, a1) in enumerate(spans):
            for ib, b0, b1 in spans[i + 1:]:
                overlap = min(a1, b1) - max(a0, b0)
                if overlap > OVERLAP_REVIEW_S:
                    findings.append(qg.finding(
                        category="ass_timing", reason_code="visual_overlap",
                        state="REVIEW", detector_version=version,
                        evidence={
                            "overlap_ms": int(round(overlap * 1000)),
                            "lines": [ia, ib],
                        },
                        start_ms=_ms(max(a0, b0)), end_ms=_ms(min(a1, b1)),
                        recommended_action="end the earlier line when the next one starts",
                        **base,
                    ))
    if not any(f["state"] in ("WARN", "REVIEW", "ERROR") and f["category"] == "ass_timing"
               for f in findings):
        findings.append(qg.finding(
            category="ass_timing", reason_code="ass_timing_ok", state="PASS",
            detector_version=version,
            evidence={"lines": len(clocks), "phrase_ahead": phrase},
            recommended_action="none", **base,
        ))
    return findings


def _max_simultaneous(events: list[Event]) -> int:
    points: list[tuple[float, int]] = []
    for event in events:
        if event.start is None or event.end is None or not event.tokens:
            continue
        points.append((event.start, len(event.tokens)))
        points.append((event.end, -len(event.tokens)))
    # Endings first at the same timestamp. An exit that starts when the
    # entrance ends is one word, not two, and a following word is not yet
    # on screen.
    points.sort(key=lambda item: (item[0], 0 if item[1] < 0 else 1))
    current = best = 0
    for _t, delta in points:
        current += delta
        if current > best:
            best = current
    return best


def _b_cap(events, clocks, style, index, fallback_font, ctx, digest) -> list[dict]:
    version = "B-CAP@1"
    if not qg.detector_enabled("B_CAP"):
        return [_kill("B_CAP", version, "cap_height", ctx, digest)]
    base = _base(ctx, digest)
    findings: list[dict] = []
    width = int(style["width"])
    height = int(style["height"])
    inset_x = width * SAFE_INSET
    inset_y = height * SAFE_INSET
    saw_position = False
    offscreen = False
    near_edge = False
    clipped = False
    measured = 0
    unresolved = 0
    measured_rows: list[dict] = []
    for clock in clocks:
        words_out = []
        worst = "PASS"
        for event in events:
            if event.segment != clock.index:
                continue
            if event.clipped:
                clipped = True
            for x, y in event.positions:
                saw_position = True
                if x < -1 or y < -1 or x > width + 1 or y > height + 1:
                    offscreen = True
                elif x < inset_x or y < inset_y or x > width - inset_x or y > height - inset_y:
                    near_edge = True
            line_fs = [run.fs for run in event.runs if _plain_tokens(run.text)]
            peak = max(line_fs) if line_fs else 0.0
            for run in event.runs:
                tokens = _plain_tokens(run.text)
                if not tokens:
                    continue
                path = _resolve_font(index, run.font, fallback_font)
                cap = None
                if path and os.path.exists(path):
                    try:
                        cap = looks.cap_per_fs(path) * run.fs
                    except Exception:
                        cap = None
                role = "secondary" if peak and run.fs < peak - 0.5 else "primary"
                for tok in tokens:
                    row = {"text": tok, "fs": run.fs, "role": role, "cap_px": None}
                    if cap is None:
                        unresolved += 1
                        row["state"] = "NOT_EVALUATED"
                        if worst == "PASS":
                            worst = "NOT_EVALUATED"
                    else:
                        measured += 1
                        row["cap_px"] = round(cap, 2)
                        if cap < CAP_REVIEW_PX:
                            row["state"] = "REVIEW"
                            worst = "REVIEW"
                        elif cap < CAP_WARN_PX:
                            row["state"] = "WARN"
                            if worst != "REVIEW":
                                worst = "WARN"
                        else:
                            row["state"] = "PASS"
                    words_out.append(row)
                    measured_rows.append(row)
        if not words_out:
            continue
        if worst != "PASS":
            caps = [w["cap_px"] for w in words_out if isinstance(w.get("cap_px"), (int, float))]
            findings.append(qg.finding(
                category="cap_height",
                reason_code="cap_height_below_floor" if worst == "REVIEW" else (
                    "cap_height_small" if worst == "WARN" else "cap_height_unmeasured"
                ),
                state=worst, detector_version=version,
                evidence={
                    "words": words_out[:24],
                    "min_cap_px": min(caps) if caps else None,
                    "min_secondary_cap_px": min(
                        (w["cap_px"] for w in words_out
                         if w["role"] == "secondary" and isinstance(w.get("cap_px"), (int, float))),
                        default=None,
                    ),
                },
                start_ms=_ms(clock.start), end_ms=_ms(clock.end),
                recommended_action="raise the small words; the floor is cap-height in px, not \\fs",
                **base,
            ))
    simultaneous = _max_simultaneous([e for e in events if e.segment is not None])
    findings.append(qg.finding(
        category="cap_height", reason_code="visible_word_count",
        state="PASS" if simultaneous or not clocks else "REVIEW",
        detector_version=version,
        evidence={
            "simultaneous_words": simultaneous,
            "measured_words": measured,
            "unresolved_words": unresolved,
            "min_cap_px": min(
                (row["cap_px"] for row in measured_rows if isinstance(row.get("cap_px"), (int, float))),
                default=None,
            ),
            "words": measured_rows[:24],
        },
        recommended_action="none" if simultaneous or not clocks else "the approved lines produced no visible words",
        **base,
    ))
    if not saw_position:
        safe_state, safe_reason = "NOT_EVALUATED", "no_position_tags"
    elif offscreen:
        safe_state, safe_reason = "REVIEW", "offscreen"
    elif near_edge or clipped:
        safe_state, safe_reason = "WARN", "near_safe_edge" if not clipped else "text_clipped"
    else:
        safe_state, safe_reason = "PASS", "inside_safe_area"
    findings.append(qg.finding(
        category="safe_area", reason_code=safe_reason, state=safe_state,
        detector_version=version,
        evidence={"width": width, "height": height, "inset": SAFE_INSET, "clipped": clipped},
        recommended_action="none" if safe_state in ("PASS", "NOT_EVALUATED")
        else "move the word inside the frame",
        **base,
    ))
    return findings


def _b_lb(events, clocks, ctx, digest) -> list[dict]:
    version = "B-LB@1"
    if not qg.detector_enabled("B_LB"):
        return [_kill("B_LB", version, "line_break", ctx, digest)]
    base = _base(ctx, digest)
    findings: list[dict] = []
    for clock in clocks:
        counts = []
        for event in events:
            if event.segment != clock.index:
                continue
            substantial = len(event.tokens) >= 2 or event.break_count > 1
            if substantial:
                counts.append(event.break_count)
        if len(set(counts)) > 1:
            findings.append(qg.finding(
                category="line_break", reason_code="line_break_reflow",
                state="REVIEW", detector_version=version,
                evidence={
                    "break_counts": counts,
                    "display_tokens": clock.tokens[:12],
                },
                start_ms=_ms(clock.start), end_ms=_ms(clock.end),
                recommended_action="keep the same line breaks for the whole appearance",
                **base,
            ))
    if not findings:
        findings.append(qg.finding(
            category="line_break", reason_code="line_break_stable", state="PASS",
            detector_version=version, evidence={"lines": len(clocks)},
            recommended_action="none", **base,
        ))
    return findings


def _b_prof(look, events, clocks, profile: AestheticProfile | None, ctx, digest) -> list[dict]:
    version = "B-PROF@1"
    if not qg.detector_enabled("B_PROF"):
        return [_kill("B_PROF", version, "aesthetic_profile", ctx, digest)]
    base = _base(ctx, digest)
    if profile is None:
        return [qg.finding(
            category="aesthetic_profile", reason_code="no_client_profile",
            state="NOT_EVALUATED", detector_version=version,
            evidence={}, recommended_action="none", **base,
        )]
    findings: list[dict] = []
    if look is not None and look.glow >= profile.strong_glow:
        findings.append(qg.finding(
            category="aesthetic_profile", reason_code="strong_glow",
            state="WARN", detector_version=version,
            evidence={"profile": profile.id, "glow": look.glow, "look": look.id},
            recommended_action="pick a look with a lighter halo for this client",
            **base,
        ))
    neon = False
    if look is not None:
        blob = f"{look.motion} {look.font_file} {' '.join(look.extra_fonts)}".lower()
        neon = profile.penalize_neon and ("neon" in blob or look.motion == "neon")
    if neon and look is not None:
        findings.append(qg.finding(
            category="aesthetic_profile", reason_code="neon_look",
            state="WARN", detector_version=version,
            evidence={"profile": profile.id, "look": look.id},
            recommended_action="pick a non-neon look for this client",
            **base,
        ))
    if profile.prefer_neutral_colors and look is not None:
        sat = _saturation(look.primary)
        if sat is not None and sat > profile.max_primary_saturation:
            findings.append(qg.finding(
                category="aesthetic_profile", reason_code="saturated_text",
                state="WARN", detector_version=version,
                evidence={"profile": profile.id, "primary": look.primary, "saturation": round(sat, 3)},
                recommended_action="use a neutral text colour for this client",
                **base,
            ))
    if profile.prefer_multi_word_context:
        simultaneous = _max_simultaneous([e for e in events if e.segment is not None])
        long_line = any(len(c.tokens) >= 3 for c in clocks)
        one_word = look is not None and look.motion == "one_word"
        if one_word or (long_line and simultaneous <= 1):
            findings.append(qg.finding(
                category="aesthetic_profile", reason_code="single_word_context",
                state="WARN", detector_version=version,
                evidence={"profile": profile.id, "simultaneous_words": simultaneous},
                recommended_action="show several words of the line together",
                **base,
            ))
    if profile.prefer_clean_sans and look is not None:
        if not is_clean_sans(look.font_file):
            findings.append(qg.finding(
                category="aesthetic_profile", reason_code="not_clean_sans",
                state="WARN", detector_version=version,
                evidence={"profile": profile.id, "font": look.font_file},
                recommended_action="use a clean sans for this client",
                **base,
            ))
    if profile.prefer_medium_bold and look is not None:
        files = [look.font_file, *look.extra_fonts]
        if look.key_font:
            files.append(look.key_font)
        heavy = [name for name in files if weight_outside_medium_bold(name)]
        if heavy:
            findings.append(qg.finding(
                category="aesthetic_profile", reason_code="weight_outside_preference",
                state="WARN", detector_version=version,
                evidence={"profile": profile.id, "fonts": heavy},
                recommended_action="use a medium or bold weight for this client",
                **base,
            ))
    if not findings:
        findings.append(qg.finding(
            category="aesthetic_profile", reason_code="profile_match",
            state="PASS", detector_version=version,
            evidence={"profile": profile.id},
            recommended_action="none", **base,
        ))
    return findings


def run_visual_preflight(
    ass_text: str,
    segments: list[dict] | None,
    *,
    look: looks.Look | None = None,
    width: int | None = None,
    height: int | None = None,
    font_path: str = "",
    animation: str = "none",
    case_fn=None,
    context: dict | None = None,
) -> dict:
    """Measure one ASS document. Never raises into the caller.

    A killed gate returns ``NOT_EVALUATED`` and does not pretend to pass.
    A detector that throws becomes ``ERROR`` for that detector only.
    """
    started = time.perf_counter()
    ctx = dict(context or {})
    digest = qg.asset_hash(ass_text or "")
    if not qg.gate_b_enabled():
        killed = _kill("B", "B@1", "visual_preflight", ctx, digest)
        return qg.report(
            [killed], job_id=ctx.get("job_id") or "",
            delivery_id=ctx.get("delivery_id"), asset_hash_value=digest,
            processing_time_ms=int((time.perf_counter() - started) * 1000),
        )
    try:
        style = _parse_style(ass_text or "")
        if width:
            style["width"] = int(width)
        if height:
            style["height"] = int(height)
        events, invalid = parse_lyric_events(ass_text or "", style)
        clocks = _clocks(segments or [], look, case_fn if case_fn is not None else str.upper, animation)
        _assign_segments(events, clocks)
        index = _font_index([font_path] if font_path else [])
        fallback = font_path if font_path and os.path.exists(font_path) else ""
        if not fallback and look is not None:
            fallback = looks.font_path(look)
        profile = resolve_profile(ctx)
        findings: list[dict] = []
        for fn in (
            lambda: _b_ass(events, invalid, clocks, look, animation, ctx, digest),
            lambda: _b_cap(events, clocks, style, index, fallback, ctx, digest),
            lambda: _b_lb(events, clocks, ctx, digest),
            lambda: _b_prof(look, events, clocks, profile, ctx, digest),
        ):
            try:
                findings.extend(fn())
            except Exception:
                findings.append(_detector_error("B@1", "visual_preflight", ctx, digest))
    except Exception:
        findings = [_detector_error("B@1", "visual_preflight", ctx, digest)]
    elapsed = int((time.perf_counter() - started) * 1000)
    for item in findings:
        if not item.get("processing_time_ms"):
            item["processing_time_ms"] = elapsed
    return qg.report(
        findings, job_id=ctx.get("job_id") or "",
        delivery_id=ctx.get("delivery_id"), asset_hash_value=digest,
        processing_time_ms=elapsed,
    )
