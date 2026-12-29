"""Revisión rápida: casos reales de los pedidos UMG #112-#131 (29-09-2026)."""
from types import SimpleNamespace

import pytest

from lyric_review import build_review, mode
from lyric_review_sources import effective_mode, mine_correction_pairs, require_resolved, review_for_document


def _line(text, start, end, segment_id=None, words=None, **extra):
    row = {"text": text, "start": start, "end": end, **extra}
    if segment_id:
        row["segment_id"] = segment_id
    if words is not None:
        row["words"] = words
    return row


def _words(text, start, step=0.3, score=0.9):
    out, t = [], start
    for token in text.split():
        out.append({"word": token, "start": round(t, 2), "end": round(t + step - 0.05, 2), "score": score})
        t += step
    return out


def _evidence(witness_words=None, gemini=None):
    hyps = []
    if witness_words:
        hyps.append({"role": "candidate", "family": "openai/whisper-1", "kind": "word_stream",
                     "transformation": "live_independent_verify_raw",
                     "events": [{k: w[k] for k in ("word", "start", "end")} for w in witness_words]})
    if gemini:
        hyps.append({"role": "primary", "family": "google/gemini-2.5-flash-audio", "kind": "text",
                     "transformation": "gemini_reference_hypothesis_raw", "events": [{"text": gemini}]})
    return {"hypotheses_by_family": hyps}


def _kinds(review):
    return [(i["kind"], i["required"]) for i in review["items"]]


BERSUIT = [
    ("Quilombos espontáneos de semana", 100.0),
    ("Revueltas furibundas en la cama", 102.0),
    ("Ingestas continuadas sin estilus", 104.0),
    ("Pero todo lo que tuvo que pasar", 106.0),
    ("De uno u otro modo ya ha pasado", 108.0),
]


def _bersuit(screen_line="Ingestas continuadas sin estilus"):
    segs = [_line(t if t != BERSUIT[2][0] else screen_line, s, s + 1.8, f"s{k}") for k, (t, s) in enumerate(BERSUIT)]
    heard = [(t.replace("estilus", "estilo"), s) for t, s in BERSUIT]
    witness = [w for t, s in heard for w in _words(t, s)]
    gemini = " ".join(t for t, _ in heard)
    return segs, _evidence(witness, gemini)


def test_two_ears_agreeing_against_the_screen_is_required():
    # La Flor De Mis Heridas: "estilus" en pantalla, Gemini y el testigo
    # oyeron "estilo" (pedido #123).
    segs, ev = _bersuit()
    review = build_review(segs, original_segments=segs, machine_evidence=ev, title="La Flor De Mis Heridas")
    [item] = [i for i in review["items"] if i["kind"] == "heard_different"]
    assert item["required"] is True
    assert item["occurrences"][0]["after"] == "Ingestas continuadas sin estilo"
    assert item["sources"] == ["gemini", "witness"]


def test_a_single_ear_is_only_a_suggestion():
    segs, ev = _bersuit()
    ev["hypotheses_by_family"] = [h for h in ev["hypotheses_by_family"] if h["kind"] == "text"]
    review = build_review(segs, original_segments=segs, machine_evidence=ev, title="")
    [item] = [i for i in review["items"] if i["kind"] == "heard_different"]
    assert item["required"] is False
    assert review["required_count"] == 0
    # Un solo oído acierta el lugar, casi nunca el texto: se escucha, no se
    # corrige con su versión.
    assert item["listen"] is True
    assert item["title"] == "Escuchá este tramo"
    assert "estilo" in item["why"]


def test_a_single_ear_never_rewrites_chilean_slang():
    # El Cigarrito (Víctor Jara): "que no pito" es "fumo"; el testigo oyó
    # "pido" y "de habara" donde se canta "de a vara" (pedido #122).
    lines = [("Lo más cierto es que no pito", 30.0), ("Prendo un cigarro de a vara", 90.0),
             ("Y me voy a trabajar", 95.0)]
    segs = [_line(t, s, s + 3, f"s{k}") for k, (t, s) in enumerate(lines)]
    witness = _words("Lo más cierto es que no pido", 30.0) + _words("Prendo un cigarro de habara", 90.0) \
        + _words("Y me voy a trabajar", 95.0)
    review = build_review(segs, original_segments=segs, machine_evidence=_evidence(witness), title="El Cigarrito")
    items = [i for i in review["items"] if i["kind"] == "heard_different"]
    assert [i["occurrences"][0]["before"] for i in items] == ["Lo más cierto es que no pito"]
    assert items[0]["listen"] is True and items[0]["required"] is False


def test_a_word_a_person_already_changed_is_not_forced_back():
    # "reloco" lo pidió el cliente: los oídos oyen "reloj", pero la revisora
    # lo cambió a propósito, así que queda como sugerencia.
    original = [_line("Tu garantía de reloj se fundió", 43.5, 47.8, "a"),
                _line("Te lo pido por favor", 48.7, 51.1, "b"),
                _line("Y no lo consigo nunca", 52.0, 54.0, "c")]
    screen = [dict(original[0], text="Tu garantía de reloco se fundió"), original[1], original[2]]
    heard = "Tu garantía de reloj se fundió Te lo pido por favor Y no lo consigo nunca"
    witness = _words("Tu garantía de reloj se fundió", 43.6) + _words("Te lo pido por favor", 48.7) \
        + _words("Y no lo consigo nunca", 52.0)
    review = build_review(screen, original_segments=original, machine_evidence=_evidence(witness, heard))
    [item] = [i for i in review["items"] if i["kind"] == "heard_different"]
    assert item["required"] is False


def test_question_marks_follow_what_umg_asked():
    segs = [_line("¿Cuando vuelvas?", 10, 12, "a"), _line("¿Qué lindo añorar la zamba de ayer?", 13, 15, "b"),
            _line("¿Me querés?", 16, 17, "c"), _line("¿Qué hacés acá?", 18, 19, "d"),
            _line("¿A ver si sos tan macho?", 20, 21, "e")]
    review = build_review(segs, title="")
    fixes = {o["line_segment_id"]: o["after"] for i in review["items"] for o in i["occurrences"]}
    assert fixes == {
        "a": "Cuando vuelvas",
        "b": "¡Qué lindo añorar la zamba de ayer!",
        "e": "A ver si sos tan macho",
    }


def test_repeated_fix_is_one_item_for_every_chorus():
    segs = [_line("¿Cuando vuelvas?", t, t + 1, f"c{t}") for t in (10, 30, 50)]
    review = build_review(segs, title="")
    [item] = review["items"]
    assert len(item["occurrences"]) == 3
    assert review["required_count"] == 1


def test_title_spelling_only_the_two_umg_cases():
    segs = [_line("¿Cuando vuelva quiero verte", 1, 2, "a"),
            _line("Completamente enamorados", 3, 4, "b")]
    review = build_review(segs, title="Cuando Vuelvas")
    fixes = [(i["kind"], o["after"]) for i in review["items"] for o in i["occurrences"]]
    assert ("title_spelling", "¿Cuando vuelvas quiero verte") in fixes
    assert build_review([_line("Porque te tengo que olvidar", 1, 3, "a")],
                        title="¿POR QUÉ TE TENGO QUE OLVIDAR?")["items"][0]["occurrences"][0]["after"] \
        == "Por qué te tengo que olvidar"
    assert build_review([_line("Completamente enamorados", 1, 2, "a")],
                        title="Completamente Enamorado")["items"] == []


def test_accents_and_joined_words():
    segs = [_line("Mío, mío", 1, 2, "a"), _line("Mio en la noche", 3, 4, "b"),
            _line("Bajo tu influencia", 5, 6, "c"), _line("Bajó la noche", 7, 8, "d"),
            _line("logroEntender que puedes", 9, 10, "e"), _line("Desnúdate ya", 11, 12, "f"),
            _line("Vuelvo, vuelvo,vuelvo", 13, 14, "g")]
    gemini = "mío mío mío en la noche bajo tu influencia bajó la noche logro entender que puedes desnúdate ya vuelvo vuelvo vuelvo"
    review = build_review(segs, machine_evidence=_evidence(gemini=gemini), title="")
    fixes = {o["line_segment_id"]: o["after"] for i in review["items"] for o in i["occurrences"]}
    assert fixes["b"] == "Mío en la noche"
    assert fixes["e"] == "logro entender que puedes"
    assert fixes["g"] == "Vuelvo, vuelvo, vuelvo"
    assert "c" not in fixes and "d" not in fixes and "f" not in fixes


def test_lonely_word_merges_into_the_closest_line():
    segs = [_line("Al menos cuando he logrado llegar", 140, 149, "a"),
            _line("Que", 150.9, 151.2, "b"), _line("Dejó el temor de tener que olvidar", 151.3, 154, "c")]
    [item] = build_review(segs, title="")["items"]
    assert item["kind"] == "orphan_word"
    fix = item["occurrences"][0]["fix"]
    assert (fix["type"], fix["direction"], fix["other_segment_id"]) == ("merge", "next", "c")


def test_regional_apocope_and_silent_h_are_not_errors():
    segs = [_line("Pero nunca pasa na'", 1, 3, "a"), _line("Ay Navidad de Aimogasta", 4, 6, "b"),
            _line("Otra línea cualquiera de relleno", 7, 9, "c")]
    heard = "Pero nunca pasa nada Hay Navidad de Aimogasta Otra línea cualquiera de relleno"
    witness = _words("Pero nunca pasa nada", 1) + _words("Hay Navidad de Aimogasta", 4) \
        + _words("Otra línea cualquiera de relleno", 7)
    review = build_review(segs, original_segments=segs, machine_evidence=_evidence(witness, heard))
    assert [i for i in review["items"] if i["kind"] == "heard_different"] == []


def test_dismissed_items_stay_dismissed():
    segs = [_line("¿Cuando vuelvas?", 10, 12, "a")]
    [item] = build_review(segs, title="")["items"]
    segs[0]["qa_dismissed"] = item["keys"]
    assert build_review(segs, title="")["items"] == []


def test_correction_memory_learns_from_the_same_artist():
    docs = [([_line("Es un mambo de chuchu", 1, 2)], [_line("Es un mambo de Xuxú", 1, 2)]),
            ([_line("Estaba toda la noche", 1, 2)], [_line("Estaba todo la noche", 1, 2)])]
    pairs = mine_correction_pairs(docs)
    assert pairs == {"chuchu": "Xuxú"}  # "toda/todo" es concordancia, no oído
    segs = [_line("Un mambo de chuchu otra vez", 5, 8, "a")]
    [item] = build_review(segs, memory_pairs=pairs, title="")["items"]
    assert item["kind"] == "correction_memory"
    assert item["occurrences"][0]["after"] == "Un mambo de Xuxú otra vez"


def test_official_lyrics_only_insert_from_a_live_version_is_ignored():
    segs = [_line(t, s, s + 1.8, f"s{k}") for k, (t, s) in enumerate(BERSUIT)]
    official = "Para Pricila y su anvil y el facho " + " ".join(t for t, _ in BERSUIT)
    review = build_review(segs, official_text=official, title="")
    assert [i for i in review["items"] if i["kind"] == "missing"] == []


def _gate_fixture(workload_class="batch", tenant="umg"):
    segs = [_line("¿Cuando vuelvas?", 10, 12, "a")]
    document = SimpleNamespace(job_id="j", current_segments=segs, original_segments=segs,
                               machine_evidence=None, revision=1)
    job = SimpleNamespace(job_id="j", artist="", song_title="", campaign_item_id=None,
                          tenant_id=tenant, workload_class=workload_class)

    class _Query:
        def filter(self, *a, **k):
            return self

        def first(self):
            return None

    return SimpleNamespace(query=lambda *a, **k: _Query()), document, job


@pytest.mark.parametrize("configured_mode", [None, "enforce", "observe", "invalid"])
@pytest.mark.parametrize("workload,tenant", [("batch", "umg"), ("single", "b2c")])
def test_editorial_suggestions_never_gate_approval(monkeypatch, configured_mode, workload, tenant):
    if configured_mode is None:
        monkeypatch.delenv("LYRIC_REVIEW_MODE", raising=False)
    else:
        monkeypatch.setenv("LYRIC_REVIEW_MODE", configured_mode)
    monkeypatch.setenv("LYRIC_REVIEW_ENFORCE_TENANTS", "b2c,umg")
    db, document, job = _gate_fixture(workload_class=workload, tenant=tenant)
    assert mode() == effective_mode(job) == "observe"
    # Suggestions remain available, including their legacy priority metadata.
    review = review_for_document(db, document, job)
    assert review["mode"] == "observe"
    assert review["required_count"] == 1
    before = [dict(line) for line in document.current_segments]
    for scope in ("full", "missing_only", "none"):
        require_resolved(db, document, job, scope=scope)
    assert document.current_segments == before


def test_agreeing_points_block_approval_only_when_required(monkeypatch):
    from lyric_review import LyricReviewPending

    db, document, job = _gate_fixture()
    monkeypatch.delenv("LYRIC_REVIEW_REQUIRE_AGREEING", raising=False)
    require_resolved(db, document, job)
    monkeypatch.setenv("LYRIC_REVIEW_REQUIRE_AGREEING", "1")
    review = review_for_document(db, document, job)
    assert review["require_agreeing"] is True
    assert review["required_count"] == 1
    with pytest.raises(LyricReviewPending) as pending:
        require_resolved(db, document, job)
    assert pending.value.pending


def test_review_can_still_be_disabled(monkeypatch):
    monkeypatch.setenv("LYRIC_REVIEW_MODE", "off")
    db, document, job = _gate_fixture()
    assert mode() == effective_mode(job) == "off"
    assert review_for_document(db, document, job)["items"] == []
    require_resolved(db, document, job)


def test_chorus_fixed_in_one_repetition_suggests_the_others():
    # Como Caramelo De Limón (#76): se corrigió una repetición del coro y las
    # otras quedaron con la versión de la máquina.
    original = [_line("Y con él mi corazón", t, t + 2, f"c{t}") for t in (10, 40, 70)]
    screen = [dict(original[0], text="Y con él tu corazón"), original[1], original[2]]
    [item] = [i for i in build_review(screen, original_segments=original, title="")["items"]
              if i["kind"] == "chorus_propagate"]
    assert item["required"] is False
    assert [o["after"] for o in item["occurrences"]] == ["Y con él tu corazón"] * 2


def test_merged_lines_are_not_a_chorus_correction():
    original = [_line("Justo a tiempo ya", t, t + 2, f"c{t}") for t in (10, 40)]
    screen = [dict(original[0], text="Ehy, quiebro razón justo a tiempo ya ahora"), original[1]]
    review = build_review(screen, original_segments=original, title="")
    assert [i for i in review["items"] if i["kind"] == "chorus_propagate"] == []


def test_sueldos_repeated_phrase_is_reviewed_below_old_length_limits():
    text = "Qué locura ver, te manejan Qué locura ver"
    segments = [_line(text, 26.023, 31.3145, "sueldos-0", locked=True)]
    assert len(text) < 60 and len(text.split()) < 11
    from copy import deepcopy
    original = deepcopy(segments)
    review = build_review(segments)
    [item] = [i for i in review['items'] if i['kind'] == 'phrase_structure']
    assert item['group'] == 'layout'
    assert item['listen'] is True and item['required'] is False
    assert 'Qué locura ver' in item['why']
    assert item['occurrences'][0]['before'] == text
    assert item['occurrences'][0]['after'] == text
    assert item['occurrences'][0]['fix'] == {'type': 'inspect_structure'}
    assert segments == original  # Includes operator locks and exact outer times.


def test_phrase_structure_keeps_every_repetition_and_distinct_dismissal_keys():
    segments = [
        _line('Qué locura ver, te manejan Qué locura ver', 26, 31, 'a'),
        _line('Qué locura ver, te manejan Qué locura ver', 32, 38, 'b'),
        _line('Qué locura ver, te manejan con un sueldo, qué locura ver', 52, 58, 'c'),
    ]
    items = [i for i in build_review(segments)['items'] if i['kind'] == 'phrase_structure']
    assert [len(i['occurrences']) for i in items] == [1, 1, 1]
    assert len({i['id'] for i in items}) == 3
    assert set(items[0]['keys']).isdisjoint(items[1]['keys'])
    dismissed = dict(segments[0], qa_dismissed=items[0]['keys'])
    remaining = [i for i in build_review([dismissed, *segments[1:]])['items'] if i['kind'] == 'phrase_structure']
    assert len(remaining) == 2
    assert remaining[0]['occurrences'][0]['line_segment_id'] == 'b'


def test_phrase_structure_does_not_flag_short_adlibs_or_separate_chorus_cards():
    segments = [
        _line('Oh oh oh oh oh oh', 0, 8),
        _line('Nadie es el dueño', 8, 10),
        _line('Nadie es el dueño', 12, 14),
        _line('Que venga la noche y bailemos juntos', 15, 20),
    ]
    assert not [i for i in build_review(segments)['items'] if i['kind'] == 'phrase_structure']


def test_phrase_structure_legacy_ids_and_changed_timing_do_not_share_acceptance():
    text = 'Qué locura ver, te manejan Qué locura ver'
    segments = [_line(text, 26, 31, _id=0), _line(text, 32, 38, _id=1)]
    items = [i for i in build_review(segments)['items'] if i['kind'] == 'phrase_structure']
    assert len(items) == 2 and set(items[0]['keys']).isdisjoint(items[1]['keys'])
    decided = dict(segments[0], qa_dismissed=items[0]['keys'])
    assert not [i for i in build_review([decided])['items'] if i['kind'] == 'phrase_structure']
    changed = dict(decided, end=32)
    assert [i for i in build_review([changed])['items'] if i['kind'] == 'phrase_structure']


def test_viaje_compound_phrases_need_review_below_old_length_limits():
    from copy import deepcopy
    segments = [
        _line('Vuelvo al lugar, me vuelvo a drogar, que toc toc toca', 15.534, 19.275, 'viaje-15'),
        _line('Yo viajo en un viaje sin rumbo y voy a chocar', 89.308, 92.3882, 'viaje-chorus', locked=True),
    ]
    assert all(len(s['text']) < 60 and len(s['text'].split()) <= 11 for s in segments)
    before = deepcopy(segments)
    items = [i for i in build_review(segments)['items'] if i['kind'] == 'phrase_structure']
    assert len(items) == 2
    assert all(i['listen'] and not i['required'] for i in items)
    assert all(i['occurrences'][0]['fix'] == {'type': 'inspect_structure'} for i in items)
    assert segments == before


def test_few_long_words_also_need_display_length_review():
    text = 'La extraordinaria transformación de nuestra realidad'
    assert len(text.split()) <= 8 and len(text) > 42
    items = [i for i in build_review([_line(text, 0, 3, 'wide')])['items']
             if i['kind'] == 'phrase_structure']
    assert len(items) == 1 and items[0]['occurrences'][0]['after'] == text
    assert items[0]['required'] is False and items[0]['listen'] is True
