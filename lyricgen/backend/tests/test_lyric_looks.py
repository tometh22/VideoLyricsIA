import os
import re

import pytest

import fx_compositor
import lyric_looks as L

SEGS = [
    {"text": "Tumbado en un callejón", "start": 0.8, "end": 3.8,
     "words": [{"word": "Tumbado", "start": 0.88, "end": 1.48},
               {"word": "en", "start": 1.52, "end": 1.64},
               {"word": "un", "start": 1.68, "end": 1.78},
               {"word": "callejón", "start": 1.9, "end": 3.3}]},
    {"text": "Lluvia espacial", "start": 4.0, "end": 7.0},
]


def _dialogues(doc):
    return [l for l in doc.splitlines() if l.startswith("Dialogue:")]


def _secs(ts):
    h, m, s = ts.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


@pytest.mark.parametrize("look_id", sorted(L.LOOKS))
def test_every_look_ships_its_font_and_license(look_id):
    look = L.LOOKS[look_id]
    assert os.path.exists(L.font_path(look))
    family = look.font_file.split("-")[0]
    licenses = os.listdir(os.path.join(os.path.dirname(L.font_path(look)), "licenses"))
    # Catalogue fonts that predate the licenses folder; every font added for
    # looks ships its license next to it.
    if family not in ("Oswald", "Montserrat", "Roboto", "Fredoka", "Quicksand"):
        assert any(n.startswith(family) for n in licenses)


@pytest.mark.parametrize("look_id", sorted(L.LOOKS))
def test_every_look_keeps_lyrics_inside_their_window(look_id):
    doc = L.build_look_ass(SEGS, L.LOOKS[look_id], width=1920, height=1080,
                           duration=8.0)
    lyric_events = [d for d in _dialogues(doc) if "\\p1" not in d]
    assert lyric_events
    if look_id == "chat":
        # A conversation keeps earlier bubbles on screen (scrolling up);
        # what must hold is that each bubble ARRIVES at its line's start.
        firsts = sorted({_secs(d.split(",")[1]) for d in lyric_events})
        assert firsts[0] == pytest.approx(SEGS[0]["start"], abs=0.01)
        assert any(abs(f - SEGS[1]["start"]) < 0.01 for f in firsts)
        return
    for d in lyric_events:
        _, start, end = d.split(",")[:3]
        start, end = _secs(start), _secs(end)
        inside = [(s["start"], s["end"]) for s in SEGS
                  if s["start"] - 0.05 <= start and end <= s["end"] + 0.01]
        assert inside, d


def test_pick_keyword_takes_last_content_word():
    assert L.pick_keyword("LAVARÁ SUS HERIDAS".split()) == 2
    assert L.pick_keyword("PRONTO SE IRÁ".split()) == 0
    assert L.pick_keyword("Y SE FUE".split()) is None


AMIGOS_LINE = [{"text": "aunque el mundo se caiga", "start": 1.0, "end": 3.4, "words": [
    {"word": "aunque", "start": 1.0, "end": 1.4}, {"word": "el", "start": 1.45, "end": 1.6},
    {"word": "mundo", "start": 1.6, "end": 2.0}, {"word": "se", "start": 2.05, "end": 2.2},
    {"word": "caiga", "start": 2.2, "end": 3.0}]}]


@pytest.mark.parametrize("look_id", ["escalera", "una_por_una", "ventana"])
@pytest.mark.parametrize(("width", "height"), [(1920, 1080), (1080, 1920)])
def test_amigos_looks_keep_oswald_and_the_green_knewave_key(look_id, width, height):
    import lyric_recipes

    look, recipe = lyric_recipes.resolve(look_id, genre="rock", variant=0)
    assert recipe["fonts"]["main"]["id"] == "oswald"
    assert recipe["fonts"]["key"]["id"] == "knewave"
    doc = L.build_look_ass(AMIGOS_LINE, look, width=width, height=height, duration=4.0)
    events = _dialogues(doc)
    assert events
    for d in events:
        assert 1.0 <= _secs(d.split(",")[1]) and _secs(d.split(",")[2]) <= 3.4, d[:80]
    keyed = [d for d in events if "\\fnKnewave" in d]
    assert keyed and all(L._c("#77ED59") in d for d in keyed)


def test_one_word_shows_a_single_word_at_a_time():
    doc = L.build_look_ass(AMIGOS_LINE, L.LOOKS["una_por_una"], width=1920, height=1080, duration=4.0)
    spans = [(_secs(d.split(",")[1]), _secs(d.split(",")[2])) for d in _dialogues(doc)]
    assert len(spans) == 3            # "el" and "se" (0.15 s) ride with the next word
    assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:]))
    last = _dialogues(doc)[-1]
    assert "}SE" in last and "} CAIGA" in last
    assert "}EL" in _dialogues(doc)[1] and "} MUNDO" in _dialogues(doc)[1]


def test_escalera_types_each_letter_in_order_and_bursts_inside_the_line():
    doc = L.build_look_ass(AMIGOS_LINE, L.LOOKS["escalera"], width=1920, height=1080, duration=4.0)
    events = _dialogues(doc)
    letters = sum(len(w["word"]) for w in AMIGOS_LINE[0]["words"])
    assert len(events) == 2 * letters      # one typed-in + one burst event per letter
    typed, bursts = events[0::2], events[1::2]
    starts = [_secs(d.split(",")[1]) for d in typed[:6]]   # A-U-N-Q-U-E
    assert starts == sorted(starts) and starts[0] < starts[-1]
    assert all(d.split(",")[2] == "0:00:03.40" for d in bursts)
    assert all("\\frz" in d and "\\alpha&HFF&" in d for d in bursts)
    # Normal tracking: no letter-spacing tricks (the first draft spaced rows).
    assert "\\fsp" not in doc


def test_word_window_keeps_at_most_two_words_settled_on_screen():
    doc = L.build_look_ass(AMIGOS_LINE, L.LOOKS["ventana"], width=1920, height=1080, duration=4.0)
    # Leaving words start dimmed and fade out right away.
    settled = [d for d in _dialogues(doc) if not re.search(r"\\alpha&H60&\\t\(0,\d+,\\alpha&HFF&", d)]
    for t in (1.2, 1.7, 2.1, 2.6):
        on = [d for d in settled if _secs(d.split(",")[1]) <= t < _secs(d.split(",")[2])]
        assert 1 <= len(on) <= 2, (t, on)


def test_keyword_layout_puts_small_lead_over_big_key():
    doc = L.build_look_ass(SEGS[:1], L.LOOKS["cine"], width=1920, height=1080,
                           duration=4.0)
    line = [d for d in _dialogues(doc) if "CALLEJÓN" in d][0]
    lead_fs, key_fs = map(int, re.findall(r"\\fs(\d+)", line)[:2])
    assert "TUMBADO EN UN\\N" in line and key_fs > 2 * lead_fs


@pytest.mark.parametrize(("width", "height", "font_scale"), [
    (1920, 1080, 1.5),   # operator size slider: the brush key word exceeds the safe width
    (1080, 1920, 1.0),   # same type size on a vertical short, so the word is wider than the frame
])
def test_build_layout_shrinks_a_long_hyphenated_keyword_inside_safe_margins(
    width, height, font_scale,
):
    word = "READY-DY-DY-DY-DY-DY?"
    segs = [{"text": f"hoy estoy {word}", "start": 1.0, "end": 4.0}]
    look = L.LOOKS["pincel"]
    doc = L.build_look_ass(segs, look, width=width, height=height, duration=5.0,
                           font_scale=font_scale)
    events = [d for d in _dialogues(doc) if word in d]
    assert len(events) == 1
    fs = int(re.search(r"\\fs(\d+)", events[0]).group(1))
    pos = re.search(r"\\pos\((-?\d+),", events[0])
    assert pos, events[0][:160]
    px = int(pos.group(1))
    measure = L._Measure(L.font_path(look))
    ink = measure.width(word, fs)
    safe = width * (0.84 - 2 * abs(look.stagger))
    assert ink <= safe + 1
    assert px - ink / 2 >= (width - safe) / 2 - 2
    assert px + ink / 2 <= (width + safe) / 2 + 2
    # A short key word keeps the unfitted size. At that size this keyword
    # does not fit, which is what used to clip it at the frame edges.
    short = L.build_look_ass(SEGS[:1], look, width=width, height=height,
                             duration=4.0, font_scale=font_scale)
    short_fs = int(re.search(
        r"\\fs(\d+)", [d for d in _dialogues(short) if "CALLEJ" in d][0],
    ).group(1))
    assert fs < short_fs
    assert measure.width(word, short_fs) > safe


def test_build_layout_lands_each_word_at_its_sung_time_without_overlap():
    doc = L.build_look_ass(SEGS[:1], L.LOOKS["pincel"], width=1920, height=1080,
                           duration=4.0)
    words = _dialogues(doc)
    assert len(words) == 4
    starts = [_secs(d.split(",")[1]) for d in words]
    assert starts == sorted(starts) and starts[3] == pytest.approx(1.86, abs=0.01)
    xs = [int(re.search(r"\\pos\((\d+),", d).group(1)) for d in words[:3]]
    assert xs == sorted(xs) and min(b - a for a, b in zip(xs, xs[1:])) > 60
    assert "\\1c&H002F26E3" in words[3]           # key word in red


def test_flat_cards_cover_the_whole_song_and_cut_on_each_line():
    doc = L.build_look_ass(SEGS, L.LOOKS["pop70"], width=1920, height=1080,
                           duration=8.0)
    cards = [d for d in _dialogues(doc) if "\\p1" in d]
    spans = [(_secs(c.split(",")[1]), _secs(c.split(",")[2])) for c in cards]
    assert spans == [(0.0, 4.0), (4.0, 8.0)]


def test_cine_draws_letterbox_bars():
    doc = L.build_look_ass(SEGS, L.LOOKS["cine"], width=1920, height=1080,
                           duration=8.0)
    bars = [d for d in _dialogues(doc) if "\\p1" in d]
    assert len(bars) == 2 and all(d.startswith("Dialogue: 5,0:00:00.00,0:00:08.00") for d in bars)


def test_build_video_filter_uses_the_look_grade():
    vf, use_complex, _ = fx_compositor.build_video_filter(
        ass_basename="l.ass", font_dir="/f", width=1920, height=1080,
        style="neon", grade_override="eq=saturation=0.5")
    assert not use_complex and vf.startswith("eq=saturation=0.5,subtitles=")


def test_operator_colour_overrides_look_but_wizard_white_does_not():
    look = L.LOOKS["pelicula"]
    keep = L.build_look_ass(SEGS, look, width=1920, height=1080, duration=8.0,
                            primary_override="#ffffff")
    over = L.build_look_ass(SEGS, look, width=1920, height=1080, duration=8.0,
                            primary_override="#19E0BC")
    style = lambda doc: [l for l in doc.splitlines() if l.startswith("Style:")][0]
    assert "&H0030C2F2" in style(keep)            # look's yellow
    assert "&H00BCE019" in style(over)            # operator's colour


def test_title_card_is_drawn_above_the_look():
    import ass_render
    title = ass_render.title_card_lines(
        "Enanitos Verdes", "El País Del No Dormir", 5.0, width=1920, height=1080,
        text_scale=1.0, lyric_font_family="Bagel", artist_font_family="Bagel")
    doc = L.build_look_ass(SEGS, L.LOOKS["pop70"], width=1920, height=1080,
                           duration=8.0, title_lines=title)
    titles = [d for d in _dialogues(doc) if "Enanitos" in d or "ENANITOS" in d]
    assert titles and all(d.startswith("Dialogue: 6,") for d in titles)


def test_vertical_frame_has_no_letterbox():
    doc = L.build_look_ass(SEGS, L.LOOKS["cine"], width=1080, height=1920,
                           duration=8.0)
    assert not [d for d in _dialogues(doc) if "\\p1" in d]


def test_short_doc_uses_the_look():
    import pipeline
    doc = pipeline._build_short_ass_doc(
        [{"start": 0.0, "end": 3.0, "text": "lavará sus heridas"}],
        font_path=L.font_path(L.LOOKS["cine"]), text_case="upper",
        font_scale=1.0, lyric_color="", lyric_sung_color="",
        text_contrast="medium", lyrics_animation="none",
        line_transition="none", lyric_look="cine",
    )
    assert "PlayResX: 1080" in doc and "Marcellus" in doc
    assert "LAVARÁ SUS\\N" in doc


def test_api_only_forwards_a_known_look():
    import main
    assert main._lyric_look_kwargs("") == {}
    assert main._lyric_look_kwargs("nope") == {}
    assert main._lyric_look_kwargs(" Cine ") == {"lyric_look": "cine"}


def test_batch_profile_accepts_a_look_and_keeps_old_profiles_identical():
    import batch_profiles as bp
    base = {"font": "anton", "font_scale": 1.0}
    assert "lyric_look" not in bp.pipeline_fields(bp.normalize_render_profile(base))
    prof = bp.normalize_render_profile({**base, "lyric_look": "pincel"})
    assert bp.pipeline_fields(prof)["lyric_look"] == "pincel"
    with pytest.raises(bp.RenderProfileError):
        bp.normalize_render_profile({**base, "lyric_look": "glitter"})


def test_campaigns_expose_every_look_and_default_to_none():
    import campaign_creative as cc
    assert cc.FIELDS["lyric_look"]["options"] == ["", *L.LOOKS]
    assert "lyric_look" in cc.RENDER_KEYS        # viaja en settings → /generate

    class _Campaign:
        default_render_params = {"lyric_look": "cine"}

    assert cc.effective_settings(type("C", (), {"default_render_params": {}})(), {})["lyric_look"] == ""
    assert cc.effective_settings(_Campaign(), {})["lyric_look"] == "cine"
    assert cc.effective_settings(_Campaign(), {"lyric_look": "pop70"})["lyric_look"] == "pop70"


def test_measure_uses_libass_win_metrics():
    # Big Shoulders: hhea spans 1.20 em, OS/2 win spans 1.67 em. libass sizes
    # by the latter; measuring with hhea put cascade letters 28% apart.
    em = L._em_per_fs(os.path.join(os.path.dirname(L.__file__), "fonts",
                                   "BigShouldersDisplay-Black.ttf"))
    assert em == pytest.approx(2000 / (2614 + 730), abs=0.002)


def test_kinetic_lands_words_as_sung_and_kicks_on_the_beat():
    look = L.LOOKS["cinetico"]
    doc = L.build_look_ass(SEGS[:1], look, width=1920, height=1080, duration=4.0,
                           beats=[0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5])
    words = [d for d in _dialogues(doc) if d.startswith("Dialogue: 3,")]
    starts = sorted(_secs(d.split(",")[1]) for d in words)
    assert starts[0] == pytest.approx(0.83, abs=0.02)      # "TUMBADO" as sung
    assert any("\\fscx110" in d for d in words)            # key word beat kick
    assert any("\\fnCaveat" in d for d in words)           # script connector


def test_neon_sign_frame_never_fills_its_box():
    doc = L.build_look_ass(SEGS[:1], L.LOOKS["neon"], width=1920, height=1080,
                           duration=4.0, beats=[1.0, 2.0, 3.0])
    frames = [d for d in _dialogues(doc) if "\\p1" in d]
    assert frames and all("\\alpha" not in d.split("\\p1")[0] for d in frames)


def test_looks_that_paint_their_own_frame_skip_the_background():
    assert L.owns_background("cinetico") and L.owns_background("pop70")
    assert L.owns_background("degrade")
    assert not L.owns_background("cine") and not L.owns_background("")


def test_background_prompt_is_steered_by_the_look():
    import pipeline
    base = "A quiet harbour at dusk."
    assert pipeline._steer_prompt_for_look(base, "") == base
    assert pipeline._steer_prompt_for_look(base, "pop70") == base      # no hint
    arco = pipeline._steer_prompt_for_look(base, "arco")
    assert arco.startswith(base) and "empty centre" in arco
    assert "night" not in pipeline._steer_prompt_for_look(base, "neon")


def test_multi_scene_prompts_are_steered_by_the_look_too(monkeypatch):
    # 11-nov-2026: the single background followed the look's composition
    # guidance, every multi-scene clip ignored it.
    import inspect
    import pipeline
    base = "A quiet harbour at dusk."
    monkeypatch.setattr(pipeline, "_get_unique_prompt",
                        lambda **kw: {"style": "video", "prompt": base})

    def scene_prompt(**kw):
        fn = pipeline._make_scene_prompt_fn("letra", "Artista", "Tema", "rock", "", "auto",
                                            "", "job", False, creative_mode="auto", **kw)
        return fn(background_hint="bible")["prompt"]

    assert scene_prompt() == base
    assert scene_prompt(lyric_look="arco") == pipeline._steer_prompt_for_look(base, "arco")
    # A verbatim operator prompt is never rewritten.
    assert scene_prompt(lyric_look="arco", operator_prompt="mi prompt", bg_verbatim=True) == base
    # And the look actually travels run_pipeline → scenes → prompt factory.
    run_src = inspect.getsource(pipeline.run_pipeline)
    call = run_src[run_src.index("_generate_scene_background("):]
    assert "lyric_look=lyric_look" in call[:call.index("bg_image_path = _scene_timeline")]
    scene_src = inspect.getsource(pipeline._generate_scene_background)
    factory = scene_src[scene_src.index("_make_scene_prompt_fn("):]
    assert "lyric_look=lyric_look" in factory[:factory.index("plan = ")]


def test_look_beats_are_rebased_to_the_short_window(monkeypatch):
    import pipeline, beat_snap
    monkeypatch.setattr(beat_snap, "detect_beats", lambda p: (120.0, [1.0, 30.5, 31.0]))
    assert pipeline._look_beats(L.LOOKS["neon"], "song.wav", offset=30.0) == [0.5, 1.0]
    assert pipeline._look_beats(L.LOOKS["cine"], "song.wav") == []    # no beat_sync
    monkeypatch.setattr(beat_snap, "detect_beats", lambda p: None)
    assert pipeline._look_beats(L.LOOKS["neon"], "song.wav") == []


def test_every_look_font_is_discoverable_by_libass():
    import ass_render
    for look in L.LOOKS.values():
        for path in L.font_paths(look):
            family, _bold = ass_render.font_family(path)
            assert family and os.path.exists(path), path


def test_campaign_rejects_background_owning_look_in_a_background_group():
    import campaign_creative as cc
    from fastapi import HTTPException
    group = cc.Group(id="g", name="Veo", weight=100, requirement="veo", model=cc.VEO_LITE)

    class _C:
        tenant_id = "t"
    with pytest.raises(HTTPException):
        cc.validate_combination(None, _C(), {"lyric_look": "pop70",
                                             "movement_style": "estandar"}, group, {})


# --- Regresiones de la revisión del 8-oct ----------------------------------

def _t_windows(doc):
    import re
    out = []
    for d in _dialogues(doc):
        dur = int(round((_secs(d.split(",")[2]) - _secs(d.split(",")[1])) * 1000))
        for a, b in re.findall(r"\\t\((-?\d+),(-?\d+),", d):
            out.append((int(a), int(b), dur, d[:60]))
    return out


def test_chat_survives_overlapping_and_out_of_order_lines():
    segs = [{"text": "tres cuatro", "start": 1.0, "end": 3.5},
            {"text": "uno dos", "start": 1.0, "end": 3.0},
            {"text": "cinco", "start": 0.5, "end": 2.0}]
    doc = L.build_look_ass(segs, L.LOOKS["chat"], width=1920, height=1080, duration=5)
    assert len(_dialogues(doc)) >= 3


def test_vertical_short_uses_the_same_type_size_as_the_master():
    import re
    segs = [{"text": "y yo te sigo esperando bajo la lluvia", "start": 1, "end": 4}]
    for lid, look in L.LOOKS.items():
        if look.layout in ("block", "kinetic") + L.EDITORIAL_LAYOUTS:
            continue          # these responsive compositions fit type to their available area
        fs = lambda w, h: max(int(x) for x in re.findall(
            r"\\fs(\d+)", L.build_look_ass(segs, look, width=w, height=h, duration=6)))
        assert fs(1080, 1920) <= fs(1920, 1080) * 1.05, lid


@pytest.mark.parametrize("look_id", sorted(L.LOOKS))
def test_animations_stay_inside_their_event_even_on_tiny_lines(look_id):
    segs = [{"text": "sí", "start": 1.0, "end": 1.12},
            {"text": "te quiero mucho mi amor", "start": 2.0, "end": 2.3,
             "words": [{"word": "te", "start": 2.0, "end": 2.05},
                       {"word": "quiero", "start": 2.05, "end": 2.1},
                       {"word": "mucho", "start": 2.1, "end": 2.2},
                       {"word": "mi", "start": 2.2, "end": 2.25},
                       {"word": "amor", "start": 2.28, "end": 2.3}]}]
    doc = L.build_look_ass(segs, L.LOOKS[look_id], width=1920, height=1080,
                           duration=4, beats=[1.05, 2.1, 2.2])
    for d in _dialogues(doc):
        assert _secs(d.split(",")[2]) > _secs(d.split(",")[1]), d[:80]
    for a, b, dur, d in _t_windows(doc):
        assert 0 <= a < b <= max(dur, 2), (a, b, dur, d)


def test_cuaderno_ring_stays_on_screen():
    segs = [{"text": "te quiero mucho mi amor", "start": 1.0, "end": 3.0}]
    doc = L.build_look_ass(segs, L.LOOKS["cuaderno"], width=1920, height=1080, duration=4)
    rings = [d for d in _dialogues(doc) if "\\p1" in d and "E8322E".lower() in d.lower()
             or ("\\p1" in d and "&H002E32E8" in d)]
    assert rings
    for d in rings:
        assert _secs(d.split(",")[2]) - _secs(d.split(",")[1]) >= 0.55


def test_word_timed_looks_request_forced_alignment():
    for lid in ("pincel", "pop70", "cuaderno", "y2k", "cinetico", "bloque", "arco"):
        assert L.needs_word_timings(lid), lid
    for lid in ("cosmico", "cine", "neon", "chat", "duotono", ""):
        assert not L.needs_word_timings(lid), lid


def test_short_look_background_covers_the_whole_short():
    import pipeline
    doc = pipeline._build_short_ass_doc(
        [{"start": 0.0, "end": 3.0, "text": "lavará sus heridas"}],
        font_path=L.font_path(L.LOOKS["degrade"]), text_case="upper",
        font_scale=1.0, lyric_color="", lyric_sung_color="", text_contrast="medium",
        lyrics_animation="none", line_transition="none", lyric_look="degrade",
        duration=30.0)
    bands = [d for d in _dialogues(doc) if d.startswith("Dialogue: 0,")]
    assert bands and all(d.split(",")[2] == "0:00:30.00" for d in bands)


def test_title_card_is_readable_on_dark_looks():
    import ass_render
    title = ass_render.title_card_lines(
        "Enanitos Verdes", "El País Del No Dormir", 5.0, width=1920, height=1080,
        text_scale=1.0, lyric_font_family="Roboto", artist_font_family="Roboto")
    doc = L.build_look_ass(SEGS, L.LOOKS["chat"], width=1920, height=1080,
                           duration=8.0, title_lines=title)
    titles = [d for d in _dialogues(doc) if d.startswith("Dialogue: 6,")]
    assert titles and all("\\1c&H00FFFFFF&" in t for t in titles)


def test_bg_cache_key_only_changes_for_looks_that_steer_the_background():
    import bg_preview
    base = dict(artist="A", song_title="S", style="oscuro", match_lyrics=True)
    k0 = bg_preview.compute_bg_cache_key(base)
    assert bg_preview.compute_bg_cache_key({**base, "lyric_look": ""}) == k0
    assert bg_preview.compute_bg_cache_key({**base, "lyric_look": "pop70"}) == k0  # no hint
    assert bg_preview.compute_bg_cache_key({**base, "lyric_look": "nope"}) == k0
    assert bg_preview.compute_bg_cache_key({**base, "lyric_look": "arco"}) != k0
    # The /generate recompute and the worker validation use the same key.
    common = dict(artist="A", song_title="S", style="oscuro", movement_style="",
                  effect="", custom_colors="", genre="", concept="",
                  background_hint="", bg_verbatim=False, match_lyrics=True)
    assert (bg_preview.job_bg_cache_key(**common, lyric_look="arco")
            == bg_preview.compute_bg_cache_key({**common, "background_mode": "veo",
                                                "animate_image": False,
                                                "lyric_look": "arco"}))
    assert bg_preview.job_bg_cache_key(**common) == bg_preview.job_bg_cache_key(**common, lyric_look="")


def test_beats_payload_is_computed_once_and_cached(monkeypatch):
    import storage, beat_snap, waveform_compute as wc
    puts = {}
    monkeypatch.setattr(storage, "is_enabled", lambda: True)
    monkeypatch.setattr(storage, "object_exists", lambda k: k in puts)
    monkeypatch.setattr(storage, "download_object",
                        lambda k, dest: (open(dest, "wb").write(puts.get(k, b"audio")) or True))
    monkeypatch.setattr(storage, "put_object_bytes", lambda k, b, ct: puts.__setitem__(k, b))
    calls = []
    monkeypatch.setattr(beat_snap, "detect_beats",
                        lambda p: calls.append(p) or (120.0, [0.5, 1.0123456]))
    first = wc.compute_and_cache_beats("job1", "input/job1.wav")
    assert first == {"bpm": 120.0, "beats": [0.5, 1.012]}
    assert wc.compute_and_cache_beats("job1", "input/job1.wav") == first
    assert len(calls) == 1 and "waveform/job1.beats.json" in puts


def test_neon_frame_stays_inside_the_frame_on_long_script_lines():
    import re
    segs = [{"text": "Pero eso sí, quedó tal cual como cayó", "start": 1, "end": 4},
            {"text": "Su vista se nubló y cayó", "start": 4, "end": 7}]
    for w, h in ((1920, 1080), (1080, 1920)):
        doc = L.build_look_ass(segs, L.LOOKS["neon"], width=w, height=h, duration=8)
        for d in _dialogues(doc):
            if "\\p1" not in d:
                continue
            pos = re.search(r"\\pos\((-?\d+),(-?\d+)\)", d)
            px, py = int(pos.group(1)), int(pos.group(2))
            pts = [int(v) for v in re.findall(r"-?\d+", d.split("\\p1}")[1].split("{")[0])]
            xs, ys = [px + v for v in pts[0::2]], [py + v for v in pts[1::2]]
            assert min(xs) >= -5 and max(xs) <= w + 5, (w, h, min(xs), max(xs))
            assert min(ys) >= -5 and max(ys) <= h + 5, (w, h, min(ys), max(ys))


def test_kinetic_key_word_and_bubble_stay_inside_the_frame():
    import re
    segs = [{"text": "Y prefiero quebrarme a doblarme", "start": 1, "end": 4},
            {"text": "De los diez jefes muertos", "start": 4, "end": 7},
            {"text": "En Villa Las Ranas, nacido con Cristo", "start": 7, "end": 10}]
    doc = L.build_look_ass(segs, L.LOOKS["cinetico"], width=1920, height=1080, duration=11)
    for d in _dialogues(doc):
        m = re.search(r"\\(?:pos|move)\((-?\d+),(-?\d+)", d)
        if m and "\\p1" not in d:
            assert 0 <= int(m.group(1)) <= 1920, d[:90]


@pytest.mark.parametrize("width,height", [(1920, 1080), (1080, 1920)])
def test_perspectiva_floor_stays_readable_and_inside_the_frame(width, height):
    # At \frx48 the far rows collapsed into unreadable slivers and long
    # lines slid off the bottom (Rosa de Fogo demo, Nov 2026).
    long_line = [{"text": "Já tomou conta do meu peito aqui é o seu lugar",
                  "start": 0.0, "end": 4.6}]
    doc = L.build_look_ass(long_line, L.LOOKS["perspectiva"], width=width,
                           height=height, duration=5.0)
    floor = [d for d in _dialogues(doc) if "\\frx" in d]
    assert floor
    for d in floor:
        tilt = int(re.search(r"\\frx(\d+)", d).group(1))
        assert tilt <= 32
        y_end = int(re.search(r"\\move\(\d+,\d+,\d+,(\d+)", d).group(1))
        assert y_end <= height * 0.5


# Incidente 11-nov-2026: una línea SIN `words` (interjección corta de una letra
# oficial, o línea que el anclado repuso por interpolación) tiene que verse en
# todos los looks palabra por palabra: el renderer sintetiza el timing por
# palabra dentro de la ventana de la línea. (Las `words` que caen FUERA de la
# ventana se ocultan a propósito — ver test_late_alignment_does_not_show_a_
# word_at_the_line_start en test_editorial_looks.py.)
_WORDLESS = [
    {"text": "Frase sintetica de apertura", "start": 1.0, "end": 3.0,
     "words": [{"word": "Frase", "start": 1.0, "end": 1.4},
               {"word": "sintetica", "start": 1.4, "end": 2.0},
               {"word": "de", "start": 2.0, "end": 2.2},
               {"word": "apertura", "start": 2.2, "end": 2.9}]},
    {"text": "Uh oh uh oh", "start": 3.2, "end": 4.4},
    {"text": "Cierre inventado del fragmento", "start": 4.6, "end": 6.5},
]


def _events_in(doc, lo, hi):
    out = []
    for d in _dialogues(doc):
        if "\\p1" in d:
            continue
        _, start, end = d.split(",")[:3]
        if lo - 0.05 <= _secs(start) and _secs(end) <= hi + 0.01:
            out.append(d)
    return out


@pytest.mark.parametrize("variant", ["absent", "empty"])
@pytest.mark.parametrize(
    "look_id",
    sorted(k for k, v in L.LOOKS.items() if v.layout in L.WORD_TIMED_LAYOUTS),
)
def test_word_timed_looks_show_a_line_without_words(look_id, variant):
    segs = [dict(s) for s in _WORDLESS]
    if variant == "empty":
        segs[1]["words"] = []
    doc = L.build_look_ass(segs, L.LOOKS[look_id], width=1920, height=1080,
                           duration=8.0)
    inside = _events_in(doc, segs[1]["start"], segs[1]["end"])
    assert inside, f"{look_id}/{variant}: la línea sin words no se dibuja"


def test_word_timings_synthesize_inside_the_window_for_a_line_without_words():
    import ass_render as A
    out = A._word_timings("Uh oh uh oh", 3.2, 4.4, None)
    assert [w["word"] for w in out] == ["Uh", "oh", "uh", "oh"]
    assert out[0]["start"] == pytest.approx(3.2)
    assert out[-1]["end"] == pytest.approx(4.4)
    assert all(a["end"] <= b["start"] + 1e-9 for a, b in zip(out, out[1:]))


def test_perspectiva_long_line_fits_five_rows_in_portrait():
    # 9:16 broke "Que um sentimento assim tão forte vinha pra ficar" into 7
    # rows and the last word ran off the bottom; long lines now shrink to
    # five rows, short lines and 16:9 keep the base size.
    long_line = [{"text": "Que um sentimento assim tão forte vinha pra ficar",
                  "start": 0.0, "end": 4.0}]
    short_line = [{"text": "Minha rosa de fogo", "start": 0.0, "end": 3.0}]

    def floor(segs, width, height):
        doc = L.build_look_ass(segs, L.LOOKS["perspectiva"], width=width,
                               height=height, duration=5.0)
        d = [x for x in _dialogues(doc) if "\\frx" in x][0]
        fs = int(re.search(r"\\fs(\d+)\\frx", d).group(1))
        rows = d.split("}", 1)[1].count("\\N") + 1
        return fs, rows

    fs_long, rows_long = floor(long_line, 1080, 1920)
    fs_short, _ = floor(short_line, 1080, 1920)
    fs_wide, _ = floor(long_line, 1920, 1080)
    assert rows_long <= 5
    assert fs_long < fs_short
    assert fs_long >= int(fs_short * 0.6)
    assert fs_wide == fs_short
