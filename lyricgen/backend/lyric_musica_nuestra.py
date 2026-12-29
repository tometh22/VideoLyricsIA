"""«Música Nuestra»: one typographic family, one variant per genre.

Built for UMG Argentina's MusicaNuestra channel (folklore, zamba, cumbia,
cuarteto) with the three faces the client approved: Montserrat, Oswald Bold
and Barlow Condensed. Every variant shares the composition — the line builds
word by word in a big centred block, the key word in the accent colour with a
painted stroke under it — and differs in face, palette, entrance and exit, so
the four read as one series and still feel like their genre.

Pure ASS composition: no filesystem writes, no audio access. Timing contract
is the one in lyric_looks: words appear at their sung onset and every exit
happens inside the line's approved window. An exit that no longer fits
shrinks or is dropped. It never pulls a word onto the screen early, and a
line never stays up past the moment the next line starts.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass

import ass_render as A
import lyric_looks as L


@dataclass(frozen=True)
class Variant:
    enter: str            # "rise" | "sway" | "pop" | "slam"
    exit: str             # "lift" | "mist" | "slide" | "punch"
    stroke: str           # "brush" | "arc"
    cap: float            # body cap height as a share of the short side
    tilt: float = 0.0     # block rotation in degrees, alternating per line
    beat: str = ""        # "" | "pulse" | "shake" (key word, needs beats)
    exit_s: float = 0.20  # longest exit (it is taken from the end of the line)


VARIANTS: dict[str, Variant] = {
    # Words climb into place like a slow strum; the block lifts away.
    "mn_folklore": Variant("rise", "lift", "brush", 0.112, exit_s=0.20),
    # Words drift in out of focus with a small sway (the pañuelo) and
    # dissolve opening up; the stroke is a thin arc.
    "mn_zamba": Variant("sway", "mist", "arc", 0.098, exit_s=0.26),
    # Words bounce in on a tilted block that kicks on the beat and slides off.
    "mn_cumbia": Variant("pop", "slide", "brush", 0.116, tilt=3.0, beat="pulse",
                         exit_s=0.18),
    # Words slam in from alternating sides (tunga-tunga) and punch through.
    "mn_cuarteto": Variant("slam", "punch", "brush", 0.098, beat="shake",
                           exit_s=0.16),
}


def _n(v: float) -> str:
    return A._fmt_num(round(float(v), 1))


def _weak_end(tok: str) -> bool:
    """A row should not end on an article, preposition or conjunction: the
    reader expects the word it introduces on the same row."""
    t = L._norm(tok)
    return bool(t) and len(t) <= 3 and t in L._STOPWORDS and not tok.rstrip().endswith((",", ".", ";", "!", "?"))


def _best_rows(widths: list[float], space: float, rows: int,
               tokens: list[str] | None = None) -> tuple[float, list[list[int]]]:
    """Split the words into `rows` consecutive rows with the narrowest
    possible widest row, avoiding rows that end on a connector. Returns
    (widest row, rows as index lists).

    Dynamic programming over (rows used, words used, weak row endings): a
    long line has far too many splits to try one by one."""
    n = len(widths)
    rows = max(1, min(rows, n))
    unit = sum(widths) / max(1, n)
    prefix = [0.0]
    for w in widths:
        prefix.append(prefix[-1] + w)

    def row_width(a: int, b: int) -> float:
        return prefix[b] - prefix[a] + space * (b - a - 1)

    weak = [bool(tokens) and _weak_end(tokens[i]) for i in range(n)]
    inf = float("inf")
    # best[r][i][k]: narrowest "widest row" using r rows for the first i
    # words with k weak endings; back[r][i][k] remembers where the row began.
    best = [[[inf] * (rows + 1) for _ in range(n + 1)] for _ in range(rows + 1)]
    back = [[[None] * (rows + 1) for _ in range(n + 1)] for _ in range(rows + 1)]
    best[0][0][0] = 0.0
    for r in range(1, rows + 1):
        for i in range(r, n - (rows - r) + 1):
            add = 1 if (i < n and weak[i - 1]) else 0
            for j in range(r - 1, i):
                w = row_width(j, i)
                for k in range(r):
                    prev = best[r - 1][j][k]
                    if prev == inf:
                        continue
                    cand = max(prev, w)
                    if cand < best[r][i][k + add]:
                        best[r][i][k + add] = cand
                        back[r][i][k + add] = (j, k)
    k_best = min(range(rows + 1), key=lambda k: best[rows][n][k] + k * unit * 1.5)
    widest = best[rows][n][k_best]
    parts: list[list[int]] = []
    i, k = n, k_best
    for r in range(rows, 0, -1):
        j, k_prev = back[r][i][k]
        parts.append(list(range(j, i)))
        i, k = j, k_prev
    return widest, parts[::-1]


def stroke_points(w: float, h: float, kind: str, seed: int = 0) -> list[list[tuple[float, float]]]:
    """Polygons of a painted stroke `w` wide and about `h` thick, origin at
    its left end on the centre line. "brush" is a dry-brush sweep with a
    frayed tail; "arc" a thin tapered curve. Shared by the video (ASS
    drawing) and the thumbnail (Pillow polygon)."""
    steps = 22
    top, bottom = [], []
    for i in range(steps + 1):
        u = i / steps
        if kind == "arc":
            centre = -h * 1.1 * math.sin(math.pi * u) - h * 0.9 * u
            thick = h * 0.42 * (0.12 + math.sin(math.pi * u) ** 0.8)
        else:
            centre = -h * 0.55 * u + h * 0.18 * math.sin(2.2 * math.pi * u + seed)
            thick = h * (0.30 + 0.70 * math.sin(math.pi * min(1.0, u * 1.25 + 0.06)) ** 0.6)
            thick *= 1.0 + 0.10 * L._jitter(i, seed + 7)
        top.append((u * w, centre - thick / 2.0))
        bottom.append((u * w, centre + thick / 2.0))
    polys = [top + bottom[::-1]]
    if kind == "brush":
        # Two dry slivers trailing off the tail.
        for k, (dy, ln) in enumerate(((-0.55, 0.16), (0.30, 0.11))):
            x0, y0 = w * (0.93 + 0.02 * k), -h * 0.55 + h * dy
            polys.append([(x0, y0), (x0 + w * ln, y0 - h * 0.16),
                          (x0 + w * ln, y0 - h * 0.02), (x0, y0 + h * 0.18)])
    return polys


def stroke_path(w: float, h: float, kind: str, seed: int = 0) -> str:
    """The stroke as an ASS drawing."""
    return " ".join(f"m {_n(p[0][0])} {_n(p[0][1])} l " + " ".join(f"{_n(x)} {_n(y)}" for x, y in p[1:])
                    for p in stroke_points(w, h, kind, seed))


class _Family:
    """Fonts, measures and colours of one resolved look."""

    def __init__(self, look: L.Look, width: int, height: int, font_scale: float):
        self.look = look
        self.v = VARIANTS.get(look.motion, VARIANTS["mn_folklore"])
        self.w, self.h = width, height
        self.short = min(width, height)
        self.sc = self.short / 1080.0
        self.portrait = height > width
        self.user = max(0.6, min(1.5, float(font_scale or 1.0))) * look.font_scale
        body_path = L.font_path(look)
        key_path = os.path.join(L._FONTS_DIR, look.key_font) if look.key_font else body_path
        self.body, self.key = L._Measure(body_path), L._Measure(key_path)
        self.body_family, self.body_bold = A.font_family(body_path)
        self.key_family, self.key_bold = A.font_family(key_path)
        # Key word sized by CAP height relative to the body, whatever the faces.
        self.key_ratio = look.key_scale * L.cap_per_fs(body_path) / L.cap_per_fs(key_path)
        self.stroke_color = look.line_colors[0] if look.line_colors else (look.accent or look.primary)
        self.halo = (f"\\bord{_n(look.outline * self.sc)}\\3c{L._c(look.outline_color)}\\3a&H58&"
                     f"\\blur{_n(max(look.glow, 0.5) * self.sc)}\\shad{_n(look.shadow * self.sc)}")

    def face(self, is_key: bool, fs: float) -> str:
        if is_key:
            return (f"\\fn{self.key_family}\\b{int(self.key_bold)}\\fs{int(round(fs))}"
                    f"\\1c{L._c(self.look.accent or self.look.primary)}")
        return (f"\\fn{self.body_family}\\b{int(self.body_bold)}\\fs{int(round(fs))}"
                f"\\1c{L._c(self.look.primary)}")

    def layout(self, tokens: list[str], key: int | None):
        """Place every word. Returns (words, block) where each word is a dict
        with x, y (\\an5 position), fs, is_key, w, row, and block has the
        extents plus the key word's underline box."""
        cap = self.short * self.v.cap * self.user
        max_w = self.w * (0.86 if self.portrait else 0.80)
        max_h = self.h * (0.56 if self.portrait else 0.60)
        # Up to `soft` rows a line keeps the design size; a longer line takes
        # more rows (up to `hard`) before it is allowed to shrink.
        soft, hard = (4, 6) if self.portrait else (3, 5)
        fs = cap / L.cap_per_fs(self.body.path)

        def widths(f: float) -> tuple[list[float], float]:
            ws = [self.key.width(t, int(f * self.key_ratio)) if i == key
                  else self.body.width(t, int(f)) for i, t in enumerate(tokens)]
            # The face's own word space, a touch wider when set in capitals.
            return ws, self.body.width(" ", int(f)) * (1.15 if self.look.force_case == "original" else 1.3)

        ws, space = widths(fs)
        floor = max(ws)       # one word alone: more rows cannot get narrower
        first = 1 if len(tokens) <= 3 else 2
        best = None           # (scale, rows)
        for r in range(first, min(hard, len(tokens)) + 1):
            widest, rows = _best_rows(ws, space, r, tokens)
            units = sum(self.look.key_scale if key in row else 1.0 for row in rows) + 0.52 * (r - 1)
            # Fill the width (big type) but never past the design ceiling.
            scale = min(1.2 if r > 1 else 1.0, max_w / max(1.0, widest), max_h / (units * cap))
            if best is None or scale > best[0] * 1.03:
                best = (scale, rows)
            if r < soft and widest > max(max_w, floor * 1.001):
                continue      # does not fit at the design size yet: try one more row
            if widest <= max(max_w, floor * 1.001) or r >= hard:
                break
        fit, rows = best
        fs *= fit
        cap *= fit
        ws, space = widths(fs)
        key_cap = cap * self.look.key_scale
        gap = cap * 0.52
        pad_key = space * 0.15 if (key is not None and self.look.key_scale > 1.1) else 0.0
        heights = [key_cap if key in r else cap for r in rows]
        total = sum(heights) + gap * (len(rows) - 1)
        cy = self.h * 0.5
        top = cy - total / 2.0
        words, underline = [], None
        left_edge, right_edge = self.w, 0.0
        for r_i, row in enumerate(rows):
            row_w = sum(ws[i] for i in row) + space * (len(row) - 1)
            if key in row:
                row_w += pad_key * ((key != row[0]) + (key != row[-1]))
            x = self.w / 2.0 - row_w / 2.0
            left_edge, right_edge = min(left_edge, x), max(right_edge, x + row_w)
            baseline = top + heights[r_i]
            for i in row:
                is_key = i == key
                if is_key and i != row[0]:
                    x += pad_key
                f = fs * self.key_ratio if is_key else fs
                c = key_cap if is_key else cap
                m = self.key if is_key else self.body
                # Whole pixels: every \\pos / \\move of a word shares them, and
                # lyric_looks._clamp_times only fits the \\move windows it parses.
                words.append({"i": i, "x": int(round(x + ws[i] / 2.0)),
                              "y": int(L._cap_center(m.path, f, baseline - c / 2.0)),
                              "fs": f, "is_key": is_key, "w": ws[i], "row": r_i})
                if is_key:
                    underline = (x, baseline + cap * 0.30, ws[i])
                x += ws[i] + space + (pad_key if is_key else 0.0)
            top = baseline + gap
        block = {"cx": self.w / 2.0, "cy": cy, "cap": cap, "left": left_edge,
                 "right": right_edge, "top": cy - total / 2.0, "bottom": cy + total / 2.0,
                 "underline": underline, "rows": len(rows)}
        return sorted(words, key=lambda d: d["i"]), block


# A word has to READ at the moment it is sung: every entrance is opaque
# within ENTER_OPAQUE_MS and only settles after that, and its event starts
# ENTER_LEAD_S early so the settle does not eat into the sung onset.
ENTER_OPAQUE_MS = 70
ENTER_LEAD_S = 0.06


def _enter(fam: _Family, wd: dict, n: int, org: str) -> tuple[str, int]:
    """(tags, settle ms) for a word entering at the start of its event."""
    v, x, y = fam.v, wd["x"], wd["y"]
    cap = int(round(wd["fs"] * 0.5))
    blur_rest = _n(max(fam.look.glow, 0.5) * fam.sc)
    op = ENTER_OPAQUE_MS
    if v.enter == "rise":
        d = int(round(cap * 0.6))
        return (f"\\move({_n(x)},{_n(y + d)},{_n(x)},{_n(y)},0,180){org}\\alpha&HFF&\\fscy116"
                f"\\t(0,{op},\\alpha&H00&)\\t(0,180,0.5,\\fscy100)"), 180
    if v.enter == "sway":
        d = int(round(cap * 0.5))
        frz = 4 if wd["i"] % 2 == 0 else -4
        return (f"\\move({_n(x + d)},{_n(y + d // 4)},{_n(x)},{_n(y)},0,260){org}"
                f"\\alpha&HFF&\\blur{_n(8 * fam.sc)}\\frz{frz}"
                f"\\t(0,{op},\\alpha&H00&)\\t(0,160,\\blur{blur_rest})\\t(0,260,0.6,\\frz0)"), 260
    if v.enter == "pop":
        return (f"\\pos({_n(x)},{_n(y)}){org}\\fscx60\\fscy60\\alpha&HFF&"
                f"\\t(0,{op},0.6,\\fscx112\\fscy112\\alpha&H00&)\\t({op},150,\\fscx100\\fscy100)"), 150
    side = -1 if (wd["i"] + n) % 2 == 0 else 1
    d = int(round(fam.w * 0.12)) * side
    return (f"\\move({_n(x + d)},{_n(y)},{_n(x)},{_n(y)},0,100){org}\\alpha&H60&"
            f"\\blur{_n(10 * fam.sc)}\\fscx128"
            f"\\t(0,{op},\\alpha&H00&)\\t(0,100,\\blur{blur_rest}\\fscx100)"), 100


def _exit(fam: _Family, wd: dict, n: int, block: dict, org: str, ex_ms: int) -> str:
    v, x, y = fam.v, wd["x"], wd["y"]
    if v.exit == "lift":
        d = int(round(block["cap"] * 0.9))
        return (f"\\move({_n(x)},{_n(y)},{_n(x)},{_n(y - d)},0,{ex_ms}){org}"
                f"\\t(0,{ex_ms},1.4,\\alpha&HFF&)")
    if v.exit == "mist":
        k = 1.06
        return (f"\\move({_n(x)},{_n(y)},{int(round(block['cx'] + (x - block['cx']) * k))},{_n(y)},0,{ex_ms}){org}"
                f"\\t(0,{ex_ms},0.8,\\blur{_n(16 * fam.sc)}\\alpha&HFF&)")
    if v.exit == "slide":
        d = int(round(fam.w * 0.22)) * (1 if n % 2 == 0 else -1)
        return (f"\\move({_n(x)},{_n(y)},{_n(x + d)},{_n(y)},0,{ex_ms}){org}"
                f"\\t(0,{ex_ms},1.6,\\alpha&HFF&\\blur{_n(10 * fam.sc)})")
    k = 1.38
    return (f"\\move({_n(x)},{_n(y)},{int(round(block['cx'] + (x - block['cx']) * k))},"
            f"{int(round(block['cy'] + (y - block['cy']) * k))},0,{ex_ms}){org}"
            f"\\t(0,{ex_ms},0.7,\\fscx{int(k * 100)}\\fscy{int(k * 100)}"
            f"\\blur{_n(12 * fam.sc)}\\alpha&HFF&)")


def _stroke_events(fam: _Family, block: dict, org: str, t_on: float, exit_at: float,
                   end: float, seed: int, layer: int = 1) -> list[str]:
    if not block["underline"]:
        return []
    x0, y0, w = block["underline"]
    h = block["cap"] * (0.26 if fam.v.stroke == "brush" else 0.18)
    x0 -= w * 0.03
    w *= 1.06
    path = stroke_path(w, h, fam.v.stroke, seed)
    base = (f"\\an7\\pos({_n(x0)},{_n(y0)}){org}\\bord0\\shad{_n(2 * fam.sc)}\\4a&H90&"
            f"\\1c{L._c(fam.stroke_color)}")
    pad = h * 3.5
    draw = 200 if fam.v.stroke == "brush" else 300
    clip0 = f"\\clip({_n(x0 - pad)},{_n(y0 - pad)},{_n(x0 - pad + 1)},{_n(y0 + pad)})"
    clip1 = f"\\clip({_n(x0 - pad)},{_n(y0 - pad)},{_n(x0 + w * 1.25 + pad)},{_n(y0 + pad)})"
    ex = max(1, int(round((end - exit_at) * 1000)))
    return [
        L._dialogue(layer, t_on, exit_at,
                    "{" + base + clip0 + f"\\t(0,{draw},0.7,{clip1})\\p1" + "}" + path + "{\\p0}"),
        L._dialogue(layer, exit_at, end,
                    "{" + base + f"\\t(0,{max(1, ex * 2 // 3)},\\alpha&HFF&)\\p1" + "}" + path + "{\\p0}"),
    ]


def _line_events(fam: _Family, n: int, tokens: list[str], timings: list[dict],
                 start: float, end: float, beats: list[float]) -> list[str]:
    v = fam.v
    key = L.pick_keyword(tokens)
    words, block = fam.layout(tokens, key)
    onsets = L._word_onsets(timings, start, end)
    ex_s = min(v.exit_s, max(0.10, (end - start) * 0.15), (end - start) * 0.5)
    designed_exit = end - ex_s
    tilt = v.tilt * (1 if n % 2 == 0 else -1)
    org = (f"\\org({_n(block['cx'])},{_n(block['cy'])})\\frz{_n(tilt)}" if tilt else "")
    # No word shows before its line's window (the look contract): the first
    # word cannot lead, so it relies on being opaque within ENTER_OPAQUE_MS.
    # The designed lead is ENTER_LEAD_S and nothing more. A late word keeps
    # its sung onset; the exit shrinks to the time that is left.
    appearance: dict[int, float] = {}
    last_on = start
    for wd in words:
        i = wd["i"]
        sung = float(timings[i]["start"])
        # Sung at or after the visual end: the next line already owns the
        # screen (or the window is over). Showing it would mean starting it
        # early. Leave it out.
        if sung >= end - 1e-4:
            continue
        on = max(start, last_on, onsets[i] - ENTER_LEAD_S)
        if on >= end - 1e-4:
            continue
        appearance[i] = on
        last_on = on
    if not appearance:
        return []
    latest_sung = max(float(timings[i]["start"]) for i in appearance)
    latest_on = max(appearance.values())
    exit_at = min(end, max(designed_exit, latest_sung, latest_on))
    # A few milliseconds cannot hold a separate exit. Keep the word up
    # through the window instead of borrowing time from its onset.
    hold_through = end - exit_at < 0.025
    if hold_through:
        exit_at = end
    ex_ms = max(1, int(round((end - exit_at) * 1000)))
    events: list[str] = []
    for wd in words:
        i = wd["i"]
        on = appearance.get(i)
        if on is None:
            continue
        text = A._ass_escape(tokens[i])
        face = fam.face(wd["is_key"], wd["fs"]) + fam.halo
        enter, settle = _enter(fam, wd, n, org)
        beat = ""
        if wd["is_key"] and beats and v.beat == "pulse":
            beat = L._beat_pulse(beats, on, exit_at, settle, 110)
        elif wd["is_key"] and beats and v.beat == "shake" and not tilt:
            beat = L._beat_shake(beats, on, exit_at, settle, n)
        if hold_through:
            events.append(L._dialogue(2, on, end, "{\\an5\\q2" + face + enter + beat + "}" + text))
            continue
        events.append(L._dialogue(2, on, exit_at, "{\\an5\\q2" + face + enter + beat + "}" + text))
        events.append(L._dialogue(2, exit_at, end,
                                  "{\\an5\\q2" + face + _exit(fam, wd, n, block, org, ex_ms) + "}" + text))
    if key is not None and key in appearance:
        stroke_on = max(start, min(onsets[key] + 0.04, max(start, exit_at - 0.05)))
        # The stroke follows the key word. It does not start before that
        # word is on screen.
        stroke_on = max(stroke_on, appearance[key])
        if exit_at - stroke_on >= 0.02:
            events.extend(_stroke_events(fam, block, org, stroke_on, exit_at, end, n))
    return events


def _scrim(fam: _Family, start: float, end: float, *, tall: float = 1.0, layer: int = 0) -> list[str]:
    """Soft dark pool behind the type so it reads on any background (bright
    skies, lit façades). One per phrase, so it does not pump line to line."""
    rx = fam.w * (0.62 if fam.portrait else 0.46)
    ry = fam.short * (0.36 if fam.portrait else 0.32) * tall
    fade = int(min(320, max(60, (end - start) * 1000 / 3)))
    out = []
    # Three stacked feathered pools read as one radial falloff; a single
    # ellipse leaves a visible edge against a bright sky.
    for grow, alpha in ((1.45, 0xDA), (1.0, 0xD0), (0.66, 0xC6)):
        path = L._ellipse_path(fam.w / 2.0, fam.h / 2.0, rx * grow, ry * grow)
        out.append(L._dialogue(layer, start, end,
                               "{\\an7\\pos(0,0)\\bord0\\shad0\\1c&H000000&" + f"\\1a{L._a(alpha)}"
                               f"\\blur{_n(95 * fam.sc)}\\fad({fade},{fade})\\p1" + "}" + path + "{\\p0}"))
    return out


def build_events(look: L.Look, lines: list, *, width: int, height: int, duration: float,
                 font_scale: float = 1.0, beats: list[float] | None = None) -> list[str]:
    fam = _Family(look, width, height, font_scale)
    events: list[str] = []
    # One line on screen at a time: sorted by start, and a line that is still
    # up when the next one begins leaves early (an exit inside its window).
    ordered = sorted(lines, key=lambda ln: ln[2])
    shown: list[tuple] = []
    for n, (seg, display, start, end) in enumerate(ordered):
        until = end
        if n + 1 < len(ordered) and ordered[n + 1][2] < end:
            # One line on screen at a time. Cutting a line short of 250 ms
            # is allowed; extending it past the next line's start is not.
            next_start = float(ordered[n + 1][2])
            until = next_start if next_start > start else start
        shown.append((seg, display, start, end, until))
    phrase: list[float] | None = None
    for _seg, _display, start, _end, until in shown:
        if phrase and start - phrase[1] <= 1.5:
            phrase[1] = max(phrase[1], until)
            continue
        if phrase:
            events.extend(_scrim(fam, max(0.0, phrase[0] - 0.15), phrase[1]))
        phrase = [start, until]
    if phrase:
        events.extend(_scrim(fam, max(0.0, phrase[0] - 0.15), phrase[1]))
    for n, (seg, display, start, end, until) in enumerate(shown):
        tokens = display.split()
        # Word timings come from the line's own window; only the exit moves.
        timings = A._word_timings(display, start, end, seg.get("words"))
        if not tokens or not timings:
            continue
        events.extend(_line_events(fam, n, tokens, timings, start, until, beats or []))
    return events
