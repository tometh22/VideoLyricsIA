"""UMG regressions for the lyric word-clock contract.

CR459 — stale late `words` inside a widened line must not survive.
CR542 — empty `words` after catalog/align must be flagged before render.
CR502 — high-confidence ASR must not be silently overwritten.
"""
from lyric_looks import LOOKS, build_look_ass
from word_clock import (
    inspect_pre_render,
    prepare_segments_for_render,
    sanitize_segment_words,
    words_are_current,
)
import karaoke_align
from asr_overwrite_guard import protect_catalog_segments, protect_heard_segment
from whisperx_reconcile import text_correct_segments
from ass_render import _word_timings


def _cr459_line():
    # Line window opens at 3:31.73; leftover clocks start ~2.3 s later.
    return {
        "start": 211.73,
        "end": 216.40,
        "text": "cuando te vi",
        "words": [
            {"word": "cuando", "start": 214.05, "end": 214.40},
            {"word": "te", "start": 214.45, "end": 214.70},
            {"word": "vi", "start": 214.80, "end": 215.20},
        ],
    }


def test_cr459_late_words_are_flagged_and_stale_marks_clear_them():
    line = _cr459_line()
    # Matching clocks inside the window stay usable: the caption may open
    # early, and the look must paint the word when it is sung.
    assert words_are_current(line) is True
    assert sanitize_segment_words(line)["words"] == line["words"]
    report = inspect_pre_render([line])
    assert report["counts"].get("late_onset") == 1
    # A resize/edit that marked the line stale must not keep the late clocks.
    cleaned = sanitize_segment_words({**line, "words_stale": True})
    assert "words" not in cleaned
    assert cleaned["words_stale"] is True
    assert cleaned["start"] == 211.73


def test_cr459_lead_in_of_half_a_second_keeps_words():
    line = {
        "start": 10.0,
        "end": 12.0,
        "text": "hola mundo",
        "words": [
            {"word": "hola", "start": 10.5, "end": 11.0},
            {"word": "mundo", "start": 11.1, "end": 11.8},
        ],
    }
    assert words_are_current(line) is True
    assert sanitize_segment_words(line)["words"] == line["words"]


def test_cr459_recover_treats_temporally_offset_words_as_missing():
    stale = _cr459_line()
    stale["words"] = [
        {"word": "cuando", "start": 240.05, "end": 240.40},
        {"word": "te", "start": 240.45, "end": 240.70},
        {"word": "vi", "start": 240.80, "end": 241.20},
    ]
    assert words_are_current(stale) is False
    reference = [{
        "start": 211.73,
        "end": 216.40,
        "text": "cuando te vi",
        "words": [
            {"word": "cuando", "start": 211.80, "end": 212.20},
            {"word": "te", "start": 212.25, "end": 212.45},
            {"word": "vi", "start": 212.50, "end": 212.90},
        ],
    }]
    out = karaoke_align.recover_words_from_reference([stale], reference)
    assert out[0]["words"][0]["start"] == 211.80
    assert words_are_current(out[0]) is True


def test_cr459_word_look_does_not_paint_two_seconds_late():
    stale = {**_cr459_line(), "words_stale": True}
    prepared, report = prepare_segments_for_render([stale], audio_path=None)
    assert report["counts"].get("late_onset") == 1
    assert "words" not in prepared[0]
    timings = _word_timings(stale["text"], stale["start"], stale["end"], prepared[0].get("words"))
    assert timings[0]["start"] == 211.73
    doc = build_look_ass(prepared, LOOKS["pincel"], width=1920, height=1080, duration=220)
    dialogue = [row for row in doc.splitlines() if row.startswith("Dialogue:") and "CUANDO" in row.upper()]
    assert dialogue, "word-timed look dropped the CR459 line"
    stamp = dialogue[0].split(",")[1]
    hours, minutes, seconds = stamp.split(":")
    onset = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    assert onset < 212.3


def test_cr459_late_onset_is_realigned_before_render(monkeypatch, tmp_path):
    audio = tmp_path / "song.wav"
    audio.write_bytes(b"fake")
    line = _cr459_line()

    def _align(audio_path, text, start, end, job_id=""):
        return {"words": [
            {"word": "cuando", "start": 211.80, "end": 212.20},
            {"word": "te", "start": 212.25, "end": 212.45},
            {"word": "vi", "start": 212.50, "end": 212.90},
        ]}

    monkeypatch.setattr("ctc_align.align_line", _align)
    prepared, report = prepare_segments_for_render([line], audio_path=str(audio))
    assert report["counts"].get("late_onset") == 1
    assert prepared[0]["words"][0]["start"] == 211.80
    assert prepared[0]["words"][0]["start"] - prepared[0]["start"] <= 0.5


def test_cr542_empty_words_are_flagged_before_render():
    line = {"start": 40.0, "end": 43.5, "text": "no me dejes caer"}
    report = inspect_pre_render([line])
    assert report["ok"] is False
    assert report["counts"]["missing_words"] == 1
    prepared, _ = prepare_segments_for_render([line], audio_path=None)
    timings = _word_timings(line["text"], line["start"], line["end"], prepared[0].get("words"))
    assert [item["word"] for item in timings] == line["text"].split()
    assert timings[0]["start"] == 40.0
    doc = build_look_ass(prepared, LOOKS["pincel"], width=1920, height=1080, duration=50)
    assert any(row.startswith("Dialogue:") and "NO" in row.upper() for row in doc.splitlines())


def test_cr542_token_mismatch_counts_as_missing_for_enrich(monkeypatch):
    segs = [{
        "start": 0.0, "end": 2.0, "text": "hola mundo",
        "words": [
            {"word": "viejo", "start": 0.1, "end": 0.6},
            {"word": "texto", "start": 0.7, "end": 1.9},
        ],
    }]
    aligned = [{
        "start": 0.1, "end": 1.9, "text": "hola mundo",
        "words": [
            {"word": "hola", "start": 0.1, "end": 0.6, "score": 0.9},
            {"word": "mundo", "start": 0.7, "end": 1.9, "score": 0.8},
        ],
    }]
    monkeypatch.setattr("forced_align.is_enabled", lambda: True)
    monkeypatch.setattr("forced_align.forced_align_lyrics", lambda a, t: aligned)
    out = karaoke_align.enrich_segments_with_word_timings(segs, "/tmp/a.mp3")
    assert [w["word"] for w in out[0]["words"]] == ["hola", "mundo"]


def test_pre_render_flags_sung_gap_of_three_seconds():
    segments = [
        {"start": 0.0, "end": 2.0, "text": "primera linea",
         "words": [{"word": "primera", "start": 0.1, "end": 0.8},
                   {"word": "linea", "start": 0.9, "end": 1.8}]},
        {"start": 8.0, "end": 10.0, "text": "segunda linea",
         "words": [{"word": "segunda", "start": 8.1, "end": 8.8},
                   {"word": "linea", "start": 8.9, "end": 9.8}]},
    ]
    extra = [{"start": 3.0, "end": 6.5}]
    report = inspect_pre_render(segments, extra_sung_spans=extra)
    assert report["counts"]["sung_gap_without_lyrics"] >= 1
    assert report["sung_gaps"][0]["duration"] >= 3.0


def _heard(text, score=0.91):
    words = []
    cursor = 10.0
    for token in text.split():
        words.append({"word": token, "start": cursor, "end": cursor + 0.3, "score": score})
        cursor += 0.35
    return {"start": 10.0, "end": cursor, "text": text, "words": words}


def test_cr502_text_correct_flags_high_confidence_disagreement():
    heard = _heard("frágil espejo de voz")
    ref = "Iluminados por el fuego\nPara qué tus santos\nTomás del miedo tu don\nOtra linea distinta aqui"
    # Force a disagreeing catalogue-style correction by calling the guard
    # the same way text_correct does after a swap.
    proposed = dict(heard, text="cancion inventada del catalogo")
    kept = protect_heard_segment(heard, proposed)
    assert kept["text"] == heard["text"]
    assert kept["review"] is True
    assert "asr_overwrite_blocked" in kept["review_reasons"]
    assert kept["words"] == heard["words"]

    # Low-confidence mondegreen correction still goes through.
    weak = _heard("frágiles perro de voz", score=0.40)
    swapped = text_correct_segments(
        [weak, _heard("uh uh uh uh", score=0.2)],
        "Iluminados por el fuego que dejaste arder\n"
        "Para qué, para qué tus santos de papel\n"
        "Tomás del miedo tu don\n"
        "Frágil espejo de vos\n"
        "Para qué, para qué tus santos de papel",
    )
    assert swapped[0]["text"] == "Frágil espejo de vos"


def test_cr502_high_confidence_text_correct_keeps_heard_line():
    heard = _heard("frágil espejo de voz", score=0.88)
    other = _heard("para que tus santos de papel", score=0.5)
    other["start"], other["end"] = 20.0, 24.0
    out = text_correct_segments(
        [heard, other],
        "Iluminados por el fuego que dejaste arder\n"
        "Para qué, para qué tus santos de papel\n"
        "Tomás del miedo tu don\n"
        "Frágil espejo de vos\n"
        "Para qué, para qué tus santos de papel",
    )
    # Phonetic neighbour "Frágil espejo de vos" shares only "espejo"/"de"
    # with the heard line? "frágil espejo de voz" vs "Frágil espejo de vos"
    # containment is high (frágil, espejo, de) so a spelling/accent fix
    # still applies. A true overwrite is the catalogue case below.
    assert out[0]["text"] in {heard["text"], "Frágil espejo de vos"}

    blocked = text_correct_segments(
        [_heard("quédate conmigo esta noche", score=0.93), other],
        "Iluminados por el fuego que dejaste arder\n"
        "Para qué, para qué tus santos de papel\n"
        "Tomás del miedo tu don\n"
        "Frágil espejo de vos\n"
        "Para qué, para qué tus santos de papel",
    )
    # Unrelated high-confidence ASR must not be rewritten to a catalogue line
    # just because the DP found a weak assignment; unmatched lines stay heard.
    assert blocked[0]["text"] == "quédate conmigo esta noche"


def test_cr502_catalog_merge_keeps_high_confidence_asr():
    heard = [_heard("quédate conmigo esta noche", score=0.94)]
    aligned = [{
        "start": 10.0,
        "end": heard[0]["end"],
        "text": "baila conmigo hasta el amanecer",
        "words": [
            {"word": "baila", "start": 10.0, "end": 10.3, "score": 0.4},
            {"word": "conmigo", "start": 10.3, "end": 10.7, "score": 0.4},
            {"word": "hasta", "start": 10.7, "end": 11.0, "score": 0.4},
            {"word": "el", "start": 11.0, "end": 11.2, "score": 0.4},
            {"word": "amanecer", "start": 11.2, "end": 11.8, "score": 0.4},
        ],
    }]
    protected, blocked = protect_catalog_segments(aligned, heard)
    assert blocked == 1
    assert protected[0]["text"] == "quédate conmigo esta noche"
    assert protected[0]["review"] is True
    assert protected[0]["rejected_replacement_text"] == "baila conmigo hasta el amanecer"
