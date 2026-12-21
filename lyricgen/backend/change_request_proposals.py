"""Revision-bound proposals built from label delivery change requests."""

from __future__ import annotations

from copy import deepcopy
import difflib
import hashlib
import json
import re
import unicodedata
from typing import Any, Iterable

from change_request_parser import parse_change_request
from editor import normalize_segments, segments_content_hash
from transcription_quality import segments_hash


SCHEMA_VERSION = "change-request-proposal-v3"
MANUAL_KINDS = {
    "manual_review", "timing_review", "structure_review",
    "background_review", "audio_review",
}


def proposal_content_hash(payload: dict) -> str:
    """Bind the exact preview, independently of lifecycle/audit mutations."""
    value = {key: payload.get(key) for key in (
        "schema_version", "parser_version", "request_sha256", "base_revision",
        "segments_content_hash", "audio_revision", "audio_sha256",
    )}
    value["operations"] = [
        {key: item for key, item in row.items() if key != "status"}
        for row in (payload.get("operations") or [])
    ]
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _identity(value: str) -> str:
    return unicodedata.normalize("NFC", str(value or "")).strip()


def _lexical_character(value: str) -> bool:
    return bool(value) and (value.isalnum() or value == "_"
                            or unicodedata.category(value).startswith("M"))


def request_hash(comment: str) -> str:
    return hashlib.sha256((comment or "").strip().encode("utf-8")).hexdigest()


def _operation_id(*parts: Any) -> str:
    raw = "|".join(str(part) for part in parts)
    return "cr-op-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _segment_midpoint(row: dict) -> float:
    return (float(row.get("start") or 0) + float(row.get("end") or 0)) / 2


def _at_time(segments: list[dict], value: float) -> tuple[int, dict] | None:
    containing = [
        (index, row) for index, row in enumerate(segments)
        if float(row.get("start") or 0) - 0.20 <= value
        <= float(row.get("end") or 0) + 0.20
    ]
    if containing:
        return containing[0] if len(containing) == 1 else None
    if not segments:
        return None
    nearby = [(index, row) for index, row in enumerate(segments)
              if abs(_segment_midpoint(row) - value) <= 2.5]
    return nearby[0] if len(nearby) == 1 else None


_ELLIPSIS = re.compile(r"^(?:\.{2,}|…)\s*|\s*(?:\.{2,}|…)$")


def _fold_word(word: str) -> str:
    folded = unicodedata.normalize("NFKD", word.lower())
    return "".join(ch for ch in folded if ch.isalnum() and not unicodedata.combining(ch))


def _replace_quoted_fragment(current: str, requested: str) -> str:
    """Aplica la cita del cliente sólo sobre el tramo que cita.

    UMG escribe "0:44 Tu garantía de reloco se fundió" o
    "...HACE UN AÑO ATRÁS...": citan el pedazo que corrigen, no la línea
    entera. Reemplazar la línea completa borraba lo que quedaba fuera de la
    cita ("dormite ya", el "Que" inicial; pedidos 112/113 del 29-09-2026).

    Es un fragmento sólo si es claramente más corto que la línea (o trae
    "…") y coincide con ella en la primera y la última palabra. Si no, es la
    línea completa que pide el cliente, incluso para BORRAR palabras
    ("Hace un año atrás te fuiste" sin el "Que").
    """
    literal = requested
    has_ellipsis = bool(_ELLIPSIS.search(requested))
    requested = _ELLIPSIS.sub("", _ELLIPSIS.sub("", requested)).strip()
    cur_words, req_words = current.split(), requested.split()
    if not cur_words or not req_words:
        return literal
    if not has_ellipsis and len(req_words) > 0.8 * len(cur_words):
        return literal
    if len(req_words) >= len(cur_words):
        return literal
    target = "".join(_fold_word(w) for w in req_words)
    best = None
    for size in range(max(1, len(req_words) - 1), min(len(cur_words), len(req_words) + 2) + 1):
        for start in range(0, len(cur_words) - size + 1):
            window = cur_words[start:start + size]
            if not has_ellipsis and (
                _fold_word(window[0]) != _fold_word(req_words[0])
                or _fold_word(window[-1]) != _fold_word(req_words[-1])
            ):
                continue
            joined = "".join(_fold_word(w) for w in window)
            ratio = difflib.SequenceMatcher(a=joined, b=target, autojunk=False).ratio()
            if best is None or ratio > best[0]:
                best = (ratio, start, size)
    if best is None or best[0] < 0.6 or best[2] == len(cur_words):
        return literal
    _, start, size = best
    def surface(word: str) -> str:
        return re.sub(r"[^\w']", "", unicodedata.normalize("NFC", word).lower())
    if [surface(w) for w in cur_words[start:start + size]] == [surface(w) for w in req_words]:
        # La cita ya está tal cual en la línea: lo único que puede estar
        # pidiendo es sacar el resto ("Yo te quiero mucho" sin el otro "mucho").
        return literal
    replacement = requested
    letters = [c for c in requested if c.isalpha()]
    if letters and all(c.isupper() for c in letters) and not current.isupper():
        replacement = requested.lower()
        if start == 0 and cur_words[0][:1].isupper():
            replacement = replacement[:1].upper() + replacement[1:]
    if start == 0 and cur_words[0].lstrip("¿¡\"'(«")[:1].isupper() and replacement[:1].islower():
        replacement = replacement[:1].upper() + replacement[1:]
    first, last = cur_words[start], cur_words[start + size - 1]
    leading = re.match(r"^[¿¡\"'(«]+", first)
    if leading and not re.match(r"^[¿¡\"'(«]", replacement):
        replacement = leading.group(0) + replacement
    trailing = re.search(r"[,;:.!?»\")]+$", last)
    if trailing and not re.search(r"[,;:.!?»\")]$", replacement):
        replacement += trailing.group(0)
    return " ".join(cur_words[:start] + [replacement] + cur_words[start + size:])


def _replace_text(current: str, expected: str | None, requested: str) -> str | None:
    current = str(current or "")
    requested = str(requested or "").strip()
    if not requested:
        return None
    if not expected:
        return _replace_quoted_fragment(current, requested)
    expected = str(expected).strip()
    if _identity(current) == _identity(expected):
        return requested
    # Substring replacement is allowed only when the exact client-supplied
    # text exists. Accent-folded fuzzy containment is review-only because it
    # cannot identify safe character offsets without guessing.
    # Exact literal offsets and lexical boundaries; accent/case folding is only
    # useful to suggest manual candidates, never to authorize a mutation.
    pattern = (r"(?<!\w)" if expected[:1].isalnum() else "") + re.escape(expected)
    pattern += r"(?!\w)" if expected[-1:].isalnum() else ""
    matches = list(re.finditer(pattern, current))
    # Python's \w excludes combining marks; a regex boundary alone would allow
    # si -> no inside decomposed sí and leave the accent attached to new text.
    matches = [match for match in matches
               if not (_lexical_character(expected[:1]) and match.start() > 0
                       and _lexical_character(current[match.start() - 1]))
               and not (_lexical_character(expected[-1:]) and match.end() < len(current)
                        and _lexical_character(current[match.end()]))
               and not (match.start() > 0 and current[match.start() - 1] in "\u200c\u200d")
               and not (match.end() < len(current) and (
                   unicodedata.category(current[match.end()]).startswith("M")
                   or unicodedata.category(current[match.end()]) == "Cf"
                   or "\U0001f3fb" <= current[match.end()] <= "\U0001f3ff"
                   or "\U0001f1e6" <= current[match.end()] <= "\U0001f1ff"))]
    if len(matches) != 1:
        return None
    match = matches[0]
    return current[:match.start()] + requested + current[match.end():]


def _text_targets(
    segments: list[dict], instruction: dict,
) -> list[tuple[int, dict, str]]:
    requested = str(instruction.get("requested_text") or "").strip()
    expected = instruction.get("current_text")
    timecode = instruction.get("timecode_seconds")
    scope = instruction.get("scope")

    primary: tuple[int, dict] | None = None
    if timecode is not None:
        primary = _at_time(segments, float(timecode))
    elif expected:
        exact = [
            (index, row) for index, row in enumerate(segments)
            if _identity(row.get("text")) == _identity(expected)
        ]
        if len(exact) == 1:
            primary = exact[0]
        elif scope == "all_matching" and exact:
            primary = exact[0]
    if primary is None:
        return []

    candidates = [primary]
    if scope == "all_matching":
        needle = _identity(expected or primary[1].get("text") or "")
        candidates = [
            (index, row) for index, row in enumerate(segments)
            if _identity(row.get("text")) == needle
        ]
    targets: list[tuple[int, dict, str]] = []
    for index, row in candidates:
        proposed = _replace_text(str(row.get("text") or ""), expected, requested)
        if proposed is not None and proposed != str(row.get("text") or ""):
            targets.append((index, row, proposed))
    return targets


def _text_operation(
    *, instruction: dict, index: int, current: dict, proposed_text: str,
) -> dict:
    proposed = {**deepcopy(current), "text": proposed_text}
    for key in ("words", "word_timestamps", "tokens"):
        proposed.pop(key, None)
    if (
        any(key in current for key in ("words", "word_timestamps", "tokens"))
        or current.get("words_stale")
        or current.get("alignment_stale")
    ):
        proposed["alignment_stale"] = True
    current_rows = [deepcopy(current)]
    proposed_rows = [proposed]
    group_key = instruction.get("id")
    return {
        "id": _operation_id(
            instruction.get("id"), index, current.get("start"),
            current.get("end"), current.get("text"), proposed_text,
        ),
        "group_key": group_key,
        "kind": "replace_text",
        "status": "pending",
        "applicable": True,
        # A client supplied both sides of the correction. _text_targets only
        # returns an exact source-text match (or explicit repeat scope), so the
        # operation is safe to auto-apply unless later conflict/lock checks
        # abstain. New text attached only to a timestamp remains review-only.
        "automatic_apply_allowed": bool(instruction.get("current_text")) and not bool(
            current.get("locked") or current.get("operator_locked")
        ),
        "confidence": instruction.get("confidence") or "medium",
        "scope": instruction.get("scope") or "single",
        "source_excerpt": instruction.get("source_excerpt"),
        "source_start": instruction.get("source_start"),
        "source_end": instruction.get("source_end"),
        "timecode_seconds": instruction.get("timecode_seconds"),
        "start": float(current.get("start") or 0),
        "end": float(current.get("end") or 0),
        "current_segments": current_rows,
        "proposed_segments": proposed_rows,
        "current_segments_hash": segments_content_hash(current_rows),
        "proposed_segments_hash": segments_content_hash(proposed_rows),
        "warnings": ["locked_segment_requires_confirmation"]
        if current.get("locked") or current.get("operator_locked") else [],
        "word_alignment_invalidated": any(key in current for key in ("words", "word_timestamps", "tokens")),
    }


def _merge_phrase_target(
    segments: list[dict], instruction: dict,
) -> tuple[int, list[dict]] | None:
    """Find an exact contiguous fragment sequence around the client timestamp."""
    requested = _identity(instruction.get("requested_text"))
    timecode = instruction.get("timecode_seconds")
    if not requested or timecode is None:
        return None
    primary = _at_time(segments, float(timecode))
    if primary is None:
        return None
    primary_index = primary[0]
    candidates: list[tuple[int, list[dict]]] = []
    for size in range(2, min(6, len(segments)) + 1):
        first = max(0, primary_index - size + 1)
        last = min(primary_index, len(segments) - size)
        for start in range(first, last + 1):
            window = segments[start:start + size]
            if any(float(b["start"]) - float(a["end"]) > 0.75
                   or float(b["start"]) < float(a["end"])
                   for a, b in zip(window, window[1:])):
                continue
            joined = _identity(" ".join(str(row.get("text") or "") for row in window))
            if joined == requested:
                candidates.append((start, window))
    if not candidates:
        return None
    # Prefer the least invasive exact window, then the one whose midpoint is
    # closest to the timestamp supplied by UMG.
    return candidates[0] if len(candidates) == 1 else None


def _merge_phrase_operation(
    *, instruction: dict, index: int, current_rows: list[dict],
) -> dict:
    requested = str(instruction.get("requested_text") or "").strip()
    current = [deepcopy(row) for row in current_rows]
    proposed = deepcopy(current[0])
    proposed.update({
        "start": float(current[0].get("start") or 0),
        "end": float(current[-1].get("end") or 0),
        "text": requested,
    })
    # Word-level metadata belongs to the old fragments and must be recomputed
    # later; retaining it would make the merged line internally inconsistent.
    for key in ("words", "word_timestamps", "tokens"):
        proposed.pop(key, None)
    proposed_rows = [proposed]
    return {
        "id": _operation_id(
            instruction.get("id"), index,
            *(row.get("_id") or row.get("id") or row.get("start") for row in current),
            requested,
        ),
        "group_key": instruction.get("id"),
        "kind": "merge_phrase",
        "status": "pending",
        "applicable": True,
        "automatic_apply_allowed": False,
        "confidence": instruction.get("confidence") or "high",
        "scope": "single",
        "source_excerpt": instruction.get("source_excerpt"),
        "source_start": instruction.get("source_start"),
        "source_end": instruction.get("source_end"),
        "timecode_seconds": instruction.get("timecode_seconds"),
        "start": proposed["start"],
        "end": proposed["end"],
        "current_segments": current,
        "proposed_segments": proposed_rows,
        "current_segments_hash": segments_content_hash(current),
        "proposed_segments_hash": segments_content_hash(proposed_rows),
        "warnings": ["structural_merge_requires_confirmation"],
    }


def _period_operations(segments: list[dict], instruction: dict) -> list[dict]:
    rows: list[dict] = []
    targets = list(enumerate(segments))
    if instruction.get("scope") != "all_matching":
        at = instruction.get("timecode_seconds")
        target = _at_time(segments, float(at)) if at is not None else None
        targets = [target] if target else []
    for index, current in targets:
        text = str(current.get("text") or "")
        if not re.search(r"\.(?:[\"'”’)]*)\s*$", text):
            continue
        proposed_text = re.sub(r"\.(?=[\"'”’)]*\s*$)", "", text)
        operation = _text_operation(
            instruction=instruction, index=index, current=current,
            proposed_text=proposed_text,
        )
        operation.update({
            "kind": "remove_terminal_period",
            "automatic_apply_allowed": not bool(
                current.get("locked") is True
                or current.get("operator_locked") is True
            ),
        })
        if not operation["automatic_apply_allowed"]:
            operation["warnings"] = ["locked_segment_requires_confirmation"]
        rows.append(operation)
    return rows


def _manual_operation(instruction: dict) -> dict:
    return {
        "id": _operation_id(
            instruction.get("id"), instruction.get("kind"),
            instruction.get("source_excerpt"),
        ),
        "group_key": instruction.get("id"),
        "kind": instruction.get("kind") or "manual_review",
        "status": "pending",
        "applicable": False,
        "automatic_apply_allowed": False,
        "confidence": instruction.get("confidence") or "low",
        "scope": instruction.get("scope") or "single",
        "source_excerpt": instruction.get("source_excerpt"),
        "source_start": instruction.get("source_start"),
        "source_end": instruction.get("source_end"),
        "timecode_seconds": instruction.get("timecode_seconds"),
        "reason": instruction.get("reason") or "manual_review_required",
        "current_segments": [],
        "proposed_segments": [],
        "warnings": [instruction.get("reason") or "manual_review_required"],
    }


def _canonical_request_met(metadata, field, requested) -> bool:
    """"Corregir artista: LOS ENANITOS VERDES" ya está cumplido si el video
    dice "Los Enanitos Verdes": el catálogo de UMG fija la escritura y el
    render vuelve a ella; proponer el cambio otra vez no lo acerca."""
    if not requested or field not in {"artist", "song_title"}:
        return False
    try:
        from umg_metadata import normalize
    except ImportError:  # pragma: no cover
        return False
    if field == "artist":
        expected = normalize(requested, metadata.get("song_title") or "").artist
    else:
        expected = normalize(metadata.get("artist") or "", requested).title
    return bool(expected) and metadata.get(field) == expected != requested


def _explicit_timing_operation(segments, instruction, metadata, duration):
    op = _manual_operation(instruction)
    kind = instruction.get("kind")
    before, after = [], []
    if kind == "set_metadata":
        field = instruction.get("field")
        op.update(field=field, current_value=metadata.get(field),
                  proposed_value=instruction.get("requested_text"))
        if field not in {"artist", "song_title"} or not instruction.get("requested_text"):
            op["reason"] = "unsupported_metadata_field"
            return op
        if metadata.get(field) == instruction.get("requested_text") or _canonical_request_met(
                metadata, field, instruction.get("requested_text")):
            op.update(status="already_satisfied", reason="already_satisfied", warnings=[])
            return op
    elif kind == "delete_from":
        at = instruction.get("timecode_seconds")
        if at is None or any(r["start"] < at < r["end"] for r in segments):
            op["reason"] = "deletion_crosses_segment_or_time_missing"
            return op
        before = [r for r in segments if r["start"] >= at]
        if not before:
            op.update(status="already_satisfied", reason="already_satisfied", warnings=[])
            return op
        if len(before) == len(segments):
            op["reason"] = "whole_document_deletion_requires_review"
            return op
    else:
        at = instruction.get("requested_start")
        text = instruction.get("requested_text")
        if at is None or not text:
            op["reason"] = "explicit_phrase_and_start_required"
            return op
        matches = [r for r in segments if _identity(r.get("text")) == _identity(text)]
        if len(matches) != 1:
            op["reason"] = "phrase_target_ambiguous_or_missing"
            return op
        row = matches[0]
        end = instruction.get("requested_end") if kind == "set_interval" else row["end"]
        if end is None or end <= at or duration is None or end > duration:
            op["reason"] = "invalid_interval_or_unknown_duration"
            return op
        if any(r is not row and r["start"] < end and r["end"] > at for r in segments):
            op["reason"] = "interval_overlaps_neighbor"
            return op
        if row["start"] == at and row["end"] == end:
            op.update(status="already_satisfied", reason="already_satisfied", warnings=[])
            return op
        before = [row]
        after = [{**deepcopy(row), "start": at, "end": end, "alignment_stale": True}]
        for key in ("words", "word_timestamps", "tokens"):
            after[0].pop(key, None)
    op.update(current_segments=deepcopy(before), proposed_segments=after,
              current_segments_hash=segments_content_hash(before),
              proposed_segments_hash=segments_content_hash(after), applicable=True,
              automatic_apply_allowed=True, reason="explicit_client_instruction",
              warnings=list(instruction.get("warnings") or []))
    if any(row.get("locked") is True or row.get("operator_locked") is True for row in before):
        op.update(automatic_apply_allowed=False, reason="locked_segment_requires_confirmation")
        op["warnings"].append("locked_segment_requires_confirmation")
    if before: op.update(start=before[0]["start"], end=before[-1]["end"])
    return op


def _background_prompt_operation(
    instruction: dict, *, comment: str, background_context: dict | None,
) -> dict:
    """Build an editable visual brief without spending a model call.

    The existing prompt/concept is useful context, but the client's request is
    repeated verbatim as an explicit requirement so exclusions such as "sin
    armas" cannot get lost in a generic creative rewrite.  The operator still
    reviews and can edit this prompt before starting the paid regeneration.
    """
    context = dict(background_context or {})
    current_prompt = str(context.get("background_hint") or "").strip()
    concept = str(context.get("concept") or "").strip()
    artist = str(context.get("artist") or "").strip()
    song_title = str(context.get("song_title") or "").strip()
    genre = str(context.get("genre") or "").strip()
    client_request = str(instruction.get("source_excerpt") or "").strip()

    parts: list[str] = []
    if current_prompt:
        parts.append(
            "Crear una composición diferente. Usar sólo como referencia de "
            f"tono y estilo, no de objetos: {current_prompt}."
        )
    elif concept:
        parts.append(f"Conservar la dirección visual general: {concept}.")
    elif artist or song_title or genre:
        identity = " — ".join(value for value in (artist, song_title) if value)
        if genre:
            identity = f"{identity} ({genre})" if identity else genre
        parts.append(f"Crear una nueva composición visual para {identity}.")
    else:
        parts.append("Crear una composición visual completamente nueva para el lyric video.")
    mandatory = (
        f"Requisito obligatorio del cliente: {client_request}. "
        "No incluir texto, subtítulos, logos ni marcas de agua en el fondo. "
        "Cumplir literalmente todas las exclusiones indicadas por el cliente."
    )
    constraints_fit = len(mandatory) <= 4000
    optional = " ".join(parts)
    suggested_prompt = mandatory + (" " + optional[:max(0, 3999 - len(mandatory))] if constraints_fit and optional else "")
    scene_plan = context.get("scene_plan")
    multi_scene = bool(
        isinstance(scene_plan, dict) and scene_plan.get("scenes")
    )
    mode = str(context.get("background_mode") or "").strip()
    if mode not in {"veo", "imagen"}:
        mode = "veo"
    warnings = ["human_video_review_required_before_publish"]
    if not constraints_fit:
        warnings.append("background_constraints_exceed_prompt_limit")
    if multi_scene:
        warnings.append("multi_scene_background_requires_scene_editor")
    return {
        "id": _operation_id(
            instruction.get("id"), "background_regeneration", client_request,
            current_prompt, concept,
        ),
        "group_key": instruction.get("id"),
        "kind": "background_review",
        "status": "pending",
        "applicable": False,
        "visual_action": "regenerate_background",
        "regeneration_supported": not multi_scene and constraints_fit,
        "automatic_apply_allowed": False,
        "confidence": instruction.get("confidence") or "medium",
        "scope": "single",
        "source_excerpt": instruction.get("source_excerpt"),
        "source_start": instruction.get("source_start"),
        "source_end": instruction.get("source_end"),
        "reason": "background_prompt_requires_operator_confirmation",
        "current_prompt": current_prompt,
        "suggested_prompt": suggested_prompt,
        "background_mode": mode,
        "force_content_validation": True,
        "current_segments": [],
        "proposed_segments": [],
        "warnings": warnings,
    }


def _spans_overlap(item: dict, spans: list[tuple[int, int]]) -> bool:
    start, end = item.get("source_start"), item.get("source_end")
    if start is None or end is None:
        return False
    return any(a < end and start < b for a, b in spans)


def _merge_interpretation(
    operations: list[dict], unresolved: list[dict], interpretation: dict,
) -> tuple[list[dict], list[dict]]:
    """Suma los cambios que interpretó el modelo (change_request_interpreter)
    a los del parser estricto: lo determinístico gana sobre la misma línea y
    un pendiente manual desaparece sólo si su texto quedó cubierto."""
    claimed = {segments_content_hash([row]) for op in operations for row in op.get("current_segments") or []}
    added = []
    for op in interpretation.get("operations") or []:
        rows = op.get("current_segments") or []
        if not rows or any(segments_content_hash([row]) in claimed for row in rows):
            continue
        claimed.update(segments_content_hash([row]) for row in rows)
        added.append(op)
    spans = [(op["source_start"], op["source_end"]) for op in added
             if op.get("source_start") is not None and op.get("source_end") is not None]
    remaining = [item for item in unresolved if not _spans_overlap(item, spans)]
    covered_manual = [(item.get("source_start"), item.get("source_end")) for item in remaining]
    for item in interpretation.get("manual") or []:
        if item.get("reason") == "visual":
            continue  # el fondo lo resuelve su propio flujo
        if item.get("source_start") is not None and any(
                a is not None and a == item["source_start"] for a, _ in covered_manual):
            continue
        remaining.append({
            "id": _operation_id("interp-manual", item.get("quote"), item.get("reason")),
            "kind": "manual_review", "origin": "interpreter", "status": "pending",
            "applicable": False, "automatic_apply_allowed": False,
            "reason": f"interpreter_{item.get('reason') or 'unclear'}",
            "why": item.get("why", ""), "source_excerpt": item.get("quote", ""),
            "source_start": item.get("source_start"), "source_end": item.get("source_end"),
            "timecode_seconds": None, "confidence": "low", "scope": "single",
            "current_segments": [], "proposed_segments": [], "warnings": [],
        })
    return [*operations, *added], remaining


def _repetition_operations(current: list[dict], operations: list[dict]) -> list[dict]:
    """El mismo cambio en las otras apariciones de la MISMA línea original.

    UMG cita un estribillo una vez y espera que se corrija en todas sus
    repeticiones ("Se repite mucho la misma corrección en la letra"); en el
    banco sep-nov 2026, 189 puntos pedían la misma corrección en otra
    repetición de la misma línea. Hasta acá el pedido sólo tocaba la línea
    del tiempo citado salvo que el cliente escribiera "todas las apariciones".

    Cada repetición es una operación aparte (el operador puede destildarla),
    marcada ``repetition_of`` y nunca automática: el cliente no la nombró.
    Sólo líneas con el texto idéntico al original (NFC, sin espacios de
    borde); una variante con otra puntuación no se toca sola.
    """
    claimed = {segments_content_hash([row]) for op in operations for row in op.get("current_segments") or []}
    added: list[dict] = []
    for operation in list(operations):
        if (operation.get("kind") not in {"replace_text", "remove_terminal_period"}
                or operation.get("scope") == "all_matching" or operation.get("repetition_of")):
            continue
        before = operation.get("current_segments") or []
        after = operation.get("proposed_segments") or []
        if len(before) != 1 or len(after) != 1:
            continue
        original = _identity(before[0].get("text"))
        proposed_text = str(after[0].get("text") or "")
        if len(original.split()) < 2 or _identity(proposed_text) == original:
            continue
        for index, row in enumerate(current):
            row_hash = segments_content_hash([row])
            if row_hash in claimed or _identity(row.get("text")) != original:
                continue
            sibling = _text_operation(
                instruction={"id": f"{operation.get('group_key')}:repetition",
                             "confidence": operation.get("confidence"), "scope": "repetition",
                             "source_excerpt": operation.get("source_excerpt"),
                             "source_start": operation.get("source_start"),
                             "source_end": operation.get("source_end")},
                index=index, current=row, proposed_text=proposed_text,
            )
            sibling.update(
                kind=operation["kind"], group_key=operation.get("group_key"),
                repetition_of=operation["id"], repetition_of_start=float(before[0].get("start") or 0),
                automatic_apply_allowed=False, timecode_seconds=None,
                warnings=[*sibling.get("warnings", []), "repetition_of_requested_line"],
                **({"origin": operation["origin"], "why": operation.get("why", "")} if operation.get("origin") else {}),
            )
            claimed.add(row_hash)
            added.append(sibling)
    return added


def build_proposal(
    *, comment: str, segments: Iterable[dict], base_revision: int,
    audio_revision: int = 0, audio_sha256: str = "",
    background_context: dict | None = None,
    interpretation: dict | None = None,
    metadata: dict | None = None, duration_seconds: float | None = None,
) -> dict:
    current = normalize_segments([dict(row) for row in segments])
    parsed = parse_change_request(comment)
    operations: list[dict] = []
    unresolved: list[dict] = []
    visual_operations: list[dict] = []
    satisfied: list[dict] = []
    structural_targets: set[str] = set()
    visual_instructions = [row for row in parsed["instructions"] if row.get("kind") == "background_review"]
    visual_constraints = [row for row in parsed["instructions"] if row.get("reason") == "unresolved_visual_constraint"]
    for instruction in parsed["instructions"]:
        kind = instruction.get("kind")
        if kind in {"set_interval", "set_start", "delete_from", "set_metadata"}:
            resolved_metadata = metadata or {
                key: (background_context or {}).get(key)
                for key in ("artist", "song_title")
            }
            operation = _explicit_timing_operation(current, instruction, resolved_metadata, duration_seconds)
            if operation.get("applicable"):
                operations.append(operation)
            elif operation.get("status") == "already_satisfied":
                satisfied.append(operation)
            else:
                unresolved.append(operation)
        elif kind == "replace_text":
            targets = _text_targets(current, instruction)
            if targets:
                operations.extend(
                    _text_operation(
                        instruction=instruction, index=index, current=row,
                        proposed_text=proposed,
                    )
                    for index, row, proposed in targets
                )
            else:
                at = instruction.get("timecode_seconds")
                target = _at_time(current, float(at)) if at is not None else None
                if target and _identity(target[1].get("text")) == _identity(instruction.get("requested_text")):
                    satisfied.append({**_manual_operation(instruction), "status": "already_satisfied",
                                      "reason": "already_satisfied", "warnings": [],
                                      "verified_segments": [deepcopy(target[1])]})
                    continue
                unresolved.append({
                    **_manual_operation(instruction),
                    "reason": "lyric_target_not_found",
                    "warnings": ["lyric_target_not_found"],
                })
        elif kind == "merge_phrase":
            target = _merge_phrase_target(current, instruction)
            if target is not None:
                index, rows = target
                target_hash = segments_content_hash(rows)
                if target_hash not in structural_targets:
                    operations.append(_merge_phrase_operation(
                        instruction=instruction, index=index, current_rows=rows,
                    ))
                    structural_targets.add(target_hash)
                else:
                    existing = next(item for item in operations if item.get("kind") == "merge_phrase"
                                    and item.get("current_segments_hash") == target_hash)
                    existing.setdefault("additional_source_spans", []).append({
                        "start": instruction.get("source_start"), "end": instruction.get("source_end"),
                        "excerpt": instruction.get("source_excerpt"), "instruction_id": instruction.get("id"),
                    })
            else:
                unresolved.append({
                    **_manual_operation(instruction),
                    "reason": "complete_phrase_fragments_not_found",
                    "warnings": ["complete_phrase_fragments_not_found"],
                })
        elif kind == "remove_terminal_period":
            matches = _period_operations(current, instruction)
            if matches:
                operations.extend(matches)
            else:
                unresolved.append({
                    **_manual_operation(instruction),
                    "reason": "no_terminal_period_found",
                    "warnings": ["no_terminal_period_found"],
                })
        elif kind == "background_review":
            if not visual_operations:
                visual_sources = sorted([*visual_instructions, *visual_constraints], key=lambda row: row["source_start"])
                combined = {**instruction, "source_excerpt": "\n".join(row["source_excerpt"] for row in visual_sources)}
                visual = _background_prompt_operation(combined, comment=comment, background_context=background_context)
                visual["source_spans"] = [{"start": row["source_start"], "end": row["source_end"]} for row in visual_sources]
                if visual_constraints:
                    visual["regeneration_supported"] = False
                    visual["warnings"].append("unresolved_visual_constraint")
                visual_operations.append(visual)
        elif kind == "layout_context":
            if not any(row.get("kind") == "merge_phrase" for row in parsed["instructions"]):
                unresolved.append(_manual_operation({**instruction, "kind": "structure_review"}))
        else:
            unresolved.append(_manual_operation(instruction))

    if interpretation:
        operations, unresolved = _merge_interpretation(operations, unresolved, interpretation)
    operations = [*operations, *_repetition_operations(current, operations)]

    # Detect competing claims before presenting a jointly applicable selection.
    claims: dict[str, list[dict]] = {}
    for operation in operations:
        if operation.get("kind") == "set_metadata":
            claims.setdefault("metadata:" + str(operation.get("field")), []).append(operation)
        for row in operation["current_segments"]:
            claims.setdefault(segments_content_hash([row]), []).append(operation)
    conflicts = {item["id"] for values in claims.values() if len(values) > 1 for item in values}
    candidates = [item for item in operations if item.get("kind") in {"set_interval", "set_start"}]
    for index, left in enumerate(candidates):
        for right in candidates[index + 1:]:
            if any(a["start"] < b["end"] and a["end"] > b["start"]
                   for a in left.get("proposed_segments", [])
                   for b in right.get("proposed_segments", [])):
                conflicts.update((left["id"], right["id"]))
    unresolved.extend({**item, "status": "conflict", "applicable": False, "automatic_apply_allowed": False,
                       "reason": "conflicting_operations", "warnings": ["conflicting_operations"]}
                      for item in operations if item["id"] in conflicts)
    operations = [item for item in operations if item["id"] not in conflicts]
    layout_sources = [{"start": row["source_start"], "end": row["source_end"],
                       "excerpt": row["source_excerpt"]}
                      for row in parsed["instructions"] if row["kind"] == "layout_context"]
    if layout_sources:
        for item in [*operations, *unresolved]:
            if item.get("kind") == "merge_phrase":
                item["layout_source_spans"] = layout_sources
    # Unknown prose may contain another visual constraint without our vocabulary.
    # Never generate from an incomplete request; operator first disambiguates it.
    if any(item.get("kind") == "manual_review" for item in unresolved):
        for item in visual_operations:
            item["regeneration_supported"] = False
            if "unresolved_request_requires_review" not in item["warnings"]:
                item["warnings"].append("unresolved_request_requires_review")
    applicable_count = len(operations)
    visual_count = len(visual_operations)
    actionable_count = applicable_count + sum(
        bool(row.get("regeneration_supported")) for row in visual_operations
    )
    if (actionable_count or satisfied) and unresolved:
        status = "partial"
    elif actionable_count or satisfied:
        status = "ready"
    else:
        status = "needs_input"
    return {
        "schema_version": SCHEMA_VERSION,
        "parser_version": parsed["schema_version"] + (
            f"+{interpretation.get('schema')}" if interpretation else ""),
        "status": status,
        "request_sha256": request_hash(comment),
        "base_revision": int(base_revision),
        "segments_hash": segments_hash(current),
        "segments_content_hash": segments_content_hash(current),
        "audio_revision": int(audio_revision or 0),
        "audio_sha256": str(audio_sha256 or ""),
        "operations": [*operations, *visual_operations, *unresolved, *satisfied],
        "operation_count": len(operations) + visual_count + len(unresolved) + len(satisfied),
        "applicable_count": applicable_count,
        "visual_action_count": visual_count,
        "unresolved_count": len(unresolved),
        "satisfied_count": len(satisfied),
        "source_coverage": parsed["coverage"],
        "coverage_complete": parsed["coverage_complete"],
    }


def lyrics_preview_context(
    segments: Iterable[dict], *, revision: int, base_revision: int,
    base_segments_content_hash: str,
) -> dict:
    """Return the live lyric snapshot used by the operator preview.

    The snapshot is deliberately assembled at read time instead of being
    persisted in the proposal/audit trail.  ``matches_base`` is the same
    integrity condition enforced by apply, so the UI never presents an old
    proposal as if it were a valid preview of the current editor document.
    """
    current = normalize_segments([dict(row) for row in segments])
    current_hash = segments_content_hash(current)
    return {
        "revision": int(revision or 0),
        "segments_content_hash": current_hash,
        "matches_base": (
            int(revision or 0) == int(base_revision or 0)
            and current_hash == str(base_segments_content_hash or "")
        ),
        "segments": current,
    }


def apply_operations(
    current_segments: Iterable[dict], proposal: dict,
    operation_ids: Iterable[str],
) -> tuple[list[dict], list[dict]]:
    current = normalize_segments([dict(row) for row in current_segments])
    if segments_content_hash(current) != str(proposal.get("segments_content_hash") or ""):
        raise RuntimeError("change_request_proposal_stale")
    requested = [str(value) for value in operation_ids]
    if not requested or len(requested) != len(set(requested)):
        raise ValueError("operation_ids must be non-empty and unique")
    indexed = {
        str(row.get("id")): row for row in (proposal.get("operations") or [])
        if isinstance(row, dict)
    }
    selected = [indexed.get(value) for value in requested]
    if any(row is None for row in selected):
        raise ValueError("unknown change request operation")
    if any(not row.get("applicable") for row in selected):
        raise ValueError("manual-review operations cannot be applied")

    current_by_hash = {
        segments_content_hash([row]): row for row in current
    }
    claimed: set[str] = set()
    for operation in selected:
        before = operation.get("current_segments") or []
        after = operation.get("proposed_segments") or []
        kind = operation.get("kind")
        if kind == "set_metadata":
            if operation.get("field") not in {"artist", "song_title"} or not operation.get("proposed_value"):
                raise ValueError("invalid metadata operation")
            continue
        if kind == "delete_from":
            if not before or after:
                raise ValueError("invalid deletion operation")
        elif not before or not after or (len(after) != 1 and kind != "relayout"):
            raise ValueError("change request operations need source segments and one result")
        if kind not in {"merge_phrase", "relayout"} and len(before) != 1:
            raise ValueError("text change request operations must replace one segment")
        before_hash = segments_content_hash(before)
        after_hash = segments_content_hash(after)
        before_row_hashes = [segments_content_hash([row]) for row in before]
        if (
            before_hash != operation.get("current_segments_hash")
            or after_hash != operation.get("proposed_segments_hash")
            or any(value not in current_by_hash for value in before_row_hashes)
            or any(value in claimed for value in before_row_hashes)
        ):
            raise RuntimeError("change_request_proposal_stale")
        if kind == "merge_phrase":
            ordered = sorted(before, key=lambda row: float(row.get("start") or 0))
            proposed = after[0]
            if (
                float(proposed.get("start") or 0) != float(ordered[0].get("start") or 0)
                or float(proposed.get("end") or 0) != float(ordered[-1].get("end") or 0)
            ):
                raise ValueError("structural merge changed phrase boundaries")
        if kind == "relayout":
            # Re-cortar una frase o sumar una línea cantada: las líneas nuevas
            # quedan en orden, sin superponerse entre sí ni con las vecinas.
            outer_start = min(float(row.get("start") or 0) for row in before)
            outer_end = max(float(row.get("end") or 0) for row in before)
            before_hashes = {segments_content_hash([row]) for row in before}
            others = [row for row in current if segments_content_hash([row]) not in before_hashes]
            lower = max((float(row.get("end") or 0) for row in others
                         if float(row.get("end") or 0) <= outer_start + 1e-6), default=0.0)
            upper = min((float(row.get("start") or 0) for row in others
                         if float(row.get("start") or 0) >= outer_end - 1e-6), default=float("inf"))
            spans = [(float(row.get("start") or 0), float(row.get("end") or 0)) for row in after]
            if (spans[0][0] < lower - 1e-6 or spans[-1][1] > upper + 1e-6
                    or any(a[1] > b[0] + 1e-6 or a[0] >= a[1] for a, b in zip(spans, spans[1:]))
                    or spans[-1][0] >= spans[-1][1]):
                raise ValueError("structural relayout left the phrase span")
        if kind in {"timing", "set_interval", "set_start"}:
            old, new = before[0], after[0]
            if _identity(old.get("text")) != _identity(new.get("text")):
                raise ValueError("timing change request changed text")
            if (abs(float(new.get("start") or 0) - float(old.get("start") or 0)) > 6
                    or abs(float(new.get("end") or 0) - float(old.get("end") or 0)) > 6
                    or float(new.get("start") or 0) >= float(new.get("end") or 0)):
                raise ValueError("timing change request moved the line too far")
        claimed.update(before_row_hashes)

    result = [row for row in current if segments_content_hash([row]) not in claimed]
    for operation in selected:
        result.extend(deepcopy(operation["proposed_segments"]))
    result = normalize_segments(result)
    # Plain text operations must never move the timeline. Structural merges
    # deliberately replace adjacent fragments by their exact outer span.
    if not any(row.get("kind") in {"merge_phrase", "relayout", "timing", "set_interval", "set_start", "delete_from"} for row in selected):
        before_timing = [(row["start"], row["end"]) for row in current]
        after_timing = [(row["start"], row["end"]) for row in result]
        if before_timing != after_timing:
            raise ValueError("text change request changed timeline")
    return result, [deepcopy(row) for row in selected]
