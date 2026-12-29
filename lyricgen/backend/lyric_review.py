"""Revisión rápida de la letra antes de aprobar.

POR QUÉ EXISTE
--------------
Los 20 pedidos de cambio de UMG del 29-09-2026 (136 ítems, Argentina y
Chile) mostraron que el error dominante no es una palabra borrada por el
revisor sino una palabra MAL OÍDA por la máquina que pasa la revisión sin
que nadie la toque (la mediana de las canciones entregó el 88 % de las
líneas idénticas a la máquina). La evidencia para evitarlo ya estaba
guardada y nadie la miraba:

- el testigo whisper-1 de canción entera (``machine_evidence``);
- Gemini sobre el audio completo SIN referencia (misma evidencia);
- la letra oficial de catálogo, cuando existe (lrclib la tenía en 17 de 20
  canciones y contenía la corrección del cliente en 74 de 97 ítems);
- las correcciones que ya se hicieron en otras canciones del mismo artista;
- las repeticiones de un coro que la persona corrigió sólo en parte.

Medido sobre esos pedidos: la unión de estos oídos y de cinco reglas
deterministas cubre ~110 de los 136 ítems. Lo que queda es criterio
editorial (cortes de línea, timing fino) y se documenta en
``docs/UMG_GUIA_ESTILO_LETRAS.md``.

QUÉ DEVUELVE
------------
Una lista de puntos a revisar, cada uno con un arreglo de un click:

- ``required`` es un campo legado de prioridad: ordena primero los puntos
  con fuentes coincidentes o reglas de estilo, pero NO bloquea la aprobación.
- todas las propuestas son opcionales: incluso varias fuentes pueden errar.
- los arreglos idénticos se agrupan ("aplicar en las 8 repeticiones"), que
  es exactamente lo que UMG pide cuando dice "corregir en todos los coros".

La decisión "está bien así" se guarda en la línea (``qa_dismissed``), así
viaja con cada versión sin migración. Puro: sin I/O.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import unicodedata
from collections import Counter, defaultdict
from typing import Any, Iterable

from heard_words import (
    _f,
    _is_loop,
    _same,
    aligned_opcodes,
    find_missing_heard_words,
    machine_words,
    norm_token,
    opcode_similarity,
    witness_words,
)
from lyric_timing_review import describe, find_timing_issues
from lyric_timing_review import mode as timing_review_mode
from reference_window import crop_reference
from transcribe_postprocess import has_terminal_line_period
from voseo_lexicon import TU_MARKERS, is_determiner, is_vos_marker, lookup as voseo_pair

SCHEMA = "lyric-review-v1"
MAX_BLOCK_TOKENS = 8
MAX_ITEMS = 60
PHRASE_REVIEW_MAX_WORDS = 8
PHRASE_REVIEW_MAX_CHARS = 42
# Un oído que coincide menos que esto con la pantalla es otra versión o una
# alucinación (el testigo, que oye la canción entera con tiempos, 0,35).
EAR_MIN_SIMILARITY = 0.45
WITNESS_MIN_SIMILARITY = 0.35
# La letra oficial se recorta al tramo que suena sólo si la pantalla tiene
# bastante menos palabras que la canción (el audio es un fragmento).
OFFICIAL_FRAGMENT_MAX_RATIO = 0.7
# Más palabras que esto no se comparan contra los oídos (se avisa como canción
# difícil): protege al servidor de letras gigantes o pegadas a propósito.
MAX_REVIEW_TOKENS = 2500

# Palabras cortas cuya sola diferencia casi siempre es ruido de un oído.
_FUNCTION = {
    "a", "al", "de", "del", "el", "la", "las", "lo", "los", "en", "y", "e",
    "o", "u", "que", "se", "me", "te", "mi", "tu", "su", "un", "una", "es",
    "ya", "no", "si", "con", "por", "pa", "le", "les", "nos",
}
# Formas con y sin tilde que son OTRA palabra, no un error de escritura.
_DIACRITIC_PAIRS = {
    "tu", "si", "el", "mi", "te", "se", "de", "mas", "solo", "aun", "que",
    "como", "cuando", "donde", "quien", "cual", "cuanto", "este", "esta",
    "ese", "esa", "o", "esto", "aquel", "aquella", "estas", "estos", "esas",
    "hacia", "seria", "sabia", "rio", "continuo", "ultimo", "publico",
    "practico", "critico", "animo", "deposito", "liquido", "habito",
    "calculo", "medico", "termino", "limite", "secretaria", "envio", "confio",
    "varias", "rie", "rien", "sabana", "papa", "mama", "cortes", "ingles",
    "domino", "transito", "numero", "canto", "llego", "paso", "amo", "hablo",
}
_INTERROGATIVES = {
    "qué", "cómo", "cuándo", "dónde", "adónde", "quién", "quiénes", "cuál",
    "cuáles", "cuánto", "cuánta", "cuántos", "cuántas", "acaso",
}
_ACCENTED_INTERROGATIVE = {
    "cuando": "cuándo", "como": "cómo", "donde": "dónde", "adonde": "adónde",
    "que": "qué", "quien": "quién", "quienes": "quiénes", "cual": "cuál",
    "cuales": "cuáles", "cuanto": "cuánto", "cuanta": "cuánta",
    "cuantos": "cuántos", "cuantas": "cuántas",
}
# "¿Cuando vuelvas?" casi nunca es pregunta (UMG #117, #121); "¿Que hora es?"
# casi siempre sí, y le falta la tilde.
_RELATIVE_NOT_QUESTION = {"cuando", "como", "donde", "adonde"}
_EXCLAMATIVE = re.compile(
    r"^\s*¿?\s*(qué|cómo|cuán)\s+"
    r"(lind[oa]s?|bell[oa]s?|hermos[oa]s?|bonit[oa]s?|trist[ea]s?|"
    r"grande|feo|fea|lejos|ric[oa]|dulce)\b",
    re.I,
)
_ORPHANS = {"que", "y", "si", "a", "de", "la", "el", "en", "o", "no", "me",
            "te", "se", "lo", "un", "es", "mi", "tu", "por", "con"}
_WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]*)?", re.UNICODE)
_NON_LATIN = re.compile(r"[Ͱ-ϿЀ-ӿ֐-ۿ぀-ヿ一-鿿]")
_FILLERS = {"eh", "ehh", "ah", "ahh", "mm", "mmm", "hmm", "aja", "uh", "um", "em"}

SOURCE_LABELS = {
    "machine": "la máquina",
    "witness": "el testigo",
    "gemini": "Gemini",
    "official": "la letra oficial",
    "memory": "una corrección anterior de este artista",
}

# Tipo de punto → etiqueta corta y grupo visual en el editor.
KIND_GROUP = {
    "missing": "text", "heard_different": "text", "correction_memory": "text",
    "chorus_propagate": "chorus", "question_marks": "style",
    "title_spelling": "style", "accent_inconsistent": "style",
    "joined_words": "style", "orphan_word": "layout", "layout_official": "layout",
    "timing": "timing", "phrase_structure": "layout", "reference_boundary": "layout",
    "timing_early_start": "timing", "timing_late_start": "timing",
    "timing_early_end": "timing", "timing_no_voice": "timing",
    "terminal_period": "style", "parentheses": "style", "accent_missing": "style",
    "voseo": "text",
}

# --------------------------------------------------------------------------
# Perfiles de estilo por portal de UMG.
#
# Medido sobre 310 pedidos de sep-nov 2026: los dos portales piden quitar ¿?
# de frases que no preguntan y nunca quieren punto final; Argentina prefiere
# sin signos las exclamaciones ("¿Qué lindo añorar…?" → sin signos) y a veces
# saca los paréntesis (sugerencia: en versiones finales aceptó otros 22);
# Chile las quiere con ¡! ("¡Cuánto me hiciste llorar!"); los dos piden las
# tildes que faltan. Con perfil, los puntos obligatorios de estilo frenan
# también un re-render por pedido de cambio (ahí volvían a aparecer: "Para
# no volver.", "Lejos de vos.").
# --------------------------------------------------------------------------
PORTAL_PROFILES: dict[str, dict[str, Any]] = {
    "argentina": {"exclaim": "remove_question", "parentheses": True},
    "chile": {"exclaim": "exclaim", "parentheses": False},
    # Entrega UMG sin portal conocido: sólo lo que vale para los dos.
    "umg": {"exclaim": None, "parentheses": False},
}
# Avisos de sincronización (lyric_timing_review) → tipo de punto.
TIMING_KIND = {
    "starts_before_voice": "timing_early_start", "starts_after_voice": "timing_late_start",
    "ends_before_voice": "timing_early_end", "no_voice": "timing_no_voice",
}
# Puntos que dejan la letra como la pide el perfil sin tocar lo que se canta.
STYLE_RULE_KINDS = {"terminal_period", "parentheses", "accent_missing", "question_marks"}
# Un solo punto con todas las líneas: "Quitar el punto final (7 líneas)".
_GROUP_ACROSS_LINES = {"terminal_period", "parentheses"}


def style_profile(portal: str | None) -> dict[str, Any] | None:
    key = str(portal or "").strip().lower()
    return PORTAL_PROFILES.get(key)


def mode() -> str:
    """La revisión es orientativa; ``off`` desactiva su cálculo.

    ``enforce`` se acepta como valor legado de ``observe``. Una configuración
    antigua no debe volver a bloquear decisiones editoriales humanas.
    """
    value = os.environ.get("LYRIC_REVIEW_MODE", "observe").strip().lower()
    return "off" if value == "off" else "observe"


def require_agreeing() -> bool:
    """When enabled, agreeing review points must be decided before approval."""
    return os.environ.get("LYRIC_REVIEW_REQUIRE_AGREEING", "0").strip().lower() in {
        "1", "true", "yes", "on",
    }


def fold(text: str) -> str:
    folded = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(ch for ch in folded if not unicodedata.combining(ch))


def sound(word: str) -> str:
    """Clave fonética gruesa del español rioplatense/chileno: seseo, yeísmo,
    b/v, h muda, s aspirada y -ado → -ao."""
    w = fold(word)
    w = re.sub(r"ado\b", "ao", w)
    for a, b in (("ch", "x"), ("sh", "x"), ("qu", "k"), ("ll", "y"), ("v", "b"),
                 ("z", "s"), ("ce", "se"), ("ci", "si"), ("c", "k"), ("h", "")):
        w = w.replace(a, b)
    w = re.sub(r"s(?=[bcdfgjklmnpqrstvxz]|\b)", "", w)
    w = re.sub(r"y\b", "i", w)
    return re.sub(r"(.)\1+", r"\1", w)


def _words(text: str) -> list[str]:
    return _WORD_RE.findall(unicodedata.normalize("NFC", str(text or "")))


def _key_text(text: str) -> str:
    return " ".join(t for t in (norm_token(p) for p in str(text or "").split()) if t)


def dismissed_keys(segments: Iterable[dict]) -> set[str]:
    keys: set[str] = set()
    for seg in segments or []:
        if isinstance(seg, dict):
            for key in seg.get("qa_dismissed") or []:
                if isinstance(key, str):
                    keys.add(key)
    return keys


def _seg_id(segments: list[dict], index: int | None) -> str | None:
    if index is None or not (0 <= index < len(segments)):
        return None
    value = segments[index].get("segment_id") if isinstance(segments[index], dict) else None
    return str(value) if value else None


def _same_sound(a: str, b: str) -> bool:
    """«a vara» y «habara», «recójala» y «recójalá»: mismo sonido cortado o
    escrito distinto. Un oído no puede distinguirlos."""
    return sound("".join(_words(a))) == sound("".join(_words(b)))


def _listen_hint(sources: Iterable[str], heard: str) -> str:
    name = SOURCE_LABELS.get(next(iter(sources), ""), "otra transcripción")
    return f"Sólo {name} oyó «{heard.strip()}»; con modismos y nombres suele equivocarse."


def _why(sources: Iterable[str]) -> str:
    names = [SOURCE_LABELS[s] for s in ("official", "gemini", "witness", "machine", "memory")
             if s in set(sources)]
    if not names:
        return ""
    if len(names) == 1:
        return f"Lo indica {names[0]}"
    return "Coinciden " + ", ".join(names[:-1]) + " y " + names[-1]


def _match_case(template: str, text: str) -> str:
    """Copia el formato de mayúsculas de la pantalla a la corrección."""
    letters = [c for c in template if c.isalpha()]
    if letters and all(c.isupper() for c in letters) and len(letters) > 1:
        return text.upper()
    if letters and letters[0].isupper():
        return text[:1].upper() + text[1:]
    return text


def _split_punct(raw: str) -> tuple[str, str, str]:
    m = re.match(r"^([^\w]*)(.*?)([^\w']*)$", raw, re.UNICODE)
    return (m.group(1), m.group(2), m.group(3)) if m else ("", raw, "")


def _replacement_for(screen_raw: list[str], heard: list[dict], *, at_line_start: bool) -> str:
    """Palabras oídas con la puntuación de la pantalla. Mayúscula sólo al
    empezar la línea o en nombres propios ("Kapelusz"), nunca copiada de la
    palabra que se reemplaza ("Vos sos Lo más")."""
    words = []
    for h in heard:
        body = _split_punct(h["raw"])[1]
        if not body:
            continue
        proper = body[:1].isupper() and not h.get("bol")
        words.append(body if proper else body.lower())
    text = " ".join(words)
    if screen_raw:
        first = _split_punct(screen_raw[0])[1]
        letters = [c for c in " ".join(screen_raw) if c.isalpha()]
        if letters and len(letters) > 1 and all(c.isupper() for c in letters):
            text = text.upper()
        elif at_line_start and first[:1].isupper():
            text = text[:1].upper() + text[1:]
        lead = _split_punct(screen_raw[0])[0]
        trail = _split_punct(screen_raw[-1])[2]
        return f"{lead}{text}{trail}"
    return text


def replace_words(text: str, find: str, replacement: str, *,
                  at_word: int | None = None, scope: str = "all") -> str | None:
    """Mismo algoritmo que el editor (lyricReview.js ``replaceWords``): por
    palabras, conservando los signos de la pantalla. ``scope="one"`` cambia
    sólo la aparición en ``at_word`` (o la primera): en "Te quiero, te
    quiero" corregir una no toca la otra."""
    tokens = unicodedata.normalize("NFC", str(text or "")).split()
    target = [t for t in (norm_token(w) for w in str(find or "").split()) if t]
    if not target:
        return None
    core = _split_punct(unicodedata.normalize("NFC", str(replacement or "")).strip())[1]
    words = [(i, norm_token(t)) for i, t in enumerate(tokens)]
    words = [(i, t) for i, t in words if t]
    starts = [k for k in range(len(words) - len(target) + 1)
              if [t for _, t in words[k:k + len(target)]] == target]
    if not starts:
        return None
    if scope == "one":
        chosen = [k for k in starts if words[k][0] == at_word] or starts[:1]
    else:
        chosen = starts
    out, skip_until = [], -1
    spans = {words[k][0]: words[k + len(target) - 1][0] for k in chosen}
    for i, tok in enumerate(tokens):
        if i <= skip_until:
            continue
        if i in spans:
            last = spans[i]
            lead = _split_punct(tokens[i])[0]
            trail = _split_punct(tokens[last])[2]
            out.append(f"{lead}{core}{trail}")
            skip_until = last
        else:
            out.append(tok)
    return " ".join(out)


def apply_punctuation(text: str, mode: str, clause: str | None = None) -> str:
    """Misma operación que hace el editor: sólo sobre la frase marcada."""
    text = unicodedata.normalize("NFC", str(text or ""))
    target = clause if clause and clause in text else text
    body = re.sub(r"\s{2,}", " ", target.replace("¿", "").replace("?", "")).strip()
    if mode == "exclaim":
        fixed = "¡" + body.lstrip("¡").rstrip("!") + "!"
    elif mode == "accent_question":
        first, _, rest = body.partition(" ")
        lead, core, trail = _split_punct(first)
        accented = _ACCENTED_INTERROGATIVE.get(fold(core), core)
        fixed = "¿" + lead + _match_case(core, accented) + trail + (" " + rest if rest else "") + "?"
    else:
        fixed = body
    return text.replace(target, fixed, 1) if target is not text else fixed


# --------------------------------------------------------------------------
# Oídos: dónde una fuente independiente escuchó otra cosa que la pantalla.
# --------------------------------------------------------------------------

def _screen_tokens(segments: list[dict]) -> list[dict]:
    out = []
    for i, seg in enumerate(segments):
        if not isinstance(seg, dict):
            continue
        raw_words = str(seg.get("text") or "").split()
        first_word = next((k for k, r in enumerate(raw_words) if norm_token(r)), None)
        for k, raw in enumerate(raw_words):
            tok = norm_token(raw)
            if tok:
                out.append({"tok": tok, "raw": raw, "line": i, "pos": k,
                            "line_start": k == first_word})
    return out


def clean_official(text: str) -> str:
    """Saca etiquetas LRC ("[00:12.3]", "Offset:-2915") y encabezados."""
    lines = []
    for line in str(text or "").splitlines():
        line = re.sub(r"\[[^\]]*\]", " ", line).strip()
        if not line or re.fullmatch(r"[A-Za-z]+\s*:\s*[-+\w.]*", line):
            continue
        lines.append(line)
    return "\n".join(lines)


def _ear_tokens(text: str) -> list[dict]:
    out = []
    for line_no, line in enumerate(str(text or "").splitlines() or [""]):
        first = True
        for raw in line.split():
            tok = norm_token(raw)
            if tok and tok not in _FILLERS and not _NON_LATIN.search(raw):
                out.append({"tok": tok, "raw": raw, "bol": first, "line": line_no})
                first = False
    return out


def _looks_corrupt(ear: list[dict], screen: list[dict]) -> bool:
    """lrclib a veces trae letras con las vocales acentuadas borradas
    ("slo", "ms"): esa fuente no sirve para comparar."""
    vocab = {s["tok"] for s in screen}
    stripped = defaultdict(set)
    for w in vocab:
        for k, ch in enumerate(w):
            if ch in "aeiou":
                stripped[w[:k] + w[k + 1:]].add(w)
    bad = sum(1 for e in ear if e["tok"] not in vocab and e["tok"] in stripped)
    return bad >= 3 and bad * 50 >= len(ear)


def _ear_blocks(segments: list[dict], screen: list[dict], ear: list[dict],
                source: str, witness: list[dict] | None = None):
    """Diferencias pantalla↔oído alineadas en orden. Devuelve los bloques, qué
    tanto se parece el oído a la pantalla y qué palabras de la pantalla
    confirmó este oído."""
    if not screen or len(ear) < 8:
        return [], 0.0, set()
    ops = aligned_opcodes([s["tok"] for s in screen], [e["tok"] for e in ear])
    similarity = opcode_similarity(ops, len(screen), len(ear))
    confirmed: set[int] = set()
    out = []
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            confirmed.update(range(i1, i2))
            continue
        scr, heard = screen[i1:i2], ear[j1:j2]
        if not heard or len(heard) > MAX_BLOCK_TOKENS or len(scr) > MAX_BLOCK_TOKENS:
            continue
        s_toks, h_toks = [s["tok"] for s in scr], [h["tok"] for h in heard]
        if "".join(s_toks) == "".join(h_toks):
            continue  # separado/pegado: lo cubre la regla de palabras pegadas
        if _is_loop([{"word": h["raw"]} for h in heard]):
            continue
        spelling_only = bool(scr) and _same("".join(s_toks), "".join(h_toks))
        if spelling_only:
            diff_heard = [t for t in h_toks if t not in s_toks]
            diff_screen = [t for t in s_toks if t not in h_toks]
        else:
            diff_heard = [t for t in h_toks if not any(_same(t, s) for s in s_toks)]
            diff_screen = [t for t in s_toks if not any(_same(t, h) for h in h_toks)]
        if not diff_heard:
            continue
        # Apócopes y h muda: sólo cuentan si la letra oficial también lo dice
        # ("urgo"/"hurgo" sí; "Ay"/"Hay" de dos oídos, no).
        style_only = bool(scr) and source != "official" and _only_style_difference(
            [s["raw"] for s in scr], [h["raw"] for h in heard])
        if scr:
            if len({s["line"] for s in scr}) > 1:
                continue  # una corrección nunca cruza carteles
            line = scr[0]["line"]
            raw_line = str(segments[line].get("text") or "").split()
            p0, p1 = scr[0]["pos"], scr[-1]["pos"]
            span = raw_line[p0:p1 + 1]
            fix = {
                "type": "replace", "find": " ".join(span),
                "replace": _replacement_for(span, heard, at_line_start=scr[0]["line_start"]),
                "at_word": p0, "scope": "one",
            }
        else:
            # Lo que la pantalla no tiene va en la línea a la que pertenece en
            # el oído: si el oído empieza ahí una línea, va a la siguiente; si
            # no, al final de la anterior.
            before = screen[i1 - 1] if i1 > 0 else None
            after = screen[i1] if i1 < len(screen) else None
            if before is None and after is None:
                continue
            to_next = after is not None and (
                before is None or (before["line"] != after["line"] and heard[0].get("bol")))
            if to_next:
                line = after["line"]
                fix_anchor = {"anchor_before": "", "anchor_after": after["tok"],
                              "insert_at_word": after["pos"]}
            else:
                line = before["line"]
                fix_anchor = {"anchor_before": before["tok"],
                              "anchor_after": after["tok"] if after and after["line"] == line else "",
                              "insert_at_word": before["pos"] + 1}
            fix = {"type": "insert",
                   "text": " ".join(_split_punct(h["raw"])[1] for h in heard).strip(),
                   **fix_anchor}
            if not fix["text"]:
                continue
        seg = segments[line]
        if witness is not None:
            # El testigo tiene tiempos: lo que dice tiene que haber sonado en
            # ese cartel, no en otra repetición del coro.
            a, b = _f(seg.get("start")) - 2.0, _f(seg.get("end")) + 2.0
            window = [norm_token(w["word"]) for w in witness if a <= w["start"] <= b]
            if not all(any(_same(t, w) for w in window) for t in diff_heard):
                continue
        out.append({
            "line": line, "fix": fix, "source": source, "scr_range": (i1, i2),
            "diff_heard": diff_heard, "diff_screen": diff_screen,
            "spelling_only": spelling_only or style_only,
        })
    return out, similarity, confirmed


def _official_ear(screen: list[dict], official_clean: str) -> tuple[list[dict], dict | None]:
    """Tokens de la letra oficial como oído y, si el audio es un fragmento,
    el tramo de la letra al que se recortaron.

    La letra describe la canción entera. Si la pantalla tiene bastante menos
    palabras (demo de 30 s, Short) y la letra completa no pasa el filtro de
    similitud o parece corrupta, se recorta al tramo de líneas consecutivas
    que suena (``reference_window``), con una línea de cada lado por si el
    audio corta una línea a la mitad. Si ningún tramo coincide lo suficiente
    (otra canción, otra versión) se sigue como siempre: se descarta.
    Evaluación sobre 15 demos (16-11-2026): recall de texto 58 %→71 %, los
    puntos de letra oficial aciertan el 84 %; la letra equivocada (ventana
    0,39) queda afuera. Con la canción entera no cambia nada.
    """
    tokens = _ear_tokens(official_clean)
    if not tokens:
        return [], None
    corrupt = _looks_corrupt(tokens, screen)
    fragment = bool(screen) and len(tokens) <= MAX_REVIEW_TOKENS and \
        len(screen) <= OFFICIAL_FRAGMENT_MAX_RATIO * len(tokens)
    if fragment and (corrupt or opcode_similarity(
            aligned_opcodes([s["tok"] for s in screen], [t["tok"] for t in tokens]),
            len(screen), len(tokens)) < EAR_MIN_SIMILARITY):
        found = crop_reference(official_clean, " ".join(s["raw"] for s in screen), pad_lines=1)
        if found is not None:
            text, window = found
            cropped = _ear_tokens(text)
            if len(cropped) < len(tokens) and not _looks_corrupt(cropped, screen):
                return cropped, window
    return ([] if corrupt else tokens), None


def _fragment_edge_addition(block: dict, n_screen: int) -> bool:
    """Bloque en el borde del fragmento que AGREGA palabras de la letra."""
    i1, i2 = block["scr_range"]
    if i1 > 0 and i2 < n_screen:
        return False
    return block["fix"]["type"] == "insert" or len(block["diff_heard"]) > len(block["diff_screen"])


def _listen_item(kind: str, line: int, sources: set, fix: dict) -> dict:
    heard = fix.get("replace") if fix["type"] == "replace" else fix.get("text")
    return {
        "kind": kind, "line": line, "required": False, "listen": True,
        "title": "Escuchá este tramo", "why": _listen_hint(sources, heard or ""),
        "sources": sources, "fix": fix, "alternatives": [],
        "action": "Escuchar", "dismiss": "Está bien así",
    }


def _drops_neighbour_words(fix: dict) -> bool:
    """Un reemplazo que en realidad corresponde a una PARTE de lo que borra:
    «Dai-me um» → «Dá me» suena como «Dai-me» y se come el «um» que el oído
    no oyó. Aplicarlo de un clic borraría una palabra cantada."""
    if fix.get("type") != "replace":
        return False
    find = [norm_token(w) for w in str(fix.get("find") or "").split()]
    find = [w for w in find if w]
    heard = "".join(norm_token(w) for w in str(fix.get("replace") or "").split())
    if len(find) < 2 or not heard:
        return False

    def ratio(words: list[str]) -> float:
        return difflib.SequenceMatcher(None, "".join(words), heard, autojunk=False).ratio()

    whole = ratio(find)
    for k in range(1, len(find)):
        for part in (find[:k], find[k:]):
            score = ratio(part)
            if score >= 0.8 and score > whole:
                return True
    return False


def _one_click_guard(ear_items: list[tuple[dict, tuple[int, int]]],
                     withheld: list[tuple[set, int, tuple[int, int]]]) -> list[dict]:
    """Sólo se ofrece un arreglo de un clic si es una edición limpia y
    completa de un tramo contiguo de palabras. Si no, el punto pasa a
    "Escuchá este tramo" y su arreglo queda marcado ``one_click: False``.

    - No borra palabras vecinas que el oído no oyó (``_drops_neighbour_words``).
    - No es la mitad de una frase: si el mismo oído tenía otra diferencia en
      la misma línea, pegada (a lo sumo una palabra en el medio), que no se
      propone, aplicar sólo ésta deja la línea a medias («Mas tu não será»
      con la letra «Mas tu não serás»; «Tudo menos e Salvador» con la letra
      «Tudo Menos É Mais e Nattanzinho em Salvador»).
    """
    def near(a: tuple[int, int], b: tuple[int, int]) -> bool:
        return a != b and b[0] <= a[1] + 1 and a[0] <= b[1] + 1

    pending = list(ear_items)
    out: list[dict] = []
    changed = True
    while changed:
        changed = False
        keep = []
        for item, span in pending:
            broken = item["fix"].get("one_click") is False or _drops_neighbour_words(item["fix"])
            partial = any(
                line == item["line"] and set(srcs) & set(item["sources"]) and near(span, other)
                for srcs, line, other in withheld
            )
            if broken or partial:
                fix = {**item["fix"], "one_click": False}
                out.append(_listen_item(item["kind"], item["line"], item["sources"], fix))
                withheld.append((item["sources"], item["line"], span))
                changed = True
            else:
                keep.append((item, span))
        pending = keep
    return out + [item for item, _span in pending]


def _only_style_difference(screen_raw: list[str], heard_raw: list[str]) -> bool:
    """Diferencias que no son errores: apócopes regionales que UMG quiere
    conservar ("na'", "pa'", "to'") y la h muda ("ay"/"hay", "a"/"ha")."""
    if len(screen_raw) != len(heard_raw):
        return False
    for s_raw, h_raw in zip(screen_raw, heard_raw):
        s_tok, h_tok = norm_token(s_raw), norm_token(h_raw)
        if s_tok == h_tok:
            continue
        if ("'" in s_raw or "´" in s_raw or "’" in s_raw) and h_tok.startswith(s_tok):
            continue
        if s_tok.replace("h", "") == h_tok.replace("h", ""):
            continue
        return False
    return True


def _fix_signature(fix: dict) -> tuple:
    if fix["type"] == "replace":
        return ("replace", _key_text(fix["find"]), _key_text(fix["replace"]))
    return ("insert", _key_text(fix.get("text")), fix.get("anchor_before"), fix.get("anchor_after"))


_SOURCE_RANK = {"official": 3, "gemini": 2, "witness": 1}


def _sounds_closer(candidate: str, target: str, screen: str) -> bool:
    c, t, s = sound(candidate), sound(target), sound(screen)
    to_target = difflib.SequenceMatcher(a=c, b=t).ratio()
    to_screen = difflib.SequenceMatcher(a=c, b=s).ratio()
    return to_target >= 0.75 and to_target - to_screen >= 0.15


def _merge_ear_blocks(blocks: list[dict]) -> list[dict]:
    """Une lo que varios oídos proponen para la misma línea. Si coinciden en
    el mismo cambio, el punto es obligatorio; si proponen cosas distintas
    para el mismo tramo, es UN punto con opciones, no varios."""
    grouped: dict[tuple, dict] = {}
    for b in blocks:
        sig = (b["line"], _fix_signature(b["fix"]))
        match = None
        for key, g in grouped.items():
            if key[0] != b["line"] or key[1][0] != sig[1][0]:
                continue
            idx = -1 if sig[1][0] == "replace" else 1
            same_find = sig[1][0] == "insert" or key[1][1] == sig[1][1]
            if same_find and "".join(key[1][idx].split()) == "".join(sig[1][idx].split()):
                match = g
                break
        if match is None:
            grouped[sig] = {**b, "sources": {b["source"]}}
        else:
            match["sources"].add(b["source"])
            match["spelling_only"] = match["spelling_only"] and b["spelling_only"]
            if b["source"] == "official":
                match["fix"] = b["fix"]  # la letra oficial escribe mejor
    merged = list(grouped.values())
    by_span: dict[tuple, list[dict]] = defaultdict(list)
    out = []
    for m in merged:
        if m["fix"]["type"] == "replace":
            by_span[(m["line"], _key_text(m["fix"]["find"]))].append(m)
        else:
            out.append(m)
    for options in by_span.values():
        official = next((o for o in options if "official" in o["sources"]), None)
        if official is not None:
            # Un oído que SUENA como la letra oficial la corrobora ("la mar" ≈
            # "lo más" no, "largor" ≈ "algura" ≈ "largura" sí).
            for o in options:
                if o is official:
                    continue
                if _sounds_closer(o["fix"]["replace"], official["fix"]["replace"], o["fix"]["find"]):
                    official["sources"] |= o["sources"]
                    o["absorbed"] = True
            options = [o for o in options if not o.get("absorbed")]
        options.sort(key=lambda o: (len(o["sources"]), max(_SOURCE_RANK.get(x, 0) for x in o["sources"])),
                     reverse=True)
        best = options[0]
        best["alternatives"] = [
            {"label": o["fix"]["replace"], "replace": o["fix"]["replace"],
             "why": _why(o["sources"]), "sources": sorted(o["sources"])}
            for o in options[1:]
        ]
        out.append(best)
    return out


# --------------------------------------------------------------------------
# Reglas deterministas (medidas sobre los pedidos #112-#131).
# --------------------------------------------------------------------------

def _question_balance_broken(text: str) -> bool:
    """¿ sin su ?, ? sin su ¿, o un ¿ que se abre antes de cerrar el anterior."""
    open_ = False
    for ch in text:
        if ch == "¿":
            if open_:
                return True
            open_ = True
        elif ch == "?":
            if not open_:
                return True
            open_ = False
    return open_


def _strip_question_marks(text: str) -> str:
    out = re.sub(r"\s*¿\s*", " ", text)
    out = re.sub(r"\s*\?", "", out)
    out = re.sub(r"\s+([,.;:!])", r"\1", out)
    return re.sub(r"\s{2,}", " ", out).strip()


_CLOSERS = "\"”»'"
_INTERROGATIVE_RE = re.compile(
    r"\b(?:a\s+d[oó]nde|por\s+qu[eé]|qu[eé]|c[oó]mo|cu[aá]ndo|d[oó]nde|ad[oó]nde|"
    r"qui[eé]n(?:es)?|cu[aá]l(?:es)?|cu[aá]nt[oa]s?)\b", re.I)


def _interrogative_at(clause: str) -> int | None:
    """Posición del primer interrogativo CON tilde de la frase ("qué",
    "a dónde", "por qué"); sin tilde no cuenta: "cuando vuelvas" no pregunta."""
    for m in _INTERROGATIVE_RE.finditer(clause):
        if fold(m.group(0)) != m.group(0).lower():
            return m.start()
    return None


def _close_at_end(body: str) -> str:
    m = re.search(r"[\s,;:" + _CLOSERS + r"]*$", body)
    cut = m.start() if m else len(body)
    tail = body[cut:].strip()
    return f"{body[:cut]}?{tail}"


def _complete_question(text: str) -> str:
    """La línea con sus signos de pregunta completos. La pregunta abre en el
    ¿ que había, en el interrogativo ("nena ¿qué vas a hacer?") o al
    comienzo de la frase."""
    text = re.sub(r"\s{2,}", " ", text).strip()
    if "¿" in text and "?" not in text:
        return _close_at_end(text)
    if "?" in text and "¿" not in text:
        out, rest = [], text
        while "?" in rest:
            at = rest.index("?")
            clause, rest = rest[:at], rest[at + 1:]
            starts = [m.end() for m in re.finditer(r"[.!:;" + _CLOSERS + r"“«]\s*", clause)]
            begin = starts[-1] if starts else 0
            lead = len(clause[begin:]) - len(clause[begin:].lstrip())
            begin += lead
            asked = _interrogative_at(clause[begin:])
            if asked is not None:
                begin += asked
            out.append(f"{clause[:begin]}¿{clause[begin:].rstrip()}?")
        return "".join(out) + rest
    body = _strip_question_marks(text)
    return _close_at_end("¿" + body)


def _rule_question_balance(segments: list[dict], profile: dict) -> list[dict]:
    """Un signo de pregunta sin su par es un error de escritura, sin importar
    si la frase pregunta: "Si ya no tengo las caricias de mi madre?",
    "¿Por qué soy wacho amor", "¿Cuántas" / "veces corro…?". Obligatorio con
    las dos salidas a un clic: completar la pregunta (por defecto si hay un
    interrogativo con tilde) o quitar los signos."""
    out = []
    for i, seg in enumerate(segments):
        text = str(seg.get("text") or "")
        if ("?" not in text and "¿" not in text) or not _question_balance_broken(text):
            continue
        removed = _strip_question_marks(text)
        if not _words(removed):
            continue
        completed = _complete_question(text)
        asks = _interrogative_at(text) is not None and not _EXCLAMATIVE.search(
            text.replace("¿", ""))
        remove_fix = {"type": "set_text", "text": removed, "expect": _key_text(text)}
        complete_fix = {"type": "set_text", "text": completed, "expect": _key_text(text)}
        if asks:
            fix, why = complete_fix, "La pregunta quedó sin uno de sus signos"
            alternatives = [{"label": "No es pregunta", "why": "", "fix": remove_fix}]
        else:
            fix, why = remove_fix, "Signo de pregunta sin su par: si no pregunta, va sin signos"
            alternatives = [{"label": "Es pregunta", "why": "", "fix": complete_fix}]
        out.append({
            "kind": "question_marks", "line": i, "required": True, "style_rule": True,
            "title": "Signos de pregunta", "why": why, "fix": fix,
            "alternatives": alternatives, "action": "Corregir",
        })
    return out


def _rule_question_marks(segments: list[dict], profile: dict | None = None) -> list[dict]:
    """Sólo los casos que UMG devolvió; una pregunta de sí/no ("¿Me
    querés?") es legítima y no se toca. El arreglo toca sólo esa frase.

    Con perfil de portal, la exclamación ("¿Qué lindo añorar…?") se corrige
    como pide ese portal (Argentina: sin signos; Chile: con ¡!) y las líneas
    con un signo sin par se resuelven en ``_rule_question_balance``."""
    out = []
    for i, seg in enumerate(segments):
        text = str(seg.get("text") or "")
        if "?" not in text and "¿" not in text:
            continue
        if profile is not None and _question_balance_broken(text):
            continue
        for m in re.finditer(r"¿[^?¿]*\??|^[^¿?]*\?", text):
            clause = m.group(0)
            body = clause.replace("¿", "").replace("?", "").strip()
            words = _words(body)
            if not words:
                continue
            first = words[0]
            alternatives = []
            required = True
            if _EXCLAMATIVE.search(body):
                why, mode_ = "Es una exclamación: va con ¡ !", "exclaim"
                if profile is not None and profile.get("exclaim") == "remove_question":
                    why, mode_ = "Es una exclamación: en Argentina va sin signos", "remove_question"
                    alternatives.append({
                        "label": "Con ¡ !", "why": "",
                        "fix": {"type": "punctuation", "mode": "exclaim", "clause": clause},
                    })
                elif profile is not None:
                    alternatives.append({
                        "label": "Sin signos", "why": "",
                        "fix": {"type": "punctuation", "mode": "remove_question", "clause": clause},
                    })
            elif {w.lower() for w in words} & _INTERROGATIVES:
                continue  # ya pregunta con tilde ("¿que dónde llega…?")
            elif fold(first) in _ACCENTED_INTERROGATIVE and first.lower() not in _INTERROGATIVES:
                accent = _ACCENTED_INTERROGATIVE[fold(first)]
                if fold(first) in _RELATIVE_NOT_QUESTION:
                    why = f"«{first}» sin tilde no pregunta: van sin signos"
                    mode_, alt_mode, alt_label = "remove_question", "accent_question", f"Es pregunta: «{accent}»"
                else:
                    # "¿Que hora es?" pide tilde; "¿Que el mundo gira al revés?"
                    # no: se sugiere, no se exige.
                    why = f"Si es pregunta, «{first}» lleva tilde"
                    mode_, alt_mode, alt_label = "accent_question", "remove_question", "No es pregunta"
                    required = False
                alternatives.append({
                    "label": alt_label, "why": "",
                    "fix": {"type": "punctuation", "mode": alt_mode, "clause": clause},
                })
            elif fold(" ".join(words[:3])).startswith("a ver si"):
                why, mode_ = "«A ver si…» no es una pregunta", "remove_question"
            else:
                continue
            out.append({
                "kind": "question_marks", "line": i, "required": required,
                "style_rule": profile is not None,
                "title": "Signos de pregunta", "why": why,
                "fix": {"type": "punctuation", "mode": mode_, "clause": clause},
                "alternatives": alternatives, "action": "Corregir",
            })
    return out


def _title_words(title: str) -> list[str]:
    title = unicodedata.normalize("NFC", str(title or ""))
    title = re.sub(r"\(.*?\)|\[.*?\]", " ", title)
    title = re.split(r"\s[-–—]\s|\sft\.?\s|\sfeat\.?\s", title, flags=re.I)[0]
    return _words(title)


def _rule_title(segments: list[dict], title: str) -> list[dict]:
    """Sólo los dos errores de título que UMG devolvió: a la letra le falta la
    "s" final que tiene el título ("vuelva" / "Vuelvas", "lavártelo" /
    "Lavartelos"), o junta lo que el título separa ("Porque" / "Por qué").
    Cualquier otra diferencia con el título puede ser la letra real."""
    words = _title_words(title)
    folded = [fold(w) for w in words]
    if len(words) < 2 or len("".join(folded)) < 8:
        return []
    out = []
    for i, seg in enumerate(segments):
        raw = str(seg.get("text") or "").split()
        core = [fold(_split_punct(w)[1]) for w in raw]
        n = len(words)
        hits = []
        for k in range(0, len(raw) - n + 1):
            span = core[k:k + n]
            diffs = [j for j in range(n) if span[j] != folded[j]]
            if len(diffs) == 1 and folded[diffs[0]] == span[diffs[0]] + "s":
                j = diffs[0]
                fixed = list(raw[k:k + n])
                lead, body, trail = _split_punct(fixed[j])
                fixed[j] = f"{lead}{body}s{trail}"
                hits.append((k, n, " ".join(fixed)))
        if not hits:
            for k in range(0, len(raw) - (n - 1) + 1):
                span = core[k:k + n - 1]
                if "".join(span) == "".join(folded) and span != folded:
                    hits.append((k, n - 1, _replacement_for(
                        raw[k:k + n - 1], [{"raw": w.lower()} for w in words],
                        at_line_start=k == 0)))
        for k, size, replacement in hits[:1]:
            out.append({
                "kind": "title_spelling", "line": i, "required": True,
                "title": "Como en el título",
                "why": f"El título dice «{' '.join(words)}»",
                "fix": {"type": "replace", "find": " ".join(raw[k:k + size]),
                        "replace": replacement, "scope": "all"},
                "action": "Corregir",
            })
    return out


def _rule_accents(segments: list[dict]) -> list[dict]:
    forms: dict[str, Counter] = defaultdict(Counter)
    for seg in segments:
        for w in _words(seg.get("text")):
            forms[fold(w)][w.lower()] += 1
    out = []
    for base, variants in forms.items():
        if len(variants) < 2 or len(base) < 3 or base in _DIACRITIC_PAIRS:
            continue
        accented = [v for v in variants if v != base]
        # bajo/bajó, quedara/quedará, esta/está: la tilde en la última letra
        # cambia la palabra, no es un error de escritura.
        accented = [v for v in accented if fold(v[-1]) == v[-1]]
        if not accented:
            continue
        best = max(accented, key=lambda v: variants[v])
        others = sum(c for v, c in variants.items() if v != best)
        # Obligatorio sólo si la forma con tilde domina la canción ("Mío" x5,
        # "Mio" x1); si está pareja, puede ser otra palabra: sugerencia.
        required = variants[best] >= 2 * others
        for i, seg in enumerate(segments):
            for w in _words(seg.get("text")):
                if fold(w) == base and w.lower() != best:
                    out.append({
                        "kind": "accent_inconsistent", "line": i, "required": required,
                        "title": "Tildes distintas",
                        "why": f"En la canción aparece «{best}» y también «{w.lower()}»",
                        "fix": {"type": "replace", "find": w, "replace": _match_case(w, best),
                                "scope": "all"},
                        "action": "Unificar",
                    })
    return out


# --------------------------------------------------------------------------
# Reglas de perfil UMG (punto final, paréntesis, tildes que faltan, preguntas
# sin signos). Sólo corren con ``portal``; ninguna toca lo que se canta.
# --------------------------------------------------------------------------

_INITIALS_END = re.compile(r"(?:\b[^\W\d_]\.){2,}$", re.UNICODE)


def _rule_terminal_period(segments: list[dict]) -> list[dict]:
    """UMG nunca quiere punto al final de la línea ("Para no volver.",
    "Lejos de vos."). Los puntos suspensivos y las siglas ("V.S.D.") quedan."""
    out = []
    for i, seg in enumerate(segments):
        text = str(seg.get("text") or "")
        if not has_terminal_line_period(text) or _INITIALS_END.search(text.rstrip()):
            continue
        fixed = text.rstrip()[:-1].rstrip()
        if not _words(fixed):
            continue
        out.append({
            "kind": "terminal_period", "line": i, "required": True, "style_rule": True,
            "title": "Punto final", "why": "Las líneas no llevan punto al final",
            "fix": {"type": "set_text", "text": fixed, "expect": _key_text(text)},
            "action": "Quitar", "dismiss": "Dejar el punto",
        })
    return out


def _rule_parentheses(segments: list[dict]) -> list[dict]:
    """UMG Argentina pidió sacar paréntesis 6 veces ("sacar paréntesis a la
    frase", "(AY, AY, AY)" de más) pero aceptó otros 22 en versiones
    finales: se sugiere, no bloquea. El texto queda, los signos no."""
    out = []
    for i, seg in enumerate(segments):
        text = str(seg.get("text") or "")
        if "(" not in text and ")" not in text:
            continue
        fixed = re.sub(r"\s*[()]\s*", " ", text)
        fixed = re.sub(r"\s+([,.;:!?])", r"\1", fixed)
        fixed = re.sub(r"\s{2,}", " ", fixed).strip()
        if not _words(fixed) or fixed == text:
            continue
        out.append({
            "kind": "parentheses", "line": i, "required": False, "style_rule": True,
            "title": "Paréntesis", "why": "En Argentina los coros y ecos van sin paréntesis",
            "fix": {"type": "set_text", "text": fixed, "expect": _key_text(text)},
            "action": "Quitar", "dismiss": "Dejar los paréntesis",
        })
    return out


# Palabras que sin tilde no existen (o son otra palabra rarísima en una
# canción). Nada de pares que cambian el sentido (esta/está, mas/más,
# sabia/sabía, hacia/hacía, seria/sería, venia/venía, vera/verá…).
_ACCENT_LEXICON = {
    w.replace("á", "a").replace("é", "e").replace("í", "i").replace("ó", "o")
     .replace("ú", "u"): w
    for w in (
        # Imperfecto -ía de verbos -er/-ir (ARDÍAN, UMG Chile).
        *(f"{stem}{end}" for stem in (
            "había", "tenía", "podía", "quería", "decía", "sentía", "vivía", "creía",
            "veía", "leía", "oía", "traía", "caía", "pedía", "perdía", "mentía",
            "seguía", "conocía", "entendía", "existía", "latía", "partía", "dormía",
            "moría", "salía", "volvía", "ardía", "dolía", "reía", "sonreía", "comía",
            "bebía", "corría", "escribía", "sufría", "abría", "cubría", "ponía",
            "temía", "debía", "parecía", "merecía", "crecía", "nacía",
            "prefería", "elegía", "huía", "fingía", "subía",
        ) for end in ("", "n", "s")),
        # Futuro que no choca con el subjuntivo -ra (DARÁN, UMG Argentina).
        *(f"{stem}{end}" for stem in (
            "será", "estará", "tendrá", "podrá", "habrá", "hará", "dará", "vendrá",
            "dirá", "sabrá", "querrá", "saldrá", "pondrá", "valdrá", "volverá",
            "morirá", "vivirá", "sentirá", "dormirá", "verá",
        ) for end in ("", "n", "s") if f"{stem}{end}" not in {"verá", "verás"}),
        "irán",
        # Voseo sin par sin tilde.
        "querés", "tenés", "podés", "venís", "decís", "sentís", "pedís", "vivís",
        "salís", "dormís",
        # Sustantivos y adverbios de uso frecuente en las letras.
        "día", "días", "mío", "mía", "míos", "mías", "todavía", "alegría", "melodía",
        "poesía", "fantasía", "compañía", "policía", "energía", "armonía", "agonía",
        "rebeldía", "cobardía", "valentía", "lejanía", "travesía", "también",
        "después", "jamás", "además", "detrás", "atrás", "quizás", "aquí", "allí",
        "ahí", "allá", "acá", "así", "ojalá", "corazón", "razón", "perdón", "adiós",
        "ningún", "algún", "según", "común", "país", "raíz", "maíz", "baúl", "oído",
        "reír", "sonreír", "oír", "fácil", "difícil", "ángel", "ángeles", "árbol",
        "lágrima", "lágrimas", "música", "único", "única", "pájaro", "pájaros",
        "café", "están", "frío", "demás", "compás", "sofá",
        "mágico", "mágica", "teléfono", "pétalos", "lámpara", "brújula",
    )
}
_GERUND_CLITIC = re.compile(
    r"^(?P<stem>[a-zñ]+?)(?P<g>ando|iendo|yendo)"
    r"(?P<cl>(?:me|te|se|nos|lo|la|le|los|las|les){1,2})$")
_ESTA_NEXT = {
    "de", "en", "bien", "mal", "aqui", "ahi", "alli", "aca", "alla", "lejos",
    "cerca", "muy", "tan", "mas", "con", "sin", "para", "conmigo", "contigo",
}
_ENGLISH = {
    "the", "you", "your", "and", "is", "are", "to", "of", "it", "my", "i", "i'm",
    "im", "don't", "dont", "love", "baby", "with", "this", "that", "what", "all",
    "need", "gonna", "get", "we", "just", "can", "never", "know", "yeah", "she",
    "he", "they", "will", "was", "for", "like", "want",
}


def _looks_english(words: list[str]) -> bool:
    return sum(1 for w in words if w.lower() in _ENGLISH) >= 2


def _accented(word: str, next_word: str | None) -> str | None:
    """La forma con tilde de ``word`` si la falta de tilde es un error sin
    ambigüedad; ``None`` si no."""
    lower = word.lower()
    if any(c in "áéíóúü" for c in lower):  # ya tiene alguna tilde
        return None
    if lower in _ACCENT_LEXICON:
        return _ACCENT_LEXICON[lower]
    m = _GERUND_CLITIC.match(lower)
    if m and len(m.group("stem")) >= 1:
        accent = {"ando": "ándo", "iendo": "iéndo", "yendo": "yéndo"}[m.group("g")]
        return m.group("stem") + accent + m.group("cl")
    if len(lower) >= 5 and re.search(r"[^s][cs]ion$", lower):
        return lower[:-3] + "ión"
    if lower in {"esta", "estas"}:
        follower = fold(next_word or "")
        if next_word is None or follower in _ESTA_NEXT or re.search(r"(ando|iendo|yendo)$", follower):
            return "está" if lower == "esta" else "estás"
    return None


def _rule_missing_accents(segments: list[dict], required: bool) -> list[dict]:
    """Tildes que faltan sin dudas ("ARDIAN", "Descubriendose", "esta de
    más", "daran"). Respeta mayúsculas; no mira líneas en inglés."""
    out = []
    for i, seg in enumerate(segments):
        text = unicodedata.normalize("NFC", str(seg.get("text") or ""))
        tokens = text.split()
        words = _words(text)
        if not words or _looks_english(words):
            continue
        for k, raw in enumerate(tokens):
            body = _split_punct(raw)[1]
            if not body or not _WORD_RE.fullmatch(body):
                continue
            trail = _split_punct(raw)[2]
            next_word = None
            if k + 1 < len(tokens) and not re.search(r"[.;:!?…]", trail):
                # "Y esta, la más linda": después de una coma no se decide.
                next_word = "," if "," in trail else _split_punct(tokens[k + 1])[1]
            fixed = _accented(body, next_word)
            if not fixed or fold(fixed) != fold(body):
                continue
            contextual = body.lower() in {"esta", "estas"}
            out.append({
                "kind": "accent_missing", "line": i, "required": required,
                "style_rule": True, "title": "Falta una tilde",
                "why": f"Se escribe «{fixed}»",
                "fix": {"type": "replace", "find": body, "replace": _match_case(body, fixed),
                        "scope": "one" if contextual else "all",
                        **({"at_word": k} if contextual else {})},
                "action": "Corregir",
            })
    return out


_ENCLITICS = {"me", "te", "se", "la", "lo", "le", "nos", "los", "las", "les", "sela", "selo"}
_REAL_COMPOUNDS = {
    "porque", "porqué", "sino", "aunque", "también", "tampoco", "adonde", "quizás",
    "enseguida", "deprisa", "sinvergüenza", "sinfín", "sobretodo", "contracorriente",
    "damajuana", "quesillo", "quesillos", "bienvenido", "bienvenida", "mediodía",
}


def _rule_joined(segments: list[dict], ear_bigrams: set[tuple[str, str]],
                 ear_vocab: set[str]) -> list[dict]:
    """Dos palabras pegadas: sólo si un oído las escuchó SEPARADAS y seguidas
    ("logro entender", "si esto") y ninguno la escuchó junta. Así
    "Desnúdate", "comerme" o "porque" nunca se separan."""
    out = []
    for i, seg in enumerate(segments):
        for raw in str(seg.get("text") or "").split():
            # Coma sin espacio ("vuelvo,vuelvo"): siempre es un error de tipeo.
            if re.search(r"[^\W\d_][,;][^\W\d_]", raw):
                fixed = re.sub(r"([,;])(?=[^\W\d_])", r"\1 ", raw)
                out.append({
                    "kind": "joined_words", "line": i, "required": True,
                    "title": "Falta un espacio", "why": "Después de la coma va un espacio",
                    "fix": {"type": "replace", "find": raw, "replace": fixed, "scope": "all"},
                    "action": "Separar",
                })
                continue
            word = _split_punct(raw)[1]
            tok = norm_token(word)
            if len(tok) < 5 or fold(word) in _REAL_COMPOUNDS or tok in ear_vocab:
                continue
            for k in range(2, len(tok) - 1):
                left, right = tok[:k], tok[k:]
                if right in _ENCLITICS or (left, right) not in ear_bigrams:
                    continue
                cut = len(word) - len(right)
                fixed = word[:cut] + " " + word[cut:].lower()
                if fixed == word:
                    continue
                out.append({
                    "kind": "joined_words", "line": i, "required": True,
                    "title": "Palabras pegadas", "why": f"«{word}» son dos palabras",
                    "fix": {"type": "replace", "find": word, "replace": fixed, "scope": "all"},
                    "action": "Separar",
                })
                break
    return out


def _bigrams(*texts: str) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for text in texts:
        toks = [t["tok"] for t in _ear_tokens(text)]
        out.update(zip(toks, toks[1:]))
    return out


def _rule_orphans(segments: list[dict]) -> list[dict]:
    out = []
    for i, seg in enumerate(segments):
        words = _words(seg.get("text"))
        if len(words) != 1 or fold(words[0]) not in _ORPHANS:
            continue
        nxt = segments[i + 1] if i + 1 < len(segments) else None
        prev = segments[i - 1] if i > 0 else None
        gap_next = _f(nxt.get("start")) - _f(seg.get("end")) if nxt else 99.0
        gap_prev = _f(seg.get("start")) - _f(prev.get("end")) if prev else 99.0
        direction = "next" if gap_next <= gap_prev else "previous"
        if min(gap_next, gap_prev) > 2.5:
            continue
        other = nxt if direction == "next" else prev
        out.append({
            "kind": "orphan_word", "line": i, "required": True,
            "title": "Palabra sola en pantalla",
            "why": f"«{words[0]}» queda sola; va con la línea {'siguiente' if direction == 'next' else 'anterior'}",
            "fix": {"type": "merge", "direction": direction,
                    "other_segment_id": other.get("segment_id"),
                    "expect": _key_text(seg.get("text"))},
            "preview_after": (
                f"{str(seg.get('text') or '').strip()} {str(other.get('text') or '').strip()}"
                if direction == "next" else
                f"{str(other.get('text') or '').strip()} {str(seg.get('text') or '').strip()}"
            ),
            "action": "Unir",
        })
    return out


def _rule_phrase_structure(segments: list[dict]) -> list[dict]:
    """Review long cards and repeated phrases before musical segmentation.

    Repetition can be musically intentional. This is a listening suggestion,
    never a text correction or a source of guessed split timestamps. In
    particular, matching words here does not validate old word-level timing.
    """
    out = []
    for index, segment in enumerate(segments):
        text = unicodedata.normalize("NFC", str(segment.get("text") or "")).strip()
        words = _words(text)
        long_card = (len(words) > PHRASE_REVIEW_MAX_WORDS
                     or len(text) > PHRASE_REVIEW_MAX_CHARS)
        duration = _f(segment.get("end")) - _f(segment.get("start"))
        if duration < 4 and not long_card:
            continue
        tokens = [word.casefold() for word in words]
        phrase = None
        for width in (range(min(6, len(tokens) // 2), 2, -1) if duration >= 4 else ()):
            seen = {}
            for start in range(len(tokens) - width + 1):
                key = tuple(tokens[start:start + width])
                # Short, uniform adlibs such as "oh oh oh" aren't evidence
                # of phrases being packed into the same display card.
                if len(set(key)) < 2 or not any(len(word) >= 4 for word in key):
                    continue
                first = seen.setdefault(key, start)
                if start >= first + width:
                    phrase = " ".join(words[first:first + width])
                    break
            if phrase:
                break
        if phrase or long_card:
            segment_id = segment.get("segment_id")
            if segment_id is None:
                segment_id = segment.get("_id")
            if segment_id is None:
                segment_id = f"index:{index}"
            # A musical decision belongs to this occurrence and timing.
            # Accepting one chorus must not hide an unchecked repetition.
            identity = json.dumps([
                str(segment_id), _f(segment.get("start")), _f(segment.get("end")),
                unicodedata.normalize("NFC", str(segment.get("text") or "")),
            ], ensure_ascii=False)
            out.append({
                "kind": "phrase_structure", "line": index,
                "key": "phrase_structure:" + hashlib.sha256(identity.encode()).hexdigest(),
                "required": False, "listen": True,
                "title": "Revisar división de frases",
                "why": (f"«{phrase}» se repite dentro de la misma tarjeta. "
                        "Escuchá si conviene mostrar las frases por separado."
                        if phrase else
                        f"Esta tarjeta tiene {len(words)} palabras y {len(text)} caracteres. "
                        "Escuchá dónde dividirla en frases musicales más cortas."),
                "sources": set(), "fix": {"type": "inspect_structure"},
                "action": "Escuchar", "dismiss": "Está bien así",
            })
    return out


def _rule_memory(segments: list[dict], pairs: dict[str, str],
                 witness: list[dict]) -> list[dict]:
    out = []
    if not pairs:
        return out
    for i, seg in enumerate(segments):
        text = str(seg.get("text") or "")
        a, b = _f(seg.get("start")) - 2.0, _f(seg.get("end")) + 2.0
        heard_here = {norm_token(w["word"]) for w in witness if a <= w["start"] <= b}
        for raw in text.split():
            word = _split_punct(raw)[1]
            right = pairs.get(fold(word))
            if not right or fold(right) in {fold(w) for w in _words(text)}:
                continue
            corroborated = norm_token(right) in heard_here
            out.append({
                "kind": "correction_memory", "line": i, "required": corroborated,
                "title": "Ya se corrigió en otra canción",
                "why": f"En este artista «{word}» se corrigió a «{right}»",
                "sources": {"memory"} | ({"witness"} if corroborated else set()),
                "fix": {"type": "replace", "find": word, "replace": _match_case(word, right),
                        "scope": "all"},
                "action": "Corregir",
            })
    return out


# --------------------------------------------------------------------------
# Voseo (sólo portal Argentina).
#
# La máquina normaliza al español neutro ("querés" → "quieres", "vení" →
# "ven", "anotate" → "anótate", "Te llevás" → "Te llevas") y los oídos no lo
# ven: comparan sin tildes, así que "llevas"/"llevás" les parecen iguales y
# "quieres"/"queres" se descarta como diferencia de escritura. La regla mira
# palabra por palabra, CON tildes, qué escribió cada oído en esa posición.
#
# Nunca vosea a ciegas: una balada, un folklore o un artista extranjero
# tutean de verdad. Sólo propone con evidencia:
# - prioritario (``required``, se lista primero; no bloquea la aprobación):
#   dos oídos oyeron la forma de vos, o uno la oyó y la canción ya vosea en
#   otra línea;
# - sugerencia: un solo oído, o sólo el voseo de la propia canción (y nunca
#   para formas que también son otra palabra: "ven", "mira", "ganas").
# La letra oficial que dice la forma de tú veta la inferencia.
# --------------------------------------------------------------------------

VOSEO_PORTALS = {"argentina"}


def _heard_form(raw: str) -> str:
    return unicodedata.normalize("NFC", _split_punct(str(raw or ""))[1]).lower()


def _ear_says(heard: str, form: str, other: str) -> bool:
    """``heard`` es ``form`` y no ``other``. Sin tildes alcanza sólo si las dos
    formas se escriben distinto ("queres" es vos; "llevas" no dice nada)."""
    if heard == form:
        return True
    return fold(heard) == fold(form) and fold(form) != fold(other)


def _ear_word_map(screen: list[dict], tokens: list[dict]) -> dict[int, dict]:
    """Palabra del oído en la misma posición que cada palabra de la pantalla
    (tramos iguales y reemplazos uno a uno)."""
    if not screen or not tokens:
        return {}
    out: dict[int, dict] = {}
    for tag, i1, i2, j1, j2 in aligned_opcodes([s["tok"] for s in screen], [t["tok"] for t in tokens]):
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for k in range(i2 - i1):
                out[i1 + k] = tokens[j1 + k]
    return out


def _timed_witness_tokens(witness: list[dict]) -> list[dict]:
    out = []
    for w in witness:
        raw = str(w.get("word") or "")
        tok = norm_token(raw)
        if tok and tok not in _FILLERS and not _NON_LATIN.search(raw):
            out.append({"tok": tok, "raw": raw, "start": _f(w.get("start"))})
    return out


def _rule_voseo(segments: list[dict], screen: list[dict], ears: dict[str, list[dict]],
                human_edited: dict[int, set[str]]) -> list[dict]:
    maps = {src: _ear_word_map(screen, toks) for src, toks in ears.items() if toks}

    def heard_at(src: str, idx: int) -> str | None:
        tok = maps.get(src, {}).get(idx)
        if tok is None:
            return None
        if "start" in tok:
            seg = segments[screen[idx]["line"]]
            if not (_f(seg.get("start")) - 2.0 <= tok["start"] <= _f(seg.get("end")) + 2.0):
                return None  # el testigo lo oyó en otra repetición
        return _heard_form(tok["raw"])

    # Un oído que en esa línea escribió tú ("quiereme", "Ámame") no sabe
    # nada de tildes ahí: su "besame" sin tilde no es un voseo.
    tu_lines: set[tuple[str, int]] = set()
    for idx, s in enumerate(screen):
        pair = voseo_pair(_split_punct(s["raw"])[1])
        if pair is None:
            continue
        for src in maps:
            h = heard_at(src, idx)
            if h and _ear_says(h, pair.tu, pair.vos) and not _ear_says(h, pair.vos, pair.tu):
                tu_lines.add((src, s["line"]))

    def says_vos(src: str, idx: int, pair) -> bool:
        h = heard_at(src, idx)
        if not h or not _ear_says(h, pair.vos, pair.tu):
            return False
        accent_only = fold(pair.tu) == fold(pair.vos)
        return not (accent_only and (src, screen[idx]["line"]) in tu_lines)

    marker_lines = {s["line"] for s in screen if is_vos_marker(_split_punct(s["raw"])[1])}
    ear_marker_lines = {
        screen[idx]["line"] for src in maps for idx in maps[src]
        if (h := heard_at(src, idx)) and is_vos_marker(h)
    }
    out = []
    for idx, s in enumerate(screen):
        word = _split_punct(s["raw"])[1]
        pair = voseo_pair(word)
        if pair is None:
            continue
        seg = segments[s["line"]]
        line_words = _words(seg.get("text"))
        if _looks_english(line_words):
            continue
        heard = {src for src in maps if says_vos(src, idx, pair)}
        official = heard_at("official", idx) if "official" in maps else None
        official_tu = official is not None and _ear_says(official, pair.tu, pair.vos)
        song_vos = bool((marker_lines | ear_marker_lines) - {s["line"]})
        edited = any(s["tok"] in span.split() for span in human_edited.get(s["line"], ()))
        if heard:
            if official_tu and len(heard) < 2:
                continue
            required = (len(heard) >= 2 or song_vos) and not official_tu and not edited
        else:
            prev = screen[idx - 1] if idx > 0 and screen[idx - 1]["line"] == s["line"] else None
            explicit_tu = any(w.lower() in TU_MARKERS for w in line_words if w.lower() != pair.tu)
            if (not song_vos or pair.ambiguous or official_tu or edited or explicit_tu
                    or (prev is not None and is_determiner(prev["tok"]))):
                continue
            required = False
        sources = set(heard)
        if heard:
            why = f"En Argentina va «{pair.vos}». {_why(sources)}"
        else:
            why = f"La canción usa voseo en otras líneas: en Argentina va «{pair.vos}»"
        out.append({
            "kind": "voseo", "line": s["line"], "required": required,
            "title": "Voseo", "why": why, "sources": sources,
            "fix": {"type": "replace", "find": word, "replace": _match_case(word, pair.vos),
                    "at_word": s["pos"], "scope": "one"},
            "action": "Corregir", "dismiss": "Se canta así",
            "_tu": norm_token(pair.tu), "_vos": norm_token(pair.vos), "_form": pair.vos,
            "_can_require": not official_tu and not edited,
        })
    return out


def _absorb_voseo_ear_items(items: list[dict], voseo: list[dict]) -> list[dict]:
    """Un oído que propone lo mismo que el voseo ("ven" → "vení", "Tú eres"
    → "Vos sos") no es otro punto: suma su fuente a los puntos de voseo."""
    if not voseo:
        return items
    by_line: dict[int, list[dict]] = defaultdict(list)
    for v in voseo:
        by_line[v["line"]].append(v)
    kept = []
    for item in items:
        fix = item.get("fix") or {}
        if item.get("kind") == "heard_different" and fix.get("type") == "replace":
            find, repl = _key_text(fix.get("find")).split(), _key_text(fix.get("replace")).split()
            covering = [v for v in by_line.get(item.get("line"), ()) if v["_tu"] in find]
            swap = {v["_tu"]: v["_vos"] for v in covering}
            if covering and [swap.get(t, t) for t in find] == repl:
                for v in covering:
                    v["sources"] |= set(item.get("sources") or ())
                continue
        kept.append(item)
    for v in voseo:
        if v["sources"]:
            v["required"] = v["required"] or (len(v["sources"]) >= 2 and v["_can_require"])
            v["why"] = f"En Argentina va «{v['_form']}». {_why(v['sources'])}"
        for key in ("_tu", "_vos", "_form", "_can_require"):
            v.pop(key, None)
    return kept


def _map_to_current(segments: list[dict], orig: dict) -> int | None:
    """Línea actual que corresponde a una línea de la máquina: por identidad
    si se conservó, si no por solapamiento en el tiempo."""
    sid = orig.get("segment_id")
    if sid:
        for i, seg in enumerate(segments):
            if seg.get("segment_id") == sid:
                return i
    a, b = _f(orig.get("start")), _f(orig.get("end"))
    best, best_overlap = None, 0.0
    for i, seg in enumerate(segments):
        overlap = min(b, _f(seg.get("end"))) - max(a, _f(seg.get("start")))
        if overlap > best_overlap:
            best, best_overlap = i, overlap
    if best is None or best_overlap < 0.5 * max(0.1, b - a):
        return None
    return best


def _rule_chorus(segments: list[dict], original_segments: Any) -> list[dict]:
    """Un coro corregido sólo en algunas repeticiones: lo que más veces pide
    UMG ("corregir en todos los coros"). Se detecta cuando la máquina había
    escrito varias líneas iguales y una persona corrigió sólo algunas."""
    originals = [s for s in (original_segments or []) if isinstance(s, dict)]
    groups: dict[str, list[dict]] = defaultdict(list)
    for orig in originals:
        key = _key_text(orig.get("text"))
        if len(key.split()) >= 3:
            groups[key].append(orig)
    out = []
    for key, members in groups.items():
        if len(members) < 2 or len(members) > 40:
            continue
        mapped = [_map_to_current(segments, m) for m in members]
        current = [(i, str(segments[i].get("text") or "")) for i in mapped if i is not None]
        if len({i for i, _ in current}) < 2:
            continue

        # Sólo correcciones del mismo coro, no líneas unidas o reordenadas:
        # misma cantidad de palabras (±2) y mayormente las mismas.
        def is_correction(text: str) -> bool:
            a, b = key.split(), _key_text(text).split()
            return abs(len(a) - len(b)) <= 2 and difflib.SequenceMatcher(a=a, b=b).ratio() >= 0.6
        edited = [(i, t) for i, t in current if _key_text(t) != key and is_correction(t)]
        untouched = [i for i, t in current if _key_text(t) == key]
        if not edited or not untouched:
            continue
        variants = Counter(_key_text(t) for _, t in edited)
        best_key = variants.most_common(1)[0][0]
        best_text = next(t for _, t in edited if _key_text(t) == best_key)
        for i in sorted(set(untouched)):
            out.append({
                # Sugerencia: a veces la corrección de una repetición trae un
                # error de tipeo, y propagarla lo multiplicaría.
                "kind": "chorus_propagate", "line": i, "required": False,
                "title": "Coro corregido en parte",
                "why": f"Esta frase se repite {len(current)} veces y la corregiste en {len(edited)}",
                "fix": {"type": "set_text", "text": best_text, "expect": key},
                "action": "Igualar",
                "dismiss": "Esta repetición es distinta",
            })
    return out


def _rule_layout_official(segments: list[dict], screen: list[dict],
                          official: list[dict], ops: list[tuple]) -> list[dict]:
    """Cortes de línea como en la letra oficial cuando la pantalla deja 1-3
    palabras del borde en la línea equivocada ("¿Cuando vuelvas quiero /
    Verte a solas" → "Cuando vuelvas / Quiero verte a solas", UMG #121)."""
    to_official: dict[int, int] = {}
    for tag, i1, i2, j1, _j2 in ops:
        if tag == "equal":
            for k in range(i2 - i1):
                to_official[i1 + k] = official[j1 + k]["line"]
    by_line: dict[int, list[int]] = defaultdict(list)
    for idx, s in enumerate(screen):
        by_line[s["line"]].append(idx)
    out = []
    lines = sorted(by_line)
    for a, b in zip(lines, lines[1:]):
        if b != a + 1:
            continue
        ta, tb = by_line[a], by_line[b]
        if any(i not in to_official for i in ta + tb):
            continue
        la, lb = [to_official[i] for i in ta], [to_official[i] for i in tb]
        moved_tail = [k for k in range(len(ta)) if la[k] == lb[0] and la[0] != lb[0]]
        moved_head = [k for k in range(len(tb)) if lb[k] == la[-1] and lb[-1] != la[-1]]
        raw_a = str(segments[a].get("text") or "").split()
        raw_b = str(segments[b].get("text") or "").split()
        def lower_first(word: str) -> str:
            return word[:1].lower() + word[1:] if word[:1].isupper() and word[1:] == word[1:].lower() else word
        if moved_tail and 1 <= len(moved_tail) <= 3 and moved_tail[-1] == len(ta) - 1:
            cut = screen[ta[moved_tail[0]]]["pos"]
            # La palabra que abría la línea siguiente deja de abrirla.
            new_a = raw_a[:cut]
            new_b = raw_a[cut:] + ([lower_first(raw_b[0])] + raw_b[1:] if raw_b else [])
        elif moved_head and 1 <= len(moved_head) <= 3 and moved_head[0] == 0:
            cut = screen[tb[moved_head[-1]]]["pos"] + 1
            moved = raw_b[:cut]
            new_a = raw_a + ([lower_first(moved[0])] + moved[1:] if moved else [])
            new_b = raw_b[cut:]
        else:
            continue
        if not new_a or not new_b:
            continue
        text_a, text_b = " ".join(new_a), " ".join(new_b)
        text_b = text_b[:1].upper() + text_b[1:]
        out.append({
            "kind": "layout_official", "line": a, "required": False,
            "title": "Corte de línea", "why": "Así corta la frase la letra oficial",
            "fix": {"type": "relayout", "lines": [
                {"segment_id": segments[a].get("segment_id"), "text": text_a,
                 "expect": _key_text(segments[a].get("text"))},
                {"segment_id": segments[b].get("segment_id"), "text": text_b,
                 "expect": _key_text(segments[b].get("text"))},
            ]},
            "preview_before": f"{segments[a].get('text')} / {segments[b].get('text')}",
            "preview_after": f"{text_a} / {text_b}",
            "action": "Cortar así",
        })
    return out


def _rule_voice_timing(segments: list[dict], machine_evidence: Any, enforce: bool) -> list[dict]:
    """La línea entra antes de la voz, entra tarde o se va antes de que
    termine el canto, medido con los alineadores guardados (ver
    ``lyric_timing_review``). Reemplaza a la vieja regla con los tiempos del
    testigo whisper-1, que sobre 298 canciones aprobadas dio 52 avisos y
    acertó 1 pedido. Prioritario (``required``) sólo lo inequívoco y sólo en
    ``enforce``; como toda la Revisión rápida, no bloquea la aprobación."""
    out = []
    for finding in find_timing_issues(segments, machine_evidence):
        text = describe(finding)
        line_text = str(segments[finding["line"]].get("text") or "")
        fix = {"type": "timing", finding["field"]: finding["proposed"],
               # El editor no aplica el arreglo si la línea ya no está donde
               # la vio el servidor (la movieron a mano después).
               f"expect_{finding['field']}": finding["current"]}
        out.append({
            "kind": TIMING_KIND[finding["kind"]], "line": finding["line"],
            "required": bool(enforce and finding["required"]),
            "title": text["title"], "why": text["why"],
            "sources": set(finding["sources"]), "fix": fix,
            "preview_before": line_text, "preview_after": line_text,
            "action": text["action"], "dismiss": "Está bien así",
        })
    return out


# --------------------------------------------------------------------------
# Armado final.
# --------------------------------------------------------------------------

def _insert_preview(segments: list[dict], line: int, fix: dict) -> str:
    before = str(segments[line].get("text") or "")
    tokens = before.split()
    at = max(0, min(len(tokens), int(fix.get("insert_at_word") or 0)))
    words = fix.get("text", "")
    if at == 0 and tokens:
        words = words[:1].upper() + words[1:]
        first = tokens[0]
        if first[:1].isupper() and first[1:] == first[1:].lower():
            tokens = [first[:1].lower() + first[1:]] + tokens[1:]
    return " ".join(tokens[:at] + [words] + tokens[at:])


def _preview(segments: list[dict], line: int, fix: dict) -> tuple[str, str]:
    before = str(segments[line].get("text") or "") if 0 <= line < len(segments) else ""
    if fix["type"] == "punctuation":
        return before, apply_punctuation(before, fix["mode"], fix.get("clause"))
    if fix["type"] == "replace":
        after = replace_words(before, fix["find"], fix["replace"],
                              at_word=fix.get("at_word"), scope=fix.get("scope", "all"))
        return before, after if after is not None else before
    if fix["type"] == "insert":
        return before, _insert_preview(segments, line, fix)
    if fix["type"] == "set_text":
        return before, fix["text"]
    return before, before


def _item_key(kind: str, fix: dict, line_text: str = "") -> str:
    """Identidad estable de un punto: no depende de tiempos ni de posiciones,
    así mover una línea no revive lo que ya se decidió."""
    if fix["type"] == "replace":
        return f"{kind}:{_key_text(fix['find'])}>{_key_text(fix['replace'])}"
    if fix["type"] == "punctuation":
        return f"{kind}:{fix['mode']}:{_key_text(line_text)}"
    if fix["type"] == "merge":
        return f"{kind}:{fix.get('direction')}:{_key_text(line_text)}"
    if fix["type"] == "set_text":
        return f"{kind}:{fix.get('expect')}>{_key_text(fix['text'])}"
    if fix["type"] == "relayout":
        return f"{kind}:" + "/".join(_key_text(x["text"]) for x in fix["lines"])
    if fix["type"] == "timing":
        return f"{kind}:{_key_text(line_text)}:{'end' if 'end' in fix else 'start'}"
    if fix["type"] == "inspect_structure":
        return f"{kind}:{_key_text(line_text)}"
    return (f"{kind}:+{_key_text(fix.get('text'))}|{fix.get('anchor_before', '')}"
            f"|{fix.get('anchor_after', '')}")


def _occurrence(segments: list[dict], line: int, fix: dict) -> dict:
    seg = segments[line]
    before, after = _preview(segments, line, fix)
    return {
        "line_index": line,
        "line_segment_id": _seg_id(segments, line),
        "start": round(_f(seg.get("start")), 2),
        "end": round(_f(seg.get("end")), 2),
        "before": before,
        "after": after,
        "fix": fix,
    }


def _missing_items(segments, witness, machine) -> list[dict]:
    items = []
    for alert in find_missing_heard_words(segments, witness=witness, machine=machine,
                                          include_dismissed=True):
        sources = {"both": {"machine", "witness"}, "witness": {"witness"},
                   "machine": {"machine"}}[alert["sources"]]
        if alert["action"] == "new_line":
            fix = {"type": "new_line", "text": alert["text"], **alert["new_line"]}
        else:
            fix = {"type": "insert", "text": alert["text"],
                   "anchor_before": alert["anchor_before"],
                   "anchor_after": alert["anchor_after"],
                   "insert_at_word": alert["insert_at_word"]}
        line = alert["line_index"] if alert["line_index"] is not None else 0
        occ = _occurrence(segments, line, fix)
        if fix["type"] == "new_line":
            occ.update({"start": fix["start"], "end": fix["end"], "line_segment_id": None,
                        "before": "", "after": alert["text"][:1].upper() + alert["text"][1:]})
        else:
            occ.update({"start": alert["start"], "end": alert["end"]})
        items.append({
            "kind": "missing", "required": True, "title": "Falta texto",
            "why": _why(sources), "sources": sources, "action": "Agregar",
            "dismiss": "No se canta", "key": alert["key"], "evidence_time": alert["start"],
            "occurrences": [occ], "text": alert["text"],
        })
    return items


def _empty(reason: str | None = None) -> dict:
    return {
        "schema": SCHEMA, "mode": mode(), "items": [], "required_count": 0,
        "suggested_count": 0, "sources": {}, "risk": {
            "level": "high" if reason else "normal", "reasons": [reason] if reason else []},
    }


def build_review(
    segments: list[dict],
    *,
    original_segments: Any = None,
    machine_evidence: Any = None,
    title: str = "",
    official_text: str | None = None,
    memory_pairs: dict[str, str] | None = None,
    portal: str | None = None,
    official_origin: str = "",
) -> dict:
    """Todos los puntos de la letra actual, listos para el editor.

    ``portal`` (``argentina``/``chile``/``umg``) activa el perfil de estilo
    de ese portal de UMG; sin portal, sólo las reglas de siempre."""
    profile = style_profile(portal)
    segments = [
        {**s, "text": unicodedata.normalize("NFC", str(s.get("text") or ""))}
        for s in (segments or []) if isinstance(s, dict)
    ]
    if not segments:
        return _empty()
    screen = _screen_tokens(segments)
    if len(screen) > MAX_REVIEW_TOKENS:
        return _empty("La letra es demasiado larga para la revisión automática")
    witness = witness_words(machine_evidence)
    machine = machine_words(original_segments)
    gemini = gemini_text(machine_evidence)
    official_clean = clean_official(official_text or "")
    items: list[dict] = []

    items.extend(_missing_items(segments, witness, machine))

    blocks: list[dict] = []
    similarity: dict[str, float] = {}
    confirmed_by_official: set[int] = set()
    official_tokens, official_window = _official_ear(screen, official_clean)
    official_ops: list[tuple] = []
    witness_text = " ".join(w["word"] for w in witness)
    voseo_ears: dict[str, list[dict]] = {}
    for source, tokens, timed in (
        ("witness", _ear_tokens(witness_text), witness),
        ("gemini", _ear_tokens(gemini), None),
        ("official", official_tokens, None),
    ):
        if len(tokens) > MAX_REVIEW_TOKENS:
            continue
        found, sim, confirmed = _ear_blocks(segments, screen, tokens, source, timed)
        similarity[source] = round(sim, 3)
        # Un oído que casi no coincide con la pantalla es otra versión o una
        # alucinación: no aporta.
        if sim >= (EAR_MIN_SIMILARITY if source != "witness" else WITNESS_MIN_SIMILARITY):
            blocks.extend(found)
            voseo_ears[source] = _timed_witness_tokens(witness) if source == "witness" else tokens
        if source == "official":
            confirmed_by_official = confirmed
            if tokens:
                official_ops = aligned_opcodes([s["tok"] for s in screen], [t["tok"] for t in tokens])
    same_version = similarity.get("official", 0.0) >= 0.85
    human_edited = _human_edited_lines(segments, original_segments)
    # Diferencias de un oído que no se proponen por duda (borde del fragmento,
    # agregado de otra versión): un arreglo pegado a una de ellas queda a medias.
    withheld: list[tuple[set, int, tuple[int, int]]] = []
    ear_items: list[tuple[dict, tuple[int, int]]] = []
    for block in _merge_ear_blocks(blocks):
        sources = block["sources"]
        only_official = sources == {"official"}
        i1, i2 = block["scr_range"]
        if same_version and "official" not in sources:
            # Veto de la letra oficial: si confirma lo que dice la pantalla,
            # dos oídos que suenan parecido ("ya"/"ella") no la corrigen.
            covered = range(i1, i2) if i2 > i1 else (i1 - 1, i1)
            if all(k in confirmed_by_official for k in covered):
                continue
        if only_official and official_window is not None and _fragment_edge_addition(block, len(screen)):
            # El borde del fragmento corta la letra: lo que sólo la letra
            # oficial agrega antes de la primera o después de la última
            # palabra puede no estar en el audio.
            withheld.append((sources, block["line"], (i1, i2)))
            continue
        if only_official and block["fix"]["type"] == "insert" and (
            not same_version or len(block["diff_heard"]) > 3
        ):
            # Otra versión (en vivo, con partes habladas): lo que sólo la
            # letra oficial agrega no se propone.
            withheld.append((sources, block["line"], (i1, i2)))
            continue
        if block["spelling_only"] and "official" not in sources:
            continue  # "urgo"/"hurgo" sólo lo decide la letra oficial
        if block["fix"]["type"] == "replace" and "official" not in sources and \
                _same_sound(block["fix"]["find"], block["fix"]["replace"]):
            continue  # "de a vara" / "de habara": el mismo sonido, otro corte
        only_function = all(t in _FUNCTION for t in block["diff_heard"] + block["diff_screen"])
        if len(sources) < 2 and only_function and not (only_official and same_version):
            continue
        kind = "heard_different" if block["fix"]["type"] == "replace" else "missing"
        # Si una persona ya cambió ese texto a propósito (por ejemplo, por un
        # pedido del cliente), no se la obliga a volver a decidir: sugerencia.
        edited = block["fix"]["type"] == "replace" and \
            _key_text(block["fix"]["find"]) in human_edited.get(block["line"], set())
        if len(sources) < 2 and not only_official:
            # Un solo oído automático acierta el lugar pero casi nunca el texto
            # (pedidos #112-#131: 48 puntos, texto correcto en 6; y ~1 falsa
            # alarma por canción aprobada). Se ofrece escuchar, no corregir.
            ear_items.append((_listen_item(kind, block["line"], sources, block["fix"]), (i1, i2)))
            continue
        ear_items.append(({
            "kind": kind, "line": block["line"], "required": len(sources) >= 2 and not edited,
            "title": "Se escucha distinto" if kind == "heard_different" else "Falta texto",
            "why": _why(sources), "sources": sources, "fix": block["fix"],
            "alternatives": block.get("alternatives") or [],
            "action": "Corregir" if kind == "heard_different" else "Agregar",
            "dismiss": "Está bien así" if kind == "heard_different" else "No se canta",
        }, (i1, i2)))
    ear_review = _one_click_guard(ear_items, withheld)
    voseo: list[dict] = []
    if str(portal or "").strip().lower() in VOSEO_PORTALS:
        voseo = _rule_voseo(segments, screen, voseo_ears, human_edited)
        ear_review = _absorb_voseo_ear_items(ear_review, voseo)
    items.extend(ear_review)
    items.extend(voseo)

    vocabulary = {norm_token(w["word"]) for w in witness} | {
        t["tok"] for t in _ear_tokens(gemini)} | {t["tok"] for t in official_tokens}
    items.extend(_rule_question_marks(segments, profile))
    if profile is not None:
        items.extend(_rule_question_balance(segments, profile))
        items.extend(_rule_terminal_period(segments))
        if profile.get("parentheses"):
            items.extend(_rule_parentheses(segments))
        items.extend(_rule_missing_accents(segments, required=bool(profile.get("accents_required", True))))
    items.extend(_rule_title(segments, title))
    items.extend(_rule_accents(segments))
    items.extend(_rule_joined(segments, _bigrams(witness_text, gemini, official_clean), vocabulary))
    items.extend(_rule_orphans(segments))
    items.extend(_rule_phrase_structure(segments))
    if official_origin in {"operator", "sheet"}:
        from reference_lines import crossed_reference_boundaries

        items.extend({
            "kind": "reference_boundary", "line": line, "required": True,
            "title": "Corte de verso pendiente",
            "why": "Este cartel une palabras de dos versos consecutivos de la letra oficial. Escuchá el tramo y corregí el corte.",
            "sources": {"official"}, "fix": {"type": "inspect_structure"},
            "listen": True, "action": "Escuchar", "dismiss": "Está bien así",
        } for line in crossed_reference_boundaries(segments, official_text or ""))
    items.extend(_rule_memory(segments, memory_pairs or {}, witness))
    items.extend(_rule_chorus(segments, original_segments))
    # Sincronización: detrás de LYRIC_REVIEW_TIMING_MODE (observe por defecto).
    timing_mode = timing_review_mode()
    if timing_mode != "off":
        items.extend(_rule_voice_timing(segments, machine_evidence, timing_mode == "enforce"))
    if same_version and official_ops:
        items.extend(_rule_layout_official(segments, screen, official_tokens, official_ops))

    items = _finalize(segments, items)
    dismissed = dismissed_keys(segments)
    for item in items:
        item["dismissed"] = all(k in dismissed for k in item["keys"])
    pending = [i for i in items if not i["dismissed"]]
    return {
        "schema": SCHEMA,
        "mode": mode(),
        "items": pending[:MAX_ITEMS],
        "required_count": sum(1 for i in pending if i["required"]),
        "suggested_count": sum(1 for i in pending if not i["required"]),
        "profile": str(portal).lower() if profile is not None else None,
        "sources": {
            "witness": bool(witness), "gemini": bool(gemini),
            "official": bool(official_tokens), "memory": len(memory_pairs or {}),
            "similarity": similarity,
            **({"official_window": official_window} if official_window else {}),
        },
        "risk": _risk(witness, similarity, pending, len(segments)),
        "timing_trust": _song_timing_trust(segments, original_segments, machine_evidence, witness),
    }


def _song_timing_trust(segments: list[dict], original_segments: Any,
                       machine_evidence: Any, witness: list[dict]) -> dict | None:
    """Aviso de canción: el timing de la máquina no es confiable entero
    (``song_timing_trust``). Se mide sobre la versión 0 (la de la máquina) y
    las líneas sospechosas se ubican en la letra actual. Sólo ordena: nunca
    bloquea la aprobación."""
    import song_timing_trust as stt

    if stt.mode() == "off":
        return None
    original = [s for s in (original_segments or []) if isinstance(s, dict)] \
        if isinstance(original_segments, list) else []
    if not original:
        return None
    try:
        verdict = stt.assess(original, None, witness=witness,
                             control_text=gemini_text(machine_evidence))
    except Exception:  # pragma: no cover - un detector nunca tumba el editor
        return None
    lines: list[dict] = []
    seen: set[int] = set()
    for row in verdict.get("lines") or []:
        current = _map_to_current(segments, original[row["line"]])
        if current is None or current in seen:
            continue
        seen.add(current)
        seg = segments[current]
        lines.append({
            "line": current, "line_segment_id": _seg_id(segments, current),
            "start": round(_f(seg.get("start")), 2), "end": round(_f(seg.get("end")), 2),
            "reasons": list(row.get("reasons") or []),
        })
    return {
        "schema": verdict["schema"],
        "unreliable": bool(verdict.get("unreliable")),
        "score": verdict.get("score"),
        "reasons": list(verdict.get("reason_text") or []),
        "lines": lines,
    }


def _finalize(segments: list[dict], raw: list[dict]) -> list[dict]:
    """Deduplica (misma línea y mismo arreglo) y agrupa arreglos idénticos en
    distintas líneas en un solo punto con varias repeticiones."""
    # Lo mismo faltante detectado por el testigo con tiempo y por un oído sin
    # tiempo es UN punto: queda el del testigo, que sabe dónde va.
    timed = [(i["text"], i["evidence_time"]) for i in raw
             if i["kind"] == "missing" and "evidence_time" in i]
    kept = []
    for item in raw:
        if item["kind"] == "missing" and "evidence_time" not in item and "occurrences" not in item:
            text = _key_text(item["fix"].get("text"))
            start = _f(segments[item["line"]].get("start"))
            end = _f(segments[item["line"]].get("end"))
            if any(_key_text(t) == text and start - 4 <= at <= end + 4 for t, at in timed):
                continue
        kept.append(item)
    per_line: dict[tuple, dict] = {}
    for item in kept:
        if "occurrences" in item:
            occ = item["occurrences"][0]
            fix = occ["fix"]
            line = occ["line_index"]
            sig = (line, ("new_line", _key_text(item["text"]), occ["start"])
                   if fix["type"] == "new_line" else _fix_signature(fix))
        else:
            line = item["line"]
            fix = item["fix"]
            occ = _occurrence(segments, line, fix)
            if "preview_after" in item:
                occ["after"] = item.pop("preview_after")
            if "preview_before" in item:
                occ["before"] = item.pop("preview_before")
            sig = (line, _fix_signature(fix) if fix["type"] in {"replace", "insert"}
                   else (fix["type"], item["kind"], _item_key(item["kind"], fix,
                                                              segments[line].get("text", ""))))
        item = {**item, "_occ": occ, "_line_text": segments[line].get("text", "")
                if 0 <= line < len(segments) else ""}
        prev = per_line.get(sig)
        if prev is None:
            item["sources"] = set(item.get("sources") or ())
            per_line[sig] = item
        else:
            prev["sources"] |= set(item.get("sources") or ())
            if prev.get("listen") and not item.get("listen"):
                for field in ("listen", "title", "action", "dismiss", "alternatives"):
                    prev[field] = item.get(field)
            prev["style_rule"] = bool(prev.get("style_rule")) or bool(item.get("style_rule"))
            prev["required"] = prev["required"] or item["required"] or (
                prev["kind"] in {"missing", "heard_different"} and len(prev["sources"]) >= 2)
            if prev["kind"] in {"missing", "heard_different"} and prev["sources"]:
                prev["why"] = _why(prev["sources"])
    grouped: dict[tuple, dict] = {}
    for sig, item in per_line.items():
        occ = item["_occ"]
        fix = occ["fix"]
        if fix["type"] == "new_line":
            group_sig = ("new_line", sig[1:])
        elif item["kind"] in _GROUP_ACROSS_LINES:
            # Un solo punto con todas las líneas ("Quitar el punto final" en
            # 7 líneas); cada aparición lleva su propio texto esperado.
            group_sig = (item["kind"],)
        elif fix["type"] in {"replace", "insert"}:
            group_sig = (item["kind"], sig[1])
        elif fix["type"] == "inspect_structure":
            group_sig = (item["kind"], fix["type"], item.get("key") or sig[0])
        else:
            # Signos, uniones, cortes y timing: sólo se agrupan líneas con el
            # mismo texto (un coro), nunca líneas distintas.
            group_sig = (item["kind"], fix["type"], _key_text(item["_line_text"]),
                         fix.get("mode"), fix.get("direction"))
        key = item.get("key") or _item_key(item["kind"], fix, item["_line_text"])
        g = grouped.get(group_sig)
        if g is None:
            grouped[group_sig] = {
                "kind": item["kind"], "group": KIND_GROUP.get(item["kind"], "text"),
                "required": bool(item["required"]),
                "title": item["title"], "why": item.get("why", ""),
                "sources": sorted(item["sources"]), "action": item.get("action", "Corregir"),
                "dismiss": item.get("dismiss", "Está bien así"),
                "keys": [key], "occurrences": [occ],
                "alternatives": item.get("alternatives") or [],
                "listen": bool(item.get("listen")),
                "style_rule": bool(item.get("style_rule")),
            }
        else:
            g["occurrences"].append(occ)
            g["keys"].append(key)
            g["required"] = g["required"] or bool(item["required"])
            g["style_rule"] = g["style_rule"] or bool(item.get("style_rule"))
            g["sources"] = sorted(set(g["sources"]) | item["sources"])
            g["listen"] = g["listen"] and bool(item.get("listen"))
    out = []
    for g in grouped.values():
        g["occurrences"].sort(key=lambda o: o["start"])
        g["keys"] = sorted(set(g["keys"]))
        g["start"] = g["occurrences"][0]["start"]
        g["end"] = g["occurrences"][0]["end"]
        g["id"] = hashlib.sha1("|".join(g["keys"]).encode("utf-8")).hexdigest()[:12]
        out.append(g)
    # Primero lo obligatorio con más fuentes (más seguro), después por tiempo.
    out.sort(key=lambda g: (not g["required"], -len(g["sources"]), g["start"]))
    return out


def _human_edited_lines(segments: list[dict], original_segments: Any) -> dict[int, set[str]]:
    """Por línea, las palabras que NO vienen de la transcripción original:
    las escribió una persona."""
    orig = [t["tok"] for t in _screen_tokens([s for s in (original_segments or []) if isinstance(s, dict)])]
    screen = _screen_tokens(segments)
    if not orig or len(orig) > MAX_REVIEW_TOKENS:
        return {}
    edited: dict[int, set[str]] = defaultdict(set)
    for tag, i1, i2, _j1, _j2 in aligned_opcodes([s["tok"] for s in screen], orig):
        if tag in {"replace", "delete"}:
            for s in screen[i1:i2]:
                edited[s["line"]].add(s["tok"])
    # Una corrección de varias palabras se compara por su texto completo.
    out: dict[int, set[str]] = {}
    for line, toks in edited.items():
        line_toks = [s["tok"] for s in screen if s["line"] == line]
        spans = {" ".join(line_toks[a:b]) for a in range(len(line_toks))
                 for b in range(a + 1, min(len(line_toks), a + 8) + 1)
                 if any(t in toks for t in line_toks[a:b])}
        out[line] = spans
    return out


def _risk(witness, similarity, items, n_lines) -> dict:
    reasons = []
    if witness and similarity.get("witness", 1.0) < 0.35:
        reasons.append("El testigo automático no pudo transcribir bien esta canción")
    suggested = sum(1 for i in items if not i["required"] and i["kind"] in {"heard_different", "missing"})
    if n_lines and suggested >= max(10, n_lines // 3):
        reasons.append("Los oídos automáticos no coinciden en muchas líneas")
    if similarity.get("gemini", 1) and similarity.get("gemini", 1) < 0.6:
        reasons.append("La transcripción de control no se parece a la letra")
    return {"level": "high" if reasons else "normal", "reasons": reasons}


def gemini_text(machine_evidence: Any) -> str:
    """Transcripción de Gemini sobre el audio completo SIN letra de
    referencia: la única versión de Gemini que es un oído independiente."""
    if not isinstance(machine_evidence, dict):
        return ""
    for hyp in machine_evidence.get("hypotheses_by_family") or []:
        if not isinstance(hyp, dict):
            continue
        if not str(hyp.get("family") or "").startswith("google/gemini"):
            continue
        if hyp.get("kind") != "text" or hyp.get("transformation") != "gemini_reference_hypothesis_raw":
            continue
        for ev in hyp.get("events") or []:
            if isinstance(ev, dict) and ev.get("text"):
                return str(ev["text"])
    return ""


def required_for_scope(review: dict, scope: str) -> list[dict]:
    """Filtro legado de prioridad por alcance; no concede poder de bloqueo.
    La política activa se determina en ``mode()`` y es orientativa.
    """
    if scope == "none":
        return []
    items = [i for i in review.get("items") or [] if i.get("required")]
    if scope == "missing_only":
        items = [i for i in items if i.get("kind") == "missing" or i.get("style_rule")]
    return items


class LyricReviewPending(Exception):
    """La letra no puede aprobarse con puntos obligatorios sin decidir."""

    def __init__(self, review: dict, pending: list[dict] | None = None):
        super().__init__("lyric_review_pending")
        self.review = review
        self.pending = pending if pending is not None else [
            i for i in review.get("items", []) if i.get("required")]


def conflict_detail(exc: LyricReviewPending) -> dict:
    n = len(exc.pending)
    return {
        "code": "lyric_review_pending",
        "message": (
            f"Quedan {n} {'punto' if n == 1 else 'puntos'} de la revisión rápida por decidir. "
            "Abrí el editor, aplicá cada arreglo o marcá que está bien así, y volvé a aprobar."
        ),
        "lyric_review": exc.review,
    }
