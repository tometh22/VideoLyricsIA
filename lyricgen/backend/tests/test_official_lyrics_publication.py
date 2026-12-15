"""La puerta de letra oficial no frena una letra ya revisada ni un guess de Gemini.

Los casos de Fluye usan las líneas del job 40a951581080. Nada llama a un modelo.
"""
from types import SimpleNamespace

import pytest

import quality_gate_a
import quality_gate_lyrics as lyrics
from change_request_workflow import SHORT_OVERRIDE_MESSAGE, publish_reason_is_enough


FLUYE_REFERENCE = "\n".join([
    "la semilla que se lleva adentro",
    "todo al final depende del inicio",
    "I believe in love, I believe in friends",
    "Gondwana y Big Baba van a explicarte",
    "recordando en tu camino sé feliz",
    "Y que sigas siempre así",
    "recuerda en tu camino sé feliz",
])
FLUYE_EDITOR = [
    "de esa señal que se lleva adentro",
    "Todo final depende del inicio",
    "If I believe in love and I believe in friends",
    "Gondwana and Big Baba van a explicarte",
    "Agora continue assim, lembrando em un camino ser feliz",
    "El que sigue siempre así",
    "Recuerda en tu camino ser feliz",
]
# Ventanas medidas contra la letra del editor. 0.70 deja pasar las seis
# primeras y sigue marcando «y que sigas siempre así».
FLUYE_SCORES = {
    "la semilla que se lleva adentro": 0.800,
    "todo al final depende del inicio": 0.909,
    "i believe in love i believe in friends": 0.941,
    "gondwana y big baba van a explicarte": 0.857,
    "recordando en tu camino se feliz": 0.727,
    "y que sigas siempre asi": 0.667,
    "recuerda en tu camino se feliz": 0.833,
}
WEAK = "y que sigas siempre asi"


def _segments(lines):
    return [
        {"start": float(index), "end": float(index) + 0.8, "text": text}
        for index, text in enumerate(lines)
    ]


def _job(lines, reference, *, attestation=None, source=None, review_status=None,
         reviewed_revision=None, segments_revision=4, reviewed_segments=None,
         editor_versions=None, extra_quality=None):
    hypothesis = {"reference_text": reference}
    if source is not None:
        hypothesis["source"] = source
    if attestation is not None:
        hypothesis["attestation"] = attestation
    if review_status is not None:
        hypothesis["review_status"] = review_status
    if reviewed_revision is not None:
        hypothesis["reviewed_editor_revision"] = reviewed_revision
    if reviewed_segments is not None:
        hypothesis["reviewed_segments"] = reviewed_segments
    quality = {"reference_hypothesis": hypothesis}
    if extra_quality:
        quality.update(extra_quality)
    return SimpleNamespace(
        job_id="40a951581080",
        tenant_id="tenant-1",
        song_title="Fluye",
        artist="Gondwana",
        segments_revision=segments_revision,
        segments_json=_segments(lines),
        transcription_quality=quality,
        input_audio_sha256=None,
        editor_versions=editor_versions,
        status="done",
    )


def _attested():
    return {"text_status": "independently_attested", "reasons": []}


def _staging(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.delenv("QUALITY_GATE_LYRICS_MODE", raising=False)
    monkeypatch.setenv("QUALITY_GATE_BACKGROUND_MODE", "off")
    for name in ("QUALITY_GATE_A_REF", "QUALITY_GATE_A_REP"):
        monkeypatch.delenv(name, raising=False)


def _phrases(view, bucket):
    return [
        item.get("phrase")
        for item in view["official_lyrics"][bucket]
        if item.get("reason_code") == "missing_reference_phrase"
    ]


def _needle(line):
    return quality_gate_a._tokens(line)


def test_fluye_near_misses_score_above_the_threshold_and_one_phrase_does_not():
    haystack = quality_gate_a._tokens(" ".join(FLUYE_EDITOR))
    for line, expected in FLUYE_SCORES.items():
        score = quality_gate_a._best_token_similarity(haystack, line.split())
        assert score == pytest.approx(expected, abs=0.01), line


def test_fluye_only_flags_the_phrase_below_the_threshold(monkeypatch):
    _staging(monkeypatch)
    job = _job(FLUYE_EDITOR, FLUYE_REFERENCE, attestation=_attested())
    view = lyrics.publication_view(job, scan_background=False)
    assert view["blocked"] is True
    assert _phrases(view, "items") == [WEAK]
    assert WEAK not in _phrases(view, "warnings")
    assert "y que sigas siempre asi" in view["message"]
    cleared = set(FLUYE_SCORES) - {WEAK}
    assert cleared.isdisjoint(_phrases(view, "items"))


def test_a_gemini_audio_guess_never_hard_blocks_fluye(monkeypatch):
    _staging(monkeypatch)
    job = _job(
        FLUYE_EDITOR, FLUYE_REFERENCE,
        source={"kind": "gemini_complete_audio_derived", "provider": "gemini"},
        attestation={
            "text_status": "unsafe_without_witness",
            "reasons": [
                "reference_contains_unmatched_passage",
                "global_structure_not_attested",
            ],
        },
    )
    view = lyrics.publication_view(job, scan_background=False)
    assert view["blocked"] is False
    assert view["official_lyrics"]["blocking_keys"] == []
    assert WEAK in _phrases(view, "warnings")
    assert _phrases(view, "items") == []


@pytest.mark.parametrize("attestation,source", [
    ({"text_status": "unsafe_without_witness", "reasons": []}, None),
    ({"text_status": "local_vocabulary_only", "reasons": []}, None),
    ({"text_status": "trusted", "reasons": []}, {"kind": "licensed_provider"}),
    (
        {"text_status": "independently_attested", "reasons": ["reference_contains_unmatched_passage"]},
        {"kind": "pasted_reference"},
    ),
    (
        {"text_status": "independently_attested", "reasons": ["global_structure_not_attested"]},
        None,
    ),
    (
        {"text_status": "independently_attested", "reasons": []},
        {"kind": "gemini_complete_audio_derived", "provider": "gemini"},
    ),
    (
        {"text_status": "independently_attested", "reasons": []},
        "audio-derived",
    ),
])
def test_an_untrusted_reference_downgrades_a_real_miss_to_a_warning(monkeypatch, attestation, source):
    _staging(monkeypatch)
    reference = "la misma mujer de siempre"
    job = _job(
        ["una linea que no es la oficial"], reference,
        attestation=attestation, source=source,
    )
    view = lyrics.publication_view(job, scan_background=False)
    assert view["blocked"] is False
    assert _phrases(view, "items") == []
    assert "la misma mujer de siempre" in _phrases(view, "warnings")


def test_a_bad_reason_on_the_song_attestation_downgrades_too(monkeypatch):
    _staging(monkeypatch)
    job = _job(
        ["una linea que no es la oficial"], "la misma mujer de siempre",
        attestation=_attested(),
        extra_quality={"reference_attestation": {
            "text_status": "independently_attested",
            "reasons": ["global_structure_not_attested"],
        }},
    )
    view = lyrics.publication_view(job, scan_background=False)
    assert view["blocked"] is False
    assert "la misma mujer de siempre" in _phrases(view, "warnings")


def test_a_human_review_of_this_revision_keeps_the_weak_phrase_as_a_warning(monkeypatch):
    _staging(monkeypatch)
    job = _job(
        FLUYE_EDITOR, FLUYE_REFERENCE, attestation=_attested(),
        review_status="human_line_review_approved",
        reviewed_revision=4, segments_revision=4,
    )
    view = lyrics.publication_view(job, scan_background=False)
    assert view["blocked"] is False
    assert _phrases(view, "items") == []
    assert WEAK in _phrases(view, "warnings")


def test_after_review_only_a_newly_missing_line_blocks(monkeypatch):
    _staging(monkeypatch)
    reference = "la misma mujer de siempre\nvuelve el marinero bengali"
    reviewed = [
        "la misma mujer de siempre",
        "vuelve el marinero bengali",
    ]
    current = [
        "una linea que no es la oficial",
        "vuelve el marinero bengali",
    ]
    job = _job(
        current, reference, attestation=_attested(),
        review_status="human_line_review_approved",
        reviewed_revision=3, segments_revision=4,
        reviewed_segments=_segments(reviewed),
    )
    view = lyrics.publication_view(job, scan_background=False)
    assert view["blocked"] is True
    assert _phrases(view, "items") == ["la misma mujer de siempre"]

    already = _job(
        current, reference, attestation=_attested(),
        review_status="human_line_review_approved",
        reviewed_revision=3, segments_revision=4,
        editor_versions=[SimpleNamespace(revision=3, segments=_segments(current))],
    )
    accepted = lyrics.publication_view(already, scan_background=False)
    assert accepted["blocked"] is False
    assert "la misma mujer de siempre" in _phrases(accepted, "warnings")


def test_a_reviewed_lyric_we_cannot_diff_does_not_block(monkeypatch):
    _staging(monkeypatch)
    job = _job(
        ["una linea que no es la oficial"], "la misma mujer de siempre",
        attestation=_attested(),
        review_status="human_line_review_approved",
        reviewed_revision=3, segments_revision=4,
    )

    class Broken:
        def __iter__(self):
            raise RuntimeError("lazy load")

    job.editor_versions = Broken()
    view = lyrics.publication_view(job, scan_background=False)
    assert view["blocked"] is False
    assert "la misma mujer de siempre" in _phrases(view, "warnings")


def test_hyphenated_words_split_and_match_the_spaced_form():
    assert quality_gate_a._tokens("jet-set") == ["jet", "set"]
    assert quality_gate_a._tokens("jet–set") == ["jet", "set"]
    assert quality_gate_a._tokens("uh-oh uh-oh") == ["uhoh", "uhoh"]
    haystack = quality_gate_a._tokens("en el jet set de la noche")
    assert quality_gate_a._best_token_similarity(
        haystack, _needle("en el jet-set de la noche"),
    ) == 1.0


def test_a_hyphenated_reference_line_is_not_missing(monkeypatch):
    _staging(monkeypatch)
    job = _job(
        ["en el jet set de la noche"], "en el jet-set de la noche",
        attestation=_attested(),
    )
    view = lyrics.publication_view(job, scan_background=False)
    assert view["blocked"] is False
    assert _phrases(view, "items") == []
    assert _phrases(view, "warnings") == []


def test_a_clearly_other_language_line_is_not_a_missing_phrase(monkeypatch):
    _staging(monkeypatch)
    reference = "en el pueblo de la montaña"
    editor = "agora eu vou embora daqui"
    haystack = quality_gate_a._tokens(editor)
    score = quality_gate_a._best_token_similarity(haystack, _needle(reference))
    assert score < 0.70
    job = _job([editor], reference, attestation=_attested())
    view = lyrics.publication_view(job, scan_background=False)
    assert view["blocked"] is False
    assert _phrases(view, "items") == []

    # Misma lengua y por debajo de 0.70: sí falta. Una ventana corta de
    # "en el río…" contra "en el pueblo…" pasa 0.70, así que el control
    # usa una línea española sin esas palabras.
    same = _job(
        ["pero hay tambien su camino largo"], reference, attestation=_attested(),
    )
    same_view = lyrics.publication_view(same, scan_background=False)
    assert same_view["blocked"] is True
    assert _phrases(same_view, "items") == ["en el pueblo de la montana"]


def test_can_approve_follows_the_official_lyrics_block_without_pausing_qc(monkeypatch):
    _staging(monkeypatch)
    job = _job(
        ["una linea que no es la oficial"], "la misma mujer de siempre",
        attestation=_attested(),
    )
    gate = lyrics.attach_publication_preview(job, {"blocked": False, "can_approve": True})
    assert gate["blocked"] is False
    assert gate["can_approve"] is False
    assert gate["official_lyrics"]["blocked"] is True

    job.transcription_quality["reference_hypothesis"]["review_status"] = "human_line_review_approved"
    job.transcription_quality["reference_hypothesis"]["reviewed_editor_revision"] = 4
    reviewed = lyrics.attach_publication_preview(job, {"blocked": False, "can_approve": True})
    assert reviewed["blocked"] is False
    assert reviewed["can_approve"] is True
    assert reviewed["official_lyrics"]["blocked"] is False


def test_a_trivial_override_reason_is_rejected_in_rioplatense(monkeypatch):
    _staging(monkeypatch)
    job = _job(
        ["una linea que no es la oficial"], "la misma mujer de siempre",
        attestation=_attested(),
    )
    for reason in ("ok", ".", "1234", "n"):
        with pytest.raises(lyrics.OfficialLyricsBlocked) as caught:
            lyrics.enforce_publication(
                None, job, {"id": 7}, override=True, override_reason=reason,
                path="publish", scan_background=False,
            )
        assert caught.value.status_code == 422
        assert caught.value.detail["code"] == "override_reason_required"
        assert caught.value.detail["message"] == SHORT_OVERRIDE_MESSAGE
        assert "publicar igual" in caught.value.detail["message"]

    with pytest.raises(lyrics.OfficialLyricsBlocked) as empty:
        lyrics.enforce_publication(
            None, job, {"id": 7}, override=True, override_reason="  ",
            path="publish", scan_background=False,
        )
    assert empty.value.detail["message"] != SHORT_OVERRIDE_MESSAGE

    decision = lyrics.enforce_publication(
        None, job, {"id": 7}, override=True, override_reason="listo",
        path="publish", scan_background=False,
    )
    assert decision["blocked"] is False
    assert job.transcription_quality["quality_gate_overrides"][-1]["reason"] == "listo"


def test_publish_reason_counts_letters_not_digits_or_punctuation():
    assert publish_reason_is_enough("listo") is True
    assert publish_reason_is_enough("UMG pidió esta versión") is True
    assert publish_reason_is_enough("ok") is False
    assert publish_reason_is_enough(".") is False
    assert publish_reason_is_enough("1234") is False
    assert publish_reason_is_enough("sí") is False
