"""Offline anti-leakage benchmark for the Genly quality gate.

The runner scores a JSON dataset of historical change requests and clean
control deliveries. It does not open a database, does not read media, and
does not call a paid API. Grouping keeps every version and related master of
a song on the same side of a 50/50 split. The split is stratified by country
and campaign, and within each artist.

Retracted requests are dropped before grouping. The default exclusion list
is change requests 486 and 487.

Deterministic P0/P1 rows must report an incremental API cost of zero. A
non-zero cost is a failed check, not a rounded success.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Mapping, Sequence

SCHEMA = "genly.quality_gate.benchmark.v1"
DEFAULT_RETRACTED_IDS = frozenset({486, 487})
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "gate_c_benchmark_self_test.json"


def _norm(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).casefold()
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def title_key(value: Any) -> str:
    """Fold a title so parenthetical version tags stay with the song."""
    stripped = re.sub(r"\s*[\(\[][^)\]]*[\)\]]\s*", " ", str(value or ""))
    return _norm(stripped)


def _cr_id(row: Mapping[str, Any]) -> int | None:
    raw = row.get("change_request_id", row.get("cr_id"))
    try:
        number = int(raw)
    except (TypeError, ValueError):
        return None
    return number


def _parse_id_list(value: str | Sequence[int] | None) -> frozenset[int]:
    if value is None:
        return DEFAULT_RETRACTED_IDS
    if isinstance(value, str):
        found = []
        for part in value.split(","):
            part = part.strip()
            if not part:
                continue
            found.append(int(part))
        return frozenset(found)
    return frozenset(int(item) for item in value)


def load_dataset(source: Mapping[str, Any] | Sequence[Mapping[str, Any]] | str | Path) -> list[dict[str, Any]]:
    if isinstance(source, Mapping):
        songs = source.get("songs")
    elif isinstance(source, (str, Path)):
        payload = json.loads(Path(source).read_text(encoding="utf-8"))
        songs = payload.get("songs") if isinstance(payload, Mapping) else payload
    else:
        songs = source
    if not isinstance(songs, list):
        raise ValueError("dataset songs must be a list")
    return [dict(row) for row in songs if isinstance(row, Mapping)]


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[int, int] = {}

    def add(self, item: int) -> None:
        self.parent.setdefault(item, item)

    def find(self, item: int) -> int:
        self.add(item)
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left: int, right: int) -> None:
        root_left, root_right = self.find(left), self.find(right)
        if root_left != root_right:
            self.parent[root_right] = root_left


def _same_song(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return left["artist_key"] == right["artist_key"] and left["title_key"] == right["title_key"]


def _same_master(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    master = str(left.get("master_id") or "").strip()
    return bool(master) and master == str(right.get("master_id") or "").strip()


def _prepare(rows: Sequence[Mapping[str, Any]], retracted_ids: frozenset[int]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    kept: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for row in rows:
        change_id = _cr_id(row)
        if row.get("retracted") is True or (change_id is not None and change_id in retracted_ids):
            excluded.append({
                "song_id": row.get("song_id"),
                "change_request_id": change_id,
                "reason": "retracted",
            })
            continue
        artist_key = _norm(row.get("artist"))
        folded_title = title_key(row.get("title"))
        if not artist_key or not folded_title:
            excluded.append({
                "song_id": row.get("song_id"),
                "change_request_id": change_id,
                "reason": "invalid_identity",
            })
            continue
        prepared = dict(row)
        prepared["artist_key"] = artist_key
        prepared["title_key"] = folded_title
        prepared["country_key"] = _norm(row.get("country"))
        prepared["campaign_key"] = _norm(row.get("campaign"))
        prepared["change_request_id"] = change_id
        kept.append(prepared)
    return kept, excluded


def _groups(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    union = _UnionFind()
    for index, _row in enumerate(rows):
        union.add(index)
    for index, row in enumerate(rows):
        for earlier in range(index):
            if _same_song(row, rows[earlier]) or _same_master(row, rows[earlier]):
                union.union(index, earlier)
    buckets: dict[int, list[int]] = defaultdict(list)
    for index in range(len(rows)):
        buckets[union.find(index)].append(index)
    groups = []
    for indexes in buckets.values():
        members = [rows[index] for index in indexes]
        song_ids = sorted(str(member.get("song_id") or index) for index, member in zip(indexes, members))
        strata = sorted({(member["country_key"], member["campaign_key"]) for member in members})
        conflict = len(strata) != 1
        country, campaign = strata[0] if not conflict else ("", "")
        groups.append({
            "group_id": "|".join(song_ids),
            "song_ids": song_ids,
            "members": members,
            "artist_key": members[0]["artist_key"],
            "title_key": members[0]["title_key"],
            "country": country,
            "campaign": campaign,
            "conflict": conflict,
            "strata": [{"country": item[0], "campaign": item[1]} for item in strata],
        })
    groups.sort(key=lambda group: group["group_id"])
    return groups


def _assign_splits(groups: Sequence[dict[str, Any]]) -> None:
    """50/50 inside each artist, stratified by country and campaign.

    Song groups are the assignment unit, so versions and related masters
    cannot land on opposite sides. An artist with several groups in one
    stratum gives half to calibration (the odd group stays in calibration).
    Artists with a single group in the stratum alternate, in group-id order,
    so one-song artists do not all fall into the same side.
    """
    by_stratum: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for group in groups:
        if group["conflict"]:
            group["split"] = "held_out"
            continue
        by_stratum[(group["country"], group["campaign"])].append(group)
    for stratum in sorted(by_stratum):
        by_artist: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for group in by_stratum[stratum]:
            by_artist[group["artist_key"]].append(group)
        singletons: list[dict[str, Any]] = []
        for artist in sorted(by_artist):
            artist_groups = sorted(by_artist[artist], key=lambda group: group["group_id"])
            if len(artist_groups) == 1:
                singletons.append(artist_groups[0])
                continue
            calibration_count = (len(artist_groups) + 1) // 2
            for index, group in enumerate(artist_groups):
                group["split"] = "calibration" if index < calibration_count else "evaluation"
        singletons.sort(key=lambda group: group["group_id"])
        for index, group in enumerate(singletons):
            group["split"] = "calibration" if index % 2 == 0 else "evaluation"


def _levenshtein(left: Sequence[Any], right: Sequence[Any]) -> int:
    if not left:
        return len(right)
    if not right:
        return len(left)
    previous = list(range(len(right) + 1))
    for i, symbol in enumerate(left, start=1):
        current = [i]
        for j, other in enumerate(right, start=1):
            cost = 0 if symbol == other else 1
            current.append(min(current[-1] + 1, previous[j] + 1, previous[j - 1] + cost))
        previous = current
    return previous[-1]


def _tokens(text: str) -> list[str]:
    return _norm(text).split()


def wer(reference: str, hypothesis: str) -> float | None:
    ref = _tokens(reference)
    hyp = _tokens(hypothesis)
    if not ref and not hyp:
        return 0.0
    if not ref:
        return 1.0
    return _levenshtein(ref, hyp) / len(ref)


def cer(reference: str, hypothesis: str) -> float | None:
    ref = list(_norm(reference).replace(" ", ""))
    hyp = list(_norm(hypothesis).replace(" ", ""))
    if not ref and not hyp:
        return 0.0
    if not ref:
        return 1.0
    return _levenshtein(ref, hyp) / len(ref)


def _percentile(values: Sequence[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * (percentile / 100.0)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return ordered[low]
    weight = rank - low
    return ordered[low] + (ordered[high] - ordered[low]) * weight


def _song_cost(song: Mapping[str, Any]) -> float:
    if song.get("incremental_api_cost_usd") is not None:
        return float(song.get("incremental_api_cost_usd") or 0.0)
    gate = song.get("quality_gate") if isinstance(song.get("quality_gate"), Mapping) else {}
    if gate.get("incremental_cost_usd") is not None:
        return float(gate.get("incremental_cost_usd") or 0.0)
    return sum(float(item.get("incremental_cost_usd") or 0.0) for item in (gate.get("items") or []) if isinstance(item, Mapping))


# Gate C probes are one-sided. ``at_or_before`` and ``by_onset`` are bounds,
# not the instant the glyph appeared. They must not enter MAE or p95.
_CENSORED_OFFSET_BOUNDS = frozenset({"at_or_before", "by_onset"})
_MEASURED_OFFSET_BOUNDS = frozenset({"measured", "exact"})


def _timing_offsets(song: Mapping[str, Any]) -> tuple[list[float], list[dict[str, Any]]]:
    """Return exact offsets and, separately, censored Gate C bounds.

    An explicit ``timing_offsets_ms`` list is a measured dataset. Offsets read
    from a quality-gate bundle count as measurements only when the item says
    ``offset_bound`` is ``measured`` or ``exact``. ``at_or_before`` and
    ``by_onset`` stay in the censored list.
    """
    if isinstance(song.get("timing_offsets_ms"), list):
        return [float(value) for value in song["timing_offsets_ms"]], []
    gate = song.get("quality_gate") if isinstance(song.get("quality_gate"), Mapping) else {}
    measured: list[float] = []
    censored: list[dict[str, Any]] = []
    for item in gate.get("items") or []:
        if not isinstance(item, Mapping) or item.get("category") not in {"timing", "appearance_timing"}:
            continue
        evidence = item.get("evidence") if isinstance(item.get("evidence"), Mapping) else {}
        bound = str(evidence.get("offset_bound") or "")
        values: list[float] = []
        if "offset_ms" in evidence:
            values.append(float(evidence["offset_ms"]))
        for value in evidence.get("offsets_ms") or []:
            if isinstance(value, Mapping) and "offset_ms" in value:
                nested = str(value.get("offset_bound") or bound)
                number = float(value["offset_ms"])
                if nested in _CENSORED_OFFSET_BOUNDS or nested not in _MEASURED_OFFSET_BOUNDS:
                    censored.append({"offset_ms": number, "offset_bound": nested or "unlabeled"})
                else:
                    measured.append(number)
            else:
                values.append(float(value))
        if not values:
            continue
        if bound in _MEASURED_OFFSET_BOUNDS:
            measured.extend(values)
        else:
            censored.extend(
                {"offset_ms": number, "offset_bound": bound or "unlabeled"}
                for number in values
            )
    return measured, censored


def _precision_recall(true_positive: int, false_positive: int, false_negative: int) -> dict[str, Any]:
    precision = true_positive / (true_positive + false_positive) if true_positive + false_positive else None
    recall = true_positive / (true_positive + false_negative) if true_positive + false_negative else None
    return {
        "precision": precision,
        "recall": recall,
        "tp": true_positive,
        "fp": false_positive,
        "fn": false_negative,
        "status": "EVALUATED" if precision is not None or recall is not None else "NOT_EVALUATED",
    }


def _vocalization_counts(song: Mapping[str, Any]) -> tuple[int, int, int] | None:
    payload = song.get("vocalizations")
    if not isinstance(payload, Mapping):
        return None
    expected = [_norm(item) for item in payload.get("expected") or [] if _norm(item)]
    found = [_norm(item) for item in payload.get("found") or [] if _norm(item)]
    remaining = list(found)
    hits = 0
    for token in expected:
        if token in remaining:
            remaining.remove(token)
            hits += 1
    return hits, len(expected), len(found)


def score_songs(songs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Score one split. Missing evidence stays None / NOT_EVALUATED, never a fake zero."""
    word_distance = 0
    word_total = 0
    char_distance = 0
    char_total = 0
    wer_values: list[float] = []
    cer_values: list[float] = []
    wer_songs = 0
    omission_tp = omission_fp = omission_fn = 0
    omission_songs = 0
    repetition_errors: list[float] = []
    vocal_hits = vocal_expected = vocal_found = 0
    vocal_songs = 0
    timing: list[float] = []
    censored: list[dict[str, Any]] = []
    category: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    false_alerts: list[int] = []
    edit_times: list[float] = []
    for song in songs:
        if "reference_text" in song and "hypothesis_text" in song and song.get("reference_text") is not None and song.get("hypothesis_text") is not None:
            reference = str(song.get("reference_text") or "")
            hypothesis = str(song.get("hypothesis_text") or "")
            ref_words = _tokens(reference)
            hyp_words = _tokens(hypothesis)
            ref_chars = list(_norm(reference).replace(" ", ""))
            hyp_chars = list(_norm(hypothesis).replace(" ", ""))
            word_distance += _levenshtein(ref_words, hyp_words)
            word_total += len(ref_words)
            char_distance += _levenshtein(ref_chars, hyp_chars)
            char_total += len(ref_chars)
            word_score = wer(reference, hypothesis)
            char_score = cer(reference, hypothesis)
            if word_score is not None:
                wer_values.append(word_score)
            if char_score is not None:
                cer_values.append(char_score)
            wer_songs += 1
        omissions = song.get("omissions")
        if isinstance(omissions, list):
            omission_songs += 1
            for item in omissions:
                if not isinstance(item, Mapping):
                    continue
                alerted = bool(item.get("alerted"))
                is_omission = bool(item.get("is_omission"))
                if alerted and is_omission:
                    omission_tp += 1
                elif alerted and not is_omission:
                    omission_fp += 1
                elif is_omission and not alerted:
                    omission_fn += 1
        repetitions = song.get("repetitions")
        if isinstance(repetitions, Mapping) and repetitions.get("expected_count") is not None and repetitions.get("actual_count") is not None:
            repetition_errors.append(abs(float(repetitions["expected_count"]) - float(repetitions["actual_count"])))
        vocal = _vocalization_counts(song)
        if vocal is not None:
            hits, expected, found = vocal
            vocal_hits += hits
            vocal_expected += expected
            vocal_found += found
            vocal_songs += 1
        measured_offsets, censored_offsets = _timing_offsets(song)
        timing.extend(abs(value) for value in measured_offsets)
        censored.extend(censored_offsets)
        categories = song.get("categories")
        if isinstance(categories, Mapping):
            for name, row in categories.items():
                if not isinstance(row, Mapping):
                    continue
                label = bool(row.get("label"))
                alert = bool(row.get("alert"))
                bucket = category[str(name)]
                if label and alert:
                    bucket[0] += 1
                elif alert and not label:
                    bucket[1] += 1
                elif label and not alert:
                    bucket[2] += 1
        if isinstance(song.get("alerts"), list):
            false_alerts.append(sum(1 for alert in song["alerts"] if isinstance(alert, Mapping) and not alert.get("true_positive")))
        if "active_edit_ms" in song and song.get("active_edit_ms") is not None:
            edit_times.append(float(song["active_edit_ms"]))
    omissions = _precision_recall(omission_tp, omission_fp, omission_fn)
    if omission_songs == 0:
        omissions["status"] = "NOT_EVALUATED"
    return {
        "songs": len(songs),
        "wer_micro": _rate(word_distance, word_total, counted=wer_songs),
        "wer_macro": (sum(wer_values) / len(wer_values)) if wer_values else None,
        "cer_micro": _rate(char_distance, char_total, counted=wer_songs),
        "cer_macro": (sum(cer_values) / len(cer_values)) if cer_values else None,
        "wer_status": "EVALUATED" if wer_songs else "NOT_EVALUATED",
        "omissions": omissions,
        "repetition_occurrence_mae": (sum(repetition_errors) / len(repetition_errors)) if repetition_errors else None,
        "repetition_status": "EVALUATED" if repetition_errors else "NOT_EVALUATED",
        "vocalization": {
            **_precision_recall(vocal_hits, max(0, vocal_found - vocal_hits), max(0, vocal_expected - vocal_hits)),
            "status": "EVALUATED" if vocal_songs and (vocal_expected or vocal_found) else "NOT_EVALUATED",
        },
        "timing_mae_ms": (sum(timing) / len(timing)) if timing else None,
        "timing_p95_ms": _percentile(timing, 95),
        "timing_status": "EVALUATED" if timing else "NOT_EVALUATED",
        "timing_censored": {
            "count": len(censored),
            "at_or_before_ms": [row["offset_ms"] for row in censored if row["offset_bound"] == "at_or_before"],
            "by_onset_ms": [row["offset_ms"] for row in censored if row["offset_bound"] == "by_onset"],
            "unlabeled_ms": [row["offset_ms"] for row in censored if row["offset_bound"] == "unlabeled"],
        },
        "categories": {name: _precision_recall(*counts) for name, counts in sorted(category.items())},
        "false_alerts_per_song": (sum(false_alerts) / len(false_alerts)) if false_alerts else None,
        "false_alerts_status": "EVALUATED" if false_alerts else "NOT_EVALUATED",
        "active_edit_ms": {
            "songs": len(edit_times),
            "mean": (sum(edit_times) / len(edit_times)) if edit_times else None,
            "median": _percentile(edit_times, 50),
            "p90": _percentile(edit_times, 90),
            "status": "EVALUATED" if edit_times else "NOT_EVALUATED",
        },
    }


def _assignments(groups: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for group in groups:
        for member in group["members"]:
            rows.append({
                "song_id": member.get("song_id"),
                "group_id": group["group_id"],
                "split": group["split"],
                "artist": member.get("artist"),
                "title": member.get("title"),
                "country": member.get("country"),
                "campaign": member.get("campaign"),
                "change_request_id": member.get("change_request_id"),
            })
    rows.sort(key=lambda row: (str(row["split"]), str(row["group_id"]), str(row["song_id"])))
    return rows


def _rate(distance: int, total: int, *, counted: int) -> float | None:
    if not counted:
        return None
    if total:
        return distance / total
    return 0.0 if distance == 0 else 1.0


def _cross_split_groups(assignments: Sequence[Mapping[str, Any]]) -> int:
    seen: dict[str, set[str]] = defaultdict(set)
    for row in assignments:
        if row.get("split") in {"calibration", "evaluation"}:
            seen[str(row.get("group_id"))].add(str(row.get("split")))
    return sum(len(splits) > 1 for splits in seen.values())


def run_benchmark(
    source: Mapping[str, Any] | Sequence[Mapping[str, Any]] | str | Path,
    *,
    retracted_ids: str | Sequence[int] | None = None,
) -> dict[str, Any]:
    songs = load_dataset(source)
    excluded_ids = _parse_id_list(retracted_ids)
    kept, excluded = _prepare(songs, excluded_ids)
    groups = _groups(kept)
    _assign_splits(groups)
    by_split: dict[str, list[Mapping[str, Any]]] = {"calibration": [], "evaluation": [], "held_out": []}
    for group in groups:
        by_split[group["split"]].extend(group["members"])
    deterministic = [row for row in kept if row.get("deterministic", True) is not False]
    paid = [row for row in kept if row.get("deterministic", True) is False]
    deterministic_cost = round(sum(_song_cost(row) for row in deterministic), 6)
    assignments = _assignments(groups)
    leaked = [
        row["change_request_id"]
        for row in assignments
        if row["change_request_id"] in excluded_ids and row["split"] in {"calibration", "evaluation"}
    ]
    identity = json.dumps(assignments, sort_keys=True, default=str)
    return {
        "schema": SCHEMA,
        "benchmark_id": hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16],
        "excluded_change_request_ids": sorted(excluded_ids),
        "excluded": excluded,
        "anti_leakage": {
            "groups": len(groups),
            "cross_split_groups": _cross_split_groups(assignments),
            "retracted_in_splits": leaked,
            "held_out_groups": sum(group["split"] == "held_out" for group in groups),
        },
        "assignments": assignments,
        "splits": {name: score_songs(rows) for name, rows in by_split.items()},
        "deterministic_incremental_api_cost_usd": deterministic_cost,
        "deterministic_cost_is_zero": abs(deterministic_cost) < 1e-9,
        "paid_incremental_api_cost_usd": round(sum(_song_cost(row) for row in paid), 6),
        "incremental_api_cost_usd": round(sum(_song_cost(row) for row in kept), 6),
    }


def self_test(fixture: Path | None = None) -> dict[str, Any]:
    """Score the synthetic fixture. No database and no copyrighted media."""
    report = run_benchmark(fixture or FIXTURE)
    evaluation = {row["song_id"] for row in report["assignments"] if row["split"] == "evaluation"}
    calibration = {row["song_id"] for row in report["assignments"] if row["split"] == "calibration"}
    held = {row["song_id"] for row in report["assignments"] if row["split"] == "held_out"}
    excluded_ids = {row["change_request_id"] for row in report["excluded"]}
    failures = []
    if not {486, 487, 999} <= excluded_ids:
        failures.append(f"retracted ids missing from exclusion: {excluded_ids}")
    if excluded_ids & {row["change_request_id"] for row in report["assignments"]}:
        failures.append("retracted request survived into a split")
    grouped = defaultdict(set)
    for row in report["assignments"]:
        grouped[row["group_id"]].add(row["split"])
    if any(len(splits) != 1 for splits in grouped.values()):
        failures.append("a song group crossed the split")
    uno = [row for row in report["assignments"] if row["song_id"] in {"alfa-uno-v1", "alfa-uno-live"}]
    if len(uno) != 2 or uno[0]["split"] != uno[1]["split"] or uno[0]["group_id"] != uno[1]["group_id"]:
        failures.append("versions of Uno did not stay together")
    if "alfa-uno-v1" not in evaluation or "alfa-dos" not in calibration:
        failures.append(f"artist split unexpected: cal={calibration} eval={evaluation}")
    if "beta-tres" not in evaluation or "beta-cuatro" not in calibration:
        failures.append("country/campaign stratum did not split Beta")
    if held != {"conflicto", "conflicto-2"}:
        failures.append(f"master spanning countries was not held out: {held}")
    metrics = report["splits"]["evaluation"]
    if abs((metrics["wer_micro"] or -1) - 0.2) > 1e-9:
        failures.append(f"wer_micro {metrics['wer_micro']}")
    if abs((metrics["timing_mae_ms"] or -1) - 110) > 1e-9:
        failures.append(f"timing mae {metrics['timing_mae_ms']}")
    if abs((metrics["timing_p95_ms"] or -1) - 275) > 1e-9:
        failures.append(f"timing p95 {metrics['timing_p95_ms']}")
    if abs((metrics["omissions"]["recall"] or -1) - 0.5) > 1e-9 or abs((metrics["omissions"]["precision"] or -1) - 1) > 1e-9:
        failures.append(f"omissions {metrics['omissions']}")
    if abs((metrics["vocalization"]["recall"] or -1) - (1 / 3)) > 1e-9:
        failures.append(f"vocalization {metrics['vocalization']}")
    if abs((metrics["repetition_occurrence_mae"] or -1) - (4 / 3)) > 1e-9:
        failures.append(f"repetition {metrics['repetition_occurrence_mae']}")
    if abs((metrics["false_alerts_per_song"] or -1) - (1 / 3)) > 1e-9:
        failures.append(f"false alerts {metrics['false_alerts_per_song']}")
    edits = metrics["active_edit_ms"]
    if edits["songs"] != 2 or abs((edits["mean"] or -1) - 90000) > 1e-9:
        failures.append(f"edit time {edits}")
    if not report["deterministic_cost_is_zero"] or report["deterministic_incremental_api_cost_usd"] != 0.0:
        failures.append("deterministic cost was not zero")
    if report["splits"]["calibration"]["omissions"]["precision"] != 0:
        failures.append("control false omission did not score as precision 0")
    if failures:
        raise AssertionError("; ".join(failures))
    report["ok"] = True
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline quality-gate benchmark (no database, no media, no paid API)")
    parser.add_argument("--dataset", help="JSON dataset of positive change requests and clean controls")
    parser.add_argument("--self-test", action="store_true", help="Score the synthetic fixture and exit")
    parser.add_argument("--exclude-cr", default="486,487", help="Comma-separated retracted change-request ids")
    parser.add_argument("--out", help="Optional path for the JSON report")
    args = parser.parse_args(argv)
    try:
        if args.self_test:
            report = self_test()
        else:
            if not args.dataset:
                parser.error("--dataset is required unless --self-test is set")
            report = run_benchmark(args.dataset, retracted_ids=args.exclude_cr)
    except (OSError, ValueError, AssertionError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    if args.self_test:
        return 0
    return 0 if report.get("deterministic_cost_is_zero") and not report["anti_leakage"]["retracted_in_splits"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
