"""«Música Nuestra»: four genre looks in the three faces UMG approved."""
import os
import re

import pytest

import lyric_looks as L
import lyric_musica_nuestra as MN
import lyric_recipes as R
import thumbnail_poster as TP

LOOKS = R.MUSICA_NUESTRA_LOOKS
APPROVED = ("Montserrat", "Oswald", "BarlowCondensed")
LINE = {"text": "Si se calla el cantor, calla la vida", "start": 1.0, "end": 5.0}
LONG = {"text": " ".join(["aunque te importe poco lo que esté diciendo"] * 3), "start": 1.0, "end": 9.0}


def _dialogues(doc):
    return [ln for ln in doc.splitlines() if ln.startswith("Dialogue:")]


def _secs(ts):
    h, m, s = ts.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def test_catalogue_has_one_look_per_genre():
    assert set(LOOKS) == {k for k, v in L.LOOKS.items() if v.layout == L.MUSICA_NUESTRA_LAYOUT}
    assert set(LOOKS) == set(MN.VARIANTS)
    assert all(L.needs_word_timings(k) and not L.owns_background(k) for k in LOOKS)


@pytest.mark.parametrize("look_id", LOOKS)
def test_only_the_approved_faces(look_id):
    look = L.LOOKS[look_id]
    for path in L.font_paths(look):
        assert os.path.basename(path).split("-")[0] in APPROVED
        assert os.path.exists(path)


@pytest.mark.parametrize("look_id", LOOKS)
@pytest.mark.parametrize("genre", ["", "rock", "pop", "folk", "hiphop"])
def test_no_recipe_swaps_the_approved_design(look_id, genre):
    assert R.choose_auto_variant(look_id, genre, "artista|tema") == 0
    look, info = R.resolve(look_id, genre=genre, variant=0, seed_key="artista|tema")
    assert look == L.LOOKS[look_id]
    assert info["variant"] == 0


@pytest.mark.parametrize("look_id", LOOKS)
@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
@pytest.mark.parametrize("seg", [LINE, LONG, {"text": "Vivo", "start": 1.0, "end": 1.2}])
def test_words_stay_in_frame_and_in_their_window(look_id, size, seg):
    w, h = size
    doc = L.build_look_ass([seg], L.LOOKS[look_id], width=w, height=h, duration=10.0)
    words = [d for d in _dialogues(doc) if "\\p1" not in d]
    assert words
    for d in words:
        parts = d.split(",", 9)
        assert seg["start"] - 0.2 <= _secs(parts[1]) < _secs(parts[2]) <= seg["end"] + 0.011
    fam = MN._Family(L.LOOKS[look_id], w, h, 1.0)
    case = None if L.LOOKS[look_id].force_case == "original" else str.upper
    tokens = (case(seg["text"]) if case else seg["text"]).split()
    placed, block = fam.layout(tokens, L.pick_keyword(tokens))
    assert len(placed) == len(tokens)
    assert block["left"] >= w * 0.04 and block["right"] <= w * 0.96
    assert block["top"] >= h * 0.05 and block["bottom"] <= h * 0.95


@pytest.mark.parametrize("look_id", LOOKS)
@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
def test_a_very_long_line_takes_more_rows_instead_of_turning_tiny(look_id, size):
    w, h = size
    fam = MN._Family(L.LOOKS[look_id], w, h, 1.0)
    tokens = LONG["text"].upper().split()
    _placed, block = fam.layout(tokens, L.pick_keyword(tokens))
    assert block["rows"] >= 4
    assert block["cap"] >= min(w, h) * 0.035         # still readable (131 characters)
    assert block["bottom"] - block["top"] <= h * 0.62


@pytest.mark.parametrize("look_id", LOOKS)
def test_a_gap_under_250ms_does_not_cover_the_next_line(look_id):
    # A 250 ms floor used to extend a 1.0–1.2 s line to 1.25 s when the next
    # line started at 1.1 s, so both were on screen together.
    segs = [{"text": "primera voz", "start": 1.0, "end": 1.2},
            {"text": "segunda entrada", "start": 1.1, "end": 2.4}]
    doc = L.build_look_ass(segs, L.LOOKS[look_id], width=1920, height=1080, duration=4.0)
    words = [d.split(",", 9) for d in _dialogues(doc) if "\\p1" not in d]
    first = [p for p in words if any(t in p[9].upper() for t in ("PRIMERA", "VOZ"))]
    second = [p for p in words if any(t in p[9].upper() for t in ("SEGUNDA", "ENTRADA"))]
    assert first and second
    assert max(_secs(p[2]) for p in first) <= 1.1 + 0.011
    assert min(_secs(p[1]) for p in second) >= 1.1 - 0.011


@pytest.mark.parametrize("look_id", LOOKS)
def test_a_late_word_stays_on_its_sung_onset(look_id):
    # Codex reproduction: a word at 4.85 s in a 1–5 s line was pulled to
    # 4.74 s (mn_folklore, 110 ms early) or 4.68 s (mn_zamba, 170 ms early)
    # so the exit animation could finish, and the exit began before the note.
    # The entrance may lead by the designed 60 ms (+ the 30 ms perceptual
    # onset). It may not lead by more than that, and the exit waits.
    sung = 4.85
    seg = {"text": "palabra", "start": 1.0, "end": 5.0,
           "words": [{"word": "palabra", "start": sung, "end": 4.98}]}
    doc = L.build_look_ass([seg], L.LOOKS[look_id], width=1920, height=1080, duration=6.0)
    starts, exit_starts, ends = [], [], []
    for d in _dialogues(doc):
        if "\\p1" in d or "PALABRA" not in d.upper():
            continue
        parts = d.split(",", 9)
        begin, end = _secs(parts[1]), _secs(parts[2])
        starts.append(begin)
        ends.append(end)
        if re.search(r"\\t\(0,\d+,[^)]*\\alpha&HFF&", parts[9]):
            exit_starts.append(begin)
    assert starts
    appear = min(starts)
    assert sung - 0.10 <= appear <= sung + 0.011
    if exit_starts:
        assert min(exit_starts) >= sung - 0.011
    else:
        assert max(ends) >= 5.0 - 0.02


@pytest.mark.parametrize("look_id", LOOKS)
def test_overlapping_lines_never_share_the_screen(look_id):
    segs = [{"text": "segunda voz encima", "start": 1.5, "end": 3.5},
            {"text": "primera línea larga del coro", "start": 0.2, "end": 3.0}]
    doc = L.build_look_ass(segs, L.LOOKS[look_id], width=1920, height=1080, duration=5.0)
    words = [d.split(",", 9) for d in _dialogues(doc) if "\\p1" not in d]
    first = [p for p in words if any(t in p[9].upper() for t in ("PRIMERA", "LARGA", "CORO"))]
    second = [p for p in words if any(t in p[9].upper() for t in ("SEGUNDA", "ENCIMA"))]
    assert first and second
    assert max(_secs(p[2]) for p in first) <= 1.5 + 0.011
    assert min(_secs(p[1]) for p in second) >= 1.5 - 0.011


@pytest.mark.parametrize("look_id", LOOKS)
@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
def test_a_late_word_lands_before_the_exit_instead_of_jumping(look_id, size):
    # Synthesized timings put the last word right before the exit: its
    # entrance has less time than its design length, so it must be fitted
    # into the event (whole-pixel \move, clamped by _clamp_times) and end
    # exactly where the exit event starts.
    w, h = size
    doc = L.build_look_ass([LINE], L.LOOKS[look_id], width=w, height=h, duration=6.0)
    moves = re.compile(r"\\move\((-?\d+),(-?\d+),(-?\d+),(-?\d+),(\d+),(\d+)\)")
    position = re.compile(r"\\pos\((-?\d+),(-?\d+)\)")
    rest: dict[str, tuple[str, str]] = {}
    seen_move = False
    for d in _dialogues(doc):
        if "\\p1" in d:
            continue
        parts = d.split(",", 9)
        dur_ms = round((_secs(parts[2]) - _secs(parts[1])) * 1000)
        assert parts[9].count("\\move(") == len(moves.findall(parts[9]))    # no decimals slipped in
        for m in moves.finditer(parts[9]):
            seen_move = True
            assert int(m.group(6)) <= dur_ms + 10      # ASS clock: centiseconds
        word = parts[9].rsplit("}", 1)[1]
        m, pos = moves.search(parts[9]), position.search(parts[9])
        start_xy = (m.group(1), m.group(2)) if m else (pos.group(1), pos.group(2))
        end_xy = (m.group(3), m.group(4)) if m else start_xy
        if word in rest:                       # the exit event of this word
            assert start_xy == rest.pop(word)
        else:
            rest[word] = end_xy
    assert seen_move and not rest


@pytest.mark.parametrize("look_id", LOOKS)
def test_a_line_shorter_than_its_exit_stays_inside_its_window(look_id):
    seg = {"text": "Vivo", "start": 1.0, "end": 1.06}
    doc = L.build_look_ass([seg], L.LOOKS[look_id], width=1920, height=1080, duration=3.0)
    for d in _dialogues(doc):
        parts = d.split(",", 9)
        if "\\1c&H000000&" in d and "\\p1" in d:
            continue                           # the scrim may lead in
        assert _secs(parts[1]) >= 1.0 - 0.011 and _secs(parts[2]) <= 1.06 + 0.011


TIMED = {"text": "Si se calla el cantor", "start": 2.0, "end": 6.0,
         "words": [{"word": "Si", "start": 2.10, "end": 2.30}, {"word": "se", "start": 2.50, "end": 2.70},
                   {"word": "calla", "start": 3.00, "end": 3.50}, {"word": "el", "start": 3.80, "end": 3.95},
                   {"word": "cantor", "start": 4.20, "end": 5.40}]}


@pytest.mark.parametrize("look_id", LOOKS)
def test_every_word_reads_when_it_is_sung(look_id):
    # Sync with the audio: a word's event starts at (or a hair before) its
    # sung onset and is fully opaque within 70 ms — the rest of the entrance
    # is only a settle. Exits take at most 0.26 s from the end of the line.
    doc = L.build_look_ass([TIMED], L.LOOKS[look_id], width=1920, height=1080, duration=7.0)
    first: dict[str, list] = {}
    for d in _dialogues(doc):
        if "\\p1" in d:
            continue
        parts = d.split(",", 9)
        first.setdefault(parts[9].rsplit("}", 1)[1].lower(), parts)
    assert set(first) == {"si", "se", "calla", "el", "cantor"}
    for w in TIMED["words"]:
        parts = first[w["word"].lower()]
        begin = _secs(parts[1])
        assert w["start"] - 0.10 <= begin <= w["start"]
        opaque = re.search(r"\\t\(0,(\d+),[^)]*\\alpha&H00&\)", parts[9])
        assert opaque and int(opaque.group(1)) <= 70
        assert begin + int(opaque.group(1)) / 1000 <= w["start"] + 0.011
        assert _secs(parts[2]) >= 6.0 - 0.26 - 0.011           # stays up until the exit
    assert MN.ENTER_OPAQUE_MS <= 70 and max(v.exit_s for v in MN.VARIANTS.values()) <= 0.26


@pytest.mark.parametrize("look_id", LOOKS)
def test_words_are_set_with_the_face_own_spacing(look_id):
    look = L.LOOKS[look_id]
    fam = MN._Family(look, 1920, 1080, 1.0)
    tokens = "canta letra viva".split() if look.force_case == "original" else "CANTA LETRA VIVA".split()
    placed, _block = fam.layout(tokens, None)
    a, b = next((p, q) for p, q in zip(placed, placed[1:]) if p["row"] == q["row"])
    gap = (b["x"] - b["w"] / 2) - (a["x"] + a["w"] / 2)
    natural = fam.body.width(" ", int(a["fs"]))
    assert natural * 1.0 <= gap <= natural * 1.45


def test_a_very_long_line_is_laid_out_quickly():
    import time
    seg = {"text": " ".join(f"palabra{i}" for i in range(70)), "start": 0.0, "end": 20.0}
    t0 = time.perf_counter()
    for look_id in LOOKS:
        L.build_look_ass([seg], L.LOOKS[look_id], width=1080, height=1920, duration=21.0)
    assert time.perf_counter() - t0 < 5.0


@pytest.mark.parametrize("look_id", LOOKS)
def test_every_variant_keeps_the_approved_faces(look_id):
    for variant in (1, 3, 17):
        look, info = R.resolve(look_id, genre="rock", variant=variant, seed_key="artista|tema")
        assert look == L.LOOKS[look_id]
        assert info["variant"] == 0


def test_resolve_reports_the_faces_the_render_uses():
    _look, zamba = R.resolve("mn_zamba", seed_key="a|b")
    assert (zamba["fonts"]["main"]["css_family"], zamba["fonts"]["main"]["weight"]) == ("Montserrat", 700)
    assert zamba["fonts"]["key"]["css_family"] == "Barlow Condensed"
    _look, cumbia = R.resolve("mn_cumbia", seed_key="a|b")
    assert cumbia["fonts"]["main"] == cumbia["fonts"]["key"]      # no display face of its own
    assert R._font_pool("soft", "text") == sorted(R._font_pool("soft", "text"))
    assert not any(f in R._font_pool(fam, role) for f in ("barlow-condensed", "montserrat-bold")
                   for fam in R.FAMILIES for role in ("text", "display", "hand", "script", "ui"))


def test_rows_do_not_end_on_a_connector():
    fam = MN._Family(L.LOOKS["mn_cuarteto"], 1920, 1080, 1.0)
    tokens = "AUNQUE TE IMPORTE POCO LO QUE ESTÉ DICIENDO".split()
    placed, _block = fam.layout(tokens, L.pick_keyword(tokens))
    rows = {}
    for wd in placed:
        rows.setdefault(wd["row"], []).append(tokens[wd["i"]])
    assert not any(MN._weak_end(r[-1]) for r in list(rows.values())[:-1])


@pytest.mark.parametrize("look_id", LOOKS)
def test_painted_stroke_follows_the_key_word(look_id):
    look = L.LOOKS[look_id]
    with_key = L.build_look_ass([LINE], look, width=1920, height=1080, duration=6.0)
    without = L.build_look_ass([{"text": "y no me ves", "start": 1.0, "end": 3.0}], look,
                               width=1920, height=1080, duration=6.0)
    stroke = L._c(look.line_colors[0])
    assert any(stroke in d and "\\clip" in d for d in _dialogues(with_key))
    assert not any(stroke in d for d in _dialogues(without))


def test_scrim_holds_through_a_phrase_instead_of_pumping():
    segs = [{"text": "uno dos tres", "start": 1.0, "end": 3.0},
            {"text": "cuatro cinco seis", "start": 3.3, "end": 5.0},
            {"text": "siete ocho nueve", "start": 9.0, "end": 11.0}]
    doc = L.build_look_ass(segs, L.LOOKS["mn_zamba"], width=1920, height=1080, duration=12.0)
    pools = [d for d in _dialogues(doc) if "\\1c&H000000&" in d and "\\p1" in d]
    spans = sorted({(d.split(",")[1], d.split(",")[2]) for d in pools})
    assert len(spans) == 2            # one per phrase, not one per line
    assert _secs(spans[0][1]) == pytest.approx(5.0, abs=0.02)


@pytest.mark.parametrize("look_id", LOOKS)
def test_title_card_and_poster_use_the_display_face(look_id):
    look = L.LOOKS[look_id]
    artist_face, song_face = L.title_faces(look)
    assert (artist_face, song_face) == (look.font_file, look.key_font or look.font_file)
    layer, st, layout = TP.text_layer(look, artist="Mercedes Sosa", title="Zamba Para No Morir")
    assert layout == "musica" and st.brush is not None
    assert os.path.basename(st.title_font) == song_face
    assert os.path.basename(st.artist_font) == artist_face
    assert layer.getchannel("A").getbbox() is not None


def test_other_looks_keep_their_title_faces():
    assert L.title_faces(L.LOOKS["escalera"]) == ("Knewave-Regular.ttf", "Oswald-Bold.ttf")
    assert L.title_faces(L.LOOKS["cine"]) == ("Marcellus-Regular.ttf", "Marcellus-Regular.ttf")


def test_title_card_paints_the_artist_in_the_accent():
    import ass_render as A
    look = L.LOOKS["mn_folklore"]
    artist_face, song_face = L.title_faces(look)
    artist_family = A.font_family(os.path.join(L._FONTS_DIR, artist_face))[0]
    song_family = A.font_family(os.path.join(L._FONTS_DIR, song_face))[0]
    lines = A.title_card_lines(
        "Horacio Guarany", "Si Se Calla El Cantor", 6.0, width=1920, height=1080, text_scale=1.0,
        lyric_font_family=song_family, artist_font_family=artist_family,
        lyric_font_path=os.path.join(L._FONTS_DIR, song_face),
        artist_font_path=os.path.join(L._FONTS_DIR, artist_face), poster=True, compact=True)
    doc = L.build_look_ass([LINE | {"start": 6.0, "end": 9.0}], look, width=1920, height=1080,
                           duration=10.0, title_lines=lines)
    title = [d for d in _dialogues(doc) if d.startswith("Dialogue: 6,")]
    accent = L._c(look.accent)[4:]          # BBGGRR& tail, whatever the alpha prefix
    artist = [d for d in title if "GUARANY" in d.upper()]
    song = [d for d in title if "CANTOR" in d.upper()]
    assert artist and song
    assert all(accent in d and f"\\fn{artist_family}" in d for d in artist)
    assert all(accent not in d and f"\\fn{song_family}" in d for d in song)


def test_stroke_drawing_is_valid_ass():
    for kind in ("brush", "arc"):
        path = MN.stroke_path(400, 30, kind, 2)
        assert re.fullmatch(r"(m -?[\d.]+ -?[\d.]+ l( -?[\d.]+ -?[\d.]+)+ ?)+", path + " ")
