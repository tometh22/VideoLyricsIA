"""Gate B shadow preflight: timings, profiles, cap height, line breaks.

The gate measures. It does not rewrite ASS and it does not drop a look.
"""
import os

import pytest

import ass_render
import client_aesthetic_profiles as profiles
import lyric_looks as L
import quality_gate_v1 as qg
import visual_preflight as vp


def _ass(body, font="Montserrat", fs=80):
    return (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Lyric,{font},{fs},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,"
        "0,0,0,0,100,100,0,0,1,2,2,5,20,20,0,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        + body
    )


def _by(report, code):
    return [f for f in report["findings"] if f["reason_code"] == code]


def test_font_size_norm_comes_from_the_measured_caps():
    # These literals are the libass measurements the renderer already shipped.
    # Deriving the factors must not move a single preview or render pixel.
    assert ass_render._FONT_SIZE_NORM == {
        "montserrat": 1.0,
        "poppins": 1.159,
        "oswald": 0.962,
        "anton": 0.927,
        "jost": 0.911,
        "roboto": 0.85,
        "bebas neue": 0.85,
        "outfit": 0.810,
    }
    assert ass_render.measured_cap_height_px("poppins", 110) == pytest.approx(44)
    assert ass_render.measured_cap_height_px("no-such-face", 80) is None


def test_word_timings_expose_aligned_synthesized_and_empty():
    raw = [{"word": "hola", "start": 1.0, "end": 1.4},
           {"word": "mundo", "start": 1.5, "end": 2.0}]
    timings, source = ass_render.word_timings_with_source("hola mundo", 1.0, 2.0, raw)
    assert source == "aligned" and timings[0]["start"] == pytest.approx(1.0)
    timings, source = ass_render.word_timings_with_source("nuevo texto", 1.0, 2.0, raw)
    assert source == "synthesized" and timings[-1]["end"] == pytest.approx(2.0)
    # The list the renderer paints is the same object the source wrapper returns.
    assert ass_render._word_timings("nuevo texto", 1.0, 2.0, raw) == timings
    foreign = [{"word": "hola", "start": 10.0, "end": 11.0},
               {"word": "mundo", "start": 11.0, "end": 12.0}]
    empty, source = ass_render.word_timings_with_source("hola mundo", 1.0, 2.0, foreign)
    assert empty == [] and source == "empty"


def test_phrase_looks_are_not_word_timed_and_glowing_looks_stay():
    assert L.shows_phrase_ahead(L.LOOKS["cine"])
    assert L.shows_phrase_ahead(L.LOOKS["neon"])
    assert not L.shows_phrase_ahead(L.LOOKS["mn_folklore"])
    assert not L.shows_phrase_ahead(L.LOOKS["una_por_una"])
    assert L.LOOKS["neon"].motion == "neon"
    assert L.LOOKS["cine"].glow == 6


def test_states_never_promote_error_or_not_evaluated_to_pass():
    assert qg.normalize_state("nope") == "ERROR"
    assert qg.normalize_state("PASS") == "PASS"
    assert qg.worst_state(["PASS", "NOT_EVALUATED"]) == "NOT_EVALUATED"
    assert qg.worst_state(["NOT_EVALUATED", "WARN"]) == "WARN"
    assert qg.worst_state(["WARN", "ERROR"]) == "ERROR"
    assert qg.worst_state([]) == "NOT_EVALUATED"
    assert qg.worst_state(["REVIEW"]) == "REVIEW"


def test_early_onset_warns_at_150ms_and_reviews_at_300ms():
    mild = _ass("Dialogue: 2,0:00:04.65,0:00:05.00,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}palabra\n")
    report = vp.run_visual_preflight(
        mild, [{"text": "palabra", "start": 4.85, "end": 4.98,
                "words": [{"word": "palabra", "start": 4.85, "end": 4.98}]}],
        look=L.LOOKS["mn_folklore"], animation="none", case_fn=str.upper,
    )
    mild_hits = _by(report, "early_word_onset")
    assert mild_hits and mild_hits[0]["state"] == "WARN"
    assert mild_hits[0]["evidence"]["early_ms"] == 200

    severe = _ass("Dialogue: 2,0:00:04.50,0:00:05.00,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}palabra\n")
    report = vp.run_visual_preflight(
        severe, [{"text": "palabra", "start": 4.85, "end": 4.98,
                  "words": [{"word": "palabra", "start": 4.85, "end": 4.98}]}],
        look=L.LOOKS["mn_folklore"], animation="none", case_fn=str.upper,
    )
    severe_hits = _by(report, "early_word_onset")
    assert severe_hits and severe_hits[0]["state"] == "REVIEW"
    assert report["state"] == "REVIEW"


def _enter_exit(word, start, exit_at, end):
    """Entrance plus the exit fade, the way a word-timed look paints one word."""
    return (
        f"Dialogue: 2,{_ts(start)},{_ts(exit_at)},Lyric,,0,0,0,,{{\\pos(960,540)\\fs80}}{word}\n"
        f"Dialogue: 2,{_ts(exit_at)},{_ts(end)},Lyric,,0,0,0,,"
        f"{{\\pos(960,540)\\fs80\\t(0,200,\\alpha&HFF&)}}{word}\n"
    )


def _ts(seconds):
    cs = int(round(seconds * 100))
    s, cs = divmod(cs, 100)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def test_repeated_words_keep_their_own_onset():
    # "no" at 1 s and "no" at 3 s. Merging both into one span that starts
    # at 1 s used to call the second one two seconds early.
    body = _enter_exit("no", 1.00, 1.40, 1.80) + _enter_exit("no", 3.00, 3.40, 3.80)
    report = vp.run_visual_preflight(
        _ass(body),
        [{"text": "no no", "start": 1.0, "end": 3.9,
          "words": [{"word": "no", "start": 1.0, "end": 1.4},
                    {"word": "no", "start": 3.0, "end": 3.4}]}],
        look=L.LOOKS["mn_folklore"], animation="none", case_fn=str.upper,
    )
    assert not _by(report, "early_word_onset")
    assert not _by(report, "exit_before_vocal")
    assert not _by(report, "word_not_visible")


def test_a_missing_repeat_is_still_a_review():
    body = _enter_exit("no", 1.00, 1.40, 1.80)
    report = vp.run_visual_preflight(
        _ass(body),
        [{"text": "no no", "start": 1.0, "end": 3.9,
          "words": [{"word": "no", "start": 1.0, "end": 1.4},
                    {"word": "no", "start": 3.0, "end": 3.4}]}],
        look=L.LOOKS["mn_folklore"], animation="none", case_fn=str.upper,
    )
    missing = _by(report, "word_not_visible")
    assert missing and missing[0]["state"] == "REVIEW"
    assert not _by(report, "early_word_onset")


def test_abutting_events_count_as_one_visible_word():
    # The next word starts at the instant the previous one ends, and a
    # word's exit starts when its entrance ends. Neither boundary is two
    # words on screen.
    body = (
        _enter_exit("hola", 1.00, 1.40, 1.80)
        + _enter_exit("mundo", 1.80, 2.20, 2.60)
        + _enter_exit("lindo", 2.60, 3.00, 3.40)
    )
    report = vp.run_visual_preflight(
        _ass(body),
        [{"text": "hola mundo lindo", "start": 1.0, "end": 3.5,
          "words": [{"word": "hola", "start": 1.0, "end": 1.4},
                    {"word": "mundo", "start": 1.8, "end": 2.2},
                    {"word": "lindo", "start": 2.6, "end": 3.0}]}],
        look=L.LOOKS["mn_folklore"], animation="none", case_fn=str.upper,
        context={"tenant_id": "universal_argentina"},
    )
    count = _by(report, "visible_word_count")[0]
    assert count["evidence"]["simultaneous_words"] == 1
    prefs = _by(report, "single_word_context")
    assert prefs and prefs[0]["state"] == "WARN"


def test_words_that_share_the_screen_count_as_two():
    body = (
        "Dialogue: 2,0:00:01.00,0:00:02.50,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}hola\n"
        "Dialogue: 2,0:00:02.00,0:00:03.00,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}mundo\n"
    )
    report = vp.run_visual_preflight(
        _ass(body),
        [{"text": "hola mundo", "start": 1.0, "end": 3.0,
          "words": [{"word": "hola", "start": 1.0, "end": 1.6},
                    {"word": "mundo", "start": 2.0, "end": 2.8}]}],
        look=L.LOOKS["mn_folklore"], animation="none", case_fn=str.upper,
    )
    count = _by(report, "visible_word_count")[0]
    assert count["evidence"]["simultaneous_words"] == 2


def test_phrase_ahead_is_not_an_early_word(monkeypatch):
    # cine paints the whole line at the approved start. Later words are
    # supposed to be on screen before they are sung.
    seg = {"text": "cae la lluvia", "start": 2.0, "end": 5.0,
           "words": [{"word": "cae", "start": 2.0, "end": 2.4},
                     {"word": "la", "start": 3.2, "end": 3.4},
                     {"word": "lluvia", "start": 4.4, "end": 4.9}]}
    doc = L.build_look_ass([seg], L.LOOKS["cine"], width=1920, height=1080, duration=6.0)
    report = vp.run_visual_preflight(doc, [seg], look=L.LOOKS["cine"], case_fn=str.upper)
    assert not _by(report, "early_word_onset")
    assert any(f["evidence"].get("phrase_ahead") for f in report["findings"])


def test_overlap_over_100ms_is_a_review_and_chat_is_not():
    body = (
        "Dialogue: 2,0:00:01.00,0:00:02.00,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}primera voz\n"
        "Dialogue: 2,0:00:01.50,0:00:03.00,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}segunda entrada\n"
    )
    report = vp.run_visual_preflight(
        _ass(body),
        [{"text": "primera voz", "start": 1.0, "end": 2.0},
         {"text": "segunda entrada", "start": 1.5, "end": 3.0}],
        look=L.LOOKS["mn_folklore"], case_fn=str.upper,
    )
    hits = _by(report, "visual_overlap")
    assert hits and hits[0]["state"] == "REVIEW"
    assert hits[0]["evidence"]["overlap_ms"] >= 100

    chat = vp.run_visual_preflight(
        _ass(body),
        [{"text": "primera voz", "start": 1.0, "end": 2.0},
         {"text": "segunda entrada", "start": 1.5, "end": 3.0}],
        look=L.LOOKS["chat"], case_fn=str.upper,
    )
    assert not _by(chat, "visual_overlap")
    assert _by(chat, "intentional_overlap")[0]["state"] == "PASS"


def test_zero_and_negative_durations_are_not_a_pass():
    body = (
        "Dialogue: 2,0:00:01.00,0:00:01.00,Lyric,,0,0,0,,{\\fs80}cero\n"
        "Dialogue: 2,0:00:03.00,0:00:02.00,Lyric,,0,0,0,,{\\fs80}negativo\n"
    )
    report = vp.run_visual_preflight(
        _ass(body),
        [{"text": "cero", "start": 1.0, "end": 2.0},
         {"text": "negativo", "start": 2.0, "end": 3.0}],
        case_fn=str.upper,
    )
    assert _by(report, "zero_duration")[0]["state"] == "REVIEW"
    assert _by(report, "negative_duration")[0]["state"] == "REVIEW"
    assert report["state"] == "REVIEW"


def test_synthetic_clock_is_a_warning_on_a_word_timed_look():
    seg = {"text": "carnavalito para cantar", "start": 1.0, "end": 4.0}
    doc = L.build_look_ass([seg], L.LOOKS["mn_folklore"], width=1920, height=1080, duration=5.0)
    report = vp.run_visual_preflight(doc, [seg], look=L.LOOKS["mn_folklore"], case_fn=str.upper)
    hits = _by(report, "synthetic_word_timings")
    assert hits and hits[0]["state"] == "WARN"
    assert hits[0]["evidence"]["affects_placement"] is True
    assert hits[0]["schema"] == "genly.quality_gate.v1"
    assert hits[0]["incremental_cost_usd"] == 0.0


def test_mn_late_word_is_inside_the_warn_line_after_the_fix():
    sung = 4.85
    seg = {"text": "palabra", "start": 1.0, "end": 5.0,
           "words": [{"word": "palabra", "start": sung, "end": 4.98}]}
    for look_id in ("mn_folklore", "mn_zamba"):
        doc = L.build_look_ass([seg], L.LOOKS[look_id], width=1920, height=1080, duration=6.0)
        report = vp.run_visual_preflight(
            doc, [seg], look=L.LOOKS[look_id], case_fn=str.upper,
            context={"tenant_id": "universal_argentina", "job_id": "5d2e03f29a97"},
        )
        assert not _by(report, "early_word_onset")
        assert not _by(report, "exit_before_vocal")
        assert not _by(report, "visual_overlap")


def test_cap_height_uses_cap_per_fs_including_the_secondary_line():
    body = "Dialogue: 2,0:00:01.00,0:00:04.00,Lyric,,0,0,0,,{\\pos(960,540)\\fs18}cae la\\N{\\fs90}lluvia\n"
    seg = [{"text": "cae la lluvia", "start": 1.0, "end": 4.0}]
    report = vp.run_visual_preflight(_ass(body), seg, look=L.LOOKS["cine"], case_fn=str.upper)
    count = _by(report, "visible_word_count")[0]
    words = count["evidence"]["words"]
    path = vp._resolve_font(vp._font_index(), "Montserrat", "")
    cap = L.cap_per_fs(path)
    by_text = {w["text"].lower(): w for w in words}
    assert by_text["cae"]["role"] == "secondary"
    assert by_text["cae"]["cap_px"] == pytest.approx(cap * 18, abs=0.05)
    assert by_text["lluvia"]["role"] == "primary"
    assert by_text["lluvia"]["cap_px"] == pytest.approx(cap * 90, abs=0.05)
    assert count["evidence"]["simultaneous_words"] >= 3


def test_offscreen_position_is_a_review_and_the_centre_is_safe():
    off = _ass("Dialogue: 2,0:00:01.00,0:00:02.00,Lyric,,0,0,0,,{\\pos(-40,540)\\fs80}fuera\n")
    report = vp.run_visual_preflight(
        off, [{"text": "fuera", "start": 1.0, "end": 2.0}], case_fn=str.upper,
    )
    assert _by(report, "offscreen")[0]["state"] == "REVIEW"
    centre = _ass("Dialogue: 2,0:00:01.00,0:00:02.00,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}centro\n")
    ok = vp.run_visual_preflight(
        centre, [{"text": "centro", "start": 1.0, "end": 2.0}], case_fn=str.upper,
    )
    assert _by(ok, "inside_safe_area")[0]["state"] == "PASS"


def test_line_break_reflow_from_two_lines_to_one():
    body = (
        "Dialogue: 2,0:00:01.00,0:00:02.00,Lyric,,0,0,0,,{\\pos(960,400)\\fs70}cae la lluvia\\N{\\fs70}sobre el mar\n"
        "Dialogue: 2,0:00:02.00,0:00:03.50,Lyric,,0,0,0,,{\\pos(960,540)\\fs70}cae la lluvia sobre el mar\n"
    )
    report = vp.run_visual_preflight(
        _ass(body),
        [{"text": "cae la lluvia sobre el mar", "start": 1.0, "end": 3.5}],
        look=L.LOOKS["cine"], case_fn=str.upper,
    )
    hits = _by(report, "line_break_reflow")
    assert hits and hits[0]["state"] == "REVIEW"
    assert sorted(set(hits[0]["evidence"]["break_counts"])) == [1, 2]


def test_argentina_penalizes_glow_as_warn_and_keeps_the_look():
    before = (L.LOOKS["neon"].id, L.LOOKS["neon"].motion, L.LOOKS["cine"].glow)
    report = vp.run_visual_preflight(
        _ass("Dialogue: 2,0:00:01.00,0:00:02.00,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}hola mundo lindo\n"),
        [{"text": "hola mundo lindo", "start": 1.0, "end": 2.0}],
        look=L.LOOKS["neon"], case_fn=str.upper,
        context={"tenant_id": "universal_argentina"},
    )
    prefs = [f for f in report["findings"] if f["category"] == "aesthetic_profile"]
    assert prefs and all(f["state"] == "WARN" for f in prefs)
    assert any(f["reason_code"] in ("strong_glow", "neon_look") for f in prefs)
    assert (L.LOOKS["neon"].id, L.LOOKS["neon"].motion, L.LOOKS["cine"].glow) == before
    assert "neon" in L.LOOKS


def test_chile_prefers_sans_and_medium_bold_without_banning_the_look():
    report = vp.run_visual_preflight(
        _ass("Dialogue: 2,0:00:01.00,0:00:02.00,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}hola\n"),
        [{"text": "hola", "start": 1.0, "end": 2.0}],
        look=L.LOOKS["cine"], case_fn=str.upper,
        context={"country": "chile", "job_id": "1d16d877ecc4"},
    )
    prefs = [f for f in report["findings"] if f["category"] == "aesthetic_profile"]
    assert any(f["reason_code"] == "not_clean_sans" and f["state"] == "WARN" for f in prefs)
    assert L.LOOKS["cine"].font_file == "Marcellus-Regular.ttf"


def test_missing_profile_is_not_evaluated():
    report = vp.run_visual_preflight(
        _ass("Dialogue: 2,0:00:01.00,0:00:02.00,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}hola\n"),
        [{"text": "hola", "start": 1.0, "end": 2.0}],
        case_fn=str.upper, context={},
    )
    hit = _by(report, "no_client_profile")[0]
    assert hit["state"] == "NOT_EVALUATED"
    assert report["state"] != "PASS"


def test_profile_resolution_by_tenant_and_campaign():
    assert profiles.resolve_profile({"tenant_id": "universal_chile"}).id == "umg_chile"
    assert profiles.resolve_profile({"tenant_id": "universal_argentina"}).id == "umg_argentina"
    assert profiles.resolve_profile({"campaign_name": "Música Nuestra"}).id == "umg_argentina"
    assert profiles.resolve_profile({"country": "chile", "campaign_name": "Música Nuestra"}).id == "umg_chile"
    assert profiles.resolve_profile({}) is None
    custom = profiles.AestheticProfile(id="custom_campaign", prefer_neutral_colors=True)
    profiles.register_profile(custom)
    assert profiles.resolve_profile({"profile_id": "custom_campaign"}) is custom


def test_kill_switch_is_not_a_pass(monkeypatch):
    monkeypatch.setenv("GENLY_QUALITY_GATE_B", "0")
    report = vp.run_visual_preflight(
        _ass("Dialogue: 2,0:00:01.00,0:00:02.00,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}hola\n"),
        [{"text": "hola", "start": 1.0, "end": 2.0}],
        case_fn=str.upper,
    )
    assert report["state"] == "NOT_EVALUATED"
    assert report["findings"][0]["reason_code"] == "kill_switch"
    assert all(f["state"] != "PASS" for f in report["findings"])


def test_a_detector_exception_is_error_not_pass(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("detector blew up")

    monkeypatch.setattr(vp, "_b_ass", boom)
    report = vp.run_visual_preflight(
        _ass("Dialogue: 2,0:00:01.00,0:00:02.00,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}hola\n"),
        [{"text": "hola", "start": 1.0, "end": 2.0}],
        case_fn=str.upper,
    )
    assert report["state"] == "ERROR"
    assert any(f["state"] == "ERROR" and f["reason_code"] == "detector_error" for f in report["findings"])


def test_a_word_that_vanishes_before_the_vocal_ends_is_a_review():
    body = "Dialogue: 2,0:00:01.00,0:00:01.20,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}palabra\n"
    report = vp.run_visual_preflight(
        _ass(body),
        [{"text": "palabra", "start": 1.0, "end": 1.6,
          "words": [{"word": "palabra", "start": 1.0, "end": 1.50}]}],
        look=L.LOOKS["mn_folklore"], animation="none", case_fn=str.upper,
    )
    hits = _by(report, "early_disappearance")
    assert hits and hits[0]["state"] == "REVIEW"
    assert hits[0]["evidence"]["early_ms"] >= 100


def test_an_exit_that_starts_before_the_note_is_a_review():
    body = (
        "Dialogue: 2,0:00:01.00,0:00:02.00,Lyric,,0,0,0,,"
        "{\\pos(960,540)\\fs80\\t(0,200,\\alpha&HFF&)}palabra\n"
    )
    report = vp.run_visual_preflight(
        _ass(body),
        [{"text": "palabra", "start": 1.40, "end": 1.90,
          "words": [{"word": "palabra", "start": 1.40, "end": 1.80}]}],
        look=L.LOOKS["mn_folklore"], animation="none", case_fn=str.upper,
    )
    hits = _by(report, "exit_before_vocal")
    assert hits and hits[0]["state"] == "REVIEW"


def test_killing_one_detector_is_not_a_pass(monkeypatch):
    monkeypatch.setenv("GENLY_QUALITY_GATE_B_ASS", "off")
    report = vp.run_visual_preflight(
        _ass("Dialogue: 2,0:00:01.00,0:00:02.00,Lyric,,0,0,0,,{\\pos(960,540)\\fs80}hola\n"),
        [{"text": "hola", "start": 1.0, "end": 2.0}],
        case_fn=str.upper,
    )
    killed = [f for f in report["findings"] if f["evidence"].get("detector") == "B_ASS"]
    assert killed and killed[0]["state"] == "NOT_EVALUATED"
    assert killed[0]["reason_code"] == "kill_switch"
    assert report["state"] != "PASS"


def _import_pipeline():
    """The hook lives in pipeline.py. A lean test env has no moviepy or
    librosa; those libraries are not on this path, so stub them and import."""
    import sys
    import types
    try:
        import pipeline
        return pipeline
    except ModuleNotFoundError:
        sys.modules.pop("pipeline", None)
    if "moviepy" not in sys.modules:
        editor = types.ModuleType("moviepy.editor")
        for name in ("AudioFileClip", "ColorClip", "CompositeVideoClip",
                     "TextClip", "VideoClip", "VideoFileClip"):
            setattr(editor, name, type(name, (), {}))
        config = types.ModuleType("moviepy.config")
        config.change_settings = lambda settings: None
        moviepy = types.ModuleType("moviepy")
        sys.modules["moviepy"] = moviepy
        sys.modules["moviepy.config"] = config
        sys.modules["moviepy.editor"] = editor
    if "librosa" not in sys.modules:
        librosa = types.ModuleType("librosa")
        librosa.load = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("stub"))
        librosa.feature = types.SimpleNamespace(rms=lambda **k: [[0.0]])
        sys.modules["librosa"] = librosa
    import pipeline
    return pipeline


def test_shadow_hook_writes_an_error_and_does_not_raise(monkeypatch, tmp_path):
    pipeline = _import_pipeline()

    def boom(*_a, **_k):
        raise RuntimeError("no render change")

    monkeypatch.setattr(vp, "run_visual_preflight", boom)
    ass_path = tmp_path / "lyrics.ass"
    ass_path.write_text("Dialogue: 0,0:00:00.00,0:00:01.00,Lyric,,0,0,0,,hola\n", encoding="utf-8")
    pipeline._shadow_visual_preflight(
        ass_path.read_text(encoding="utf-8"), str(ass_path), [], None,
        width=1920, height=1080, font_path="", animation="none", text_case="upper",
        context={"job_id": "abc"},
    )
    sidecar = (tmp_path / "quality_gate_b.json").read_text(encoding="utf-8")
    assert '"state": "ERROR"' in sidecar or '"state":"ERROR"' in sidecar.replace(" ", "")


def test_render_calls_the_preflight_before_ffmpeg():
    src = open(os.path.join(os.path.dirname(__file__), "..", "pipeline.py"), encoding="utf-8").read()
    fn = src[src.index("def _render_lyrics_ass"):src.index("def generate_lyric_video")]
    assert fn.index("_shadow_visual_preflight") < fn.index('"+faststart"')
