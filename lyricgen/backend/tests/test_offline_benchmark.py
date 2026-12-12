"""Offline benchmark: anti-leakage split, metrics, and zero deterministic cost."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from qa.offline_benchmark import (  # noqa: E402
    FIXTURE,
    load_dataset,
    run_benchmark,
    self_test,
    title_key,
)


def test_self_test_fixture_holds_the_split_and_zero_cost():
    report = self_test()
    assert report["ok"] is True
    assert report["deterministic_cost_is_zero"] is True
    assert report["deterministic_incremental_api_cost_usd"] == 0.0
    assert report["anti_leakage"]["cross_split_groups"] == 0
    assert report["anti_leakage"]["retracted_in_splits"] == []
    evaluation = report["splits"]["evaluation"]
    assert evaluation["wer_micro"] == pytest.approx(0.2)
    assert evaluation["cer_micro"] == pytest.approx(7 / 46)
    assert evaluation["timing_mae_ms"] == pytest.approx(110)
    assert evaluation["timing_p95_ms"] == pytest.approx(275)
    assert evaluation["omissions"]["recall"] == pytest.approx(0.5)
    assert evaluation["omissions"]["precision"] == pytest.approx(1)
    assert evaluation["vocalization"]["recall"] == pytest.approx(1 / 3)
    assert evaluation["repetition_occurrence_mae"] == pytest.approx(4 / 3)
    assert evaluation["false_alerts_per_song"] == pytest.approx(1 / 3)
    assert evaluation["categories"]["timing"]["recall"] == pytest.approx(0.5)
    assert evaluation["categories"]["visual"]["precision"] == pytest.approx(1)
    assert evaluation["active_edit_ms"]["songs"] == 2
    assert evaluation["active_edit_ms"]["mean"] == pytest.approx(90000)
    assert evaluation["active_edit_ms"]["median"] == pytest.approx(90000)
    assert run_benchmark(FIXTURE)["benchmark_id"] == report["benchmark_id"]


def test_retracted_requests_cannot_leak_into_either_split():
    rows = load_dataset(FIXTURE)
    report = run_benchmark(rows, retracted_ids="486,487")
    ids = {row["change_request_id"] for row in report["assignments"]}
    assert 486 not in ids
    assert 487 not in ids
    assert 999 not in ids
    assert report["deterministic_cost_is_zero"] is True


def test_versions_and_related_masters_stay_on_one_side():
    rows = [
        {"song_id": "v1", "artist": "Los Nocheros", "title": "El Humahuaqueño",
         "master_id": "master-505", "country": "AR", "campaign": "mn",
         "reference_text": "cantar", "hypothesis_text": "cantar"},
        {"song_id": "live", "artist": "Los Nocheros", "title": "El Humahuaqueño (Live, MN)",
         "country": "AR", "campaign": "mn",
         "reference_text": "cantar", "hypothesis_text": "canta"},
        {"song_id": "other-master", "artist": "Los Nocheros", "title": "Otra Cosa",
         "master_id": "master-505", "country": "AR", "campaign": "mn",
         "reference_text": "paz", "hypothesis_text": "paz"},
    ]
    report = run_benchmark(rows)
    by_id = {row["song_id"]: row for row in report["assignments"]}
    assert by_id["v1"]["group_id"] == by_id["live"]["group_id"] == by_id["other-master"]["group_id"]
    assert len({by_id[name]["split"] for name in by_id}) == 1
    assert title_key("El Humahuaqueño (Live, MN)") == title_key("El Humahuaqueño")


def test_singleton_artists_alternate_inside_a_stratum():
    rows = [
        {"song_id": f"s{index}", "artist": f"Artista {index}", "title": "Tema",
         "country": "CL", "campaign": "Chile Noviembre",
         "reference_text": "a", "hypothesis_text": "a"}
        for index in range(3)
    ]
    report = run_benchmark(rows)
    splits = [row["split"] for row in sorted(report["assignments"], key=lambda row: row["group_id"])]
    assert splits == ["calibration", "evaluation", "calibration"]


def test_mixed_country_master_is_held_out_of_both_scores():
    report = run_benchmark(FIXTURE)
    evaluation_ids = {row["song_id"] for row in report["assignments"] if row["split"] == "evaluation"}
    assert "conflicto" not in evaluation_ids
    assert "conflicto-2" not in evaluation_ids
    # "a" vs "b" on the held-out master would move WER off 0.2 if it leaked.
    assert report["splits"]["evaluation"]["wer_micro"] == pytest.approx(0.2)


def test_nonzero_deterministic_cost_fails_the_zero_check():
    rows = load_dataset(FIXTURE)
    rows.append({
        "song_id": "paid-detector", "artist": "Zeta", "title": "Costo",
        "country": "AR", "campaign": "rock", "change_request_id": 1000,
        "reference_text": "a", "hypothesis_text": "a",
        "deterministic": True, "incremental_api_cost_usd": 0.02,
    })
    report = run_benchmark(rows)
    assert report["deterministic_cost_is_zero"] is False
    assert report["deterministic_incremental_api_cost_usd"] == pytest.approx(0.02)


def test_explicit_paid_rows_do_not_fail_the_deterministic_check():
    report = run_benchmark([{
        "song_id": "p2", "artist": "Zeta", "title": "Modelo",
        "country": "AR", "campaign": "rock", "deterministic": False,
        "incremental_api_cost_usd": 0.01,
        "reference_text": "a", "hypothesis_text": "a",
    }])
    assert report["deterministic_cost_is_zero"] is True
    assert report["paid_incremental_api_cost_usd"] == pytest.approx(0.01)


def test_gate_bundle_cost_and_offsets_are_scored_when_the_row_has_no_override():
    report = run_benchmark([{
        "song_id": "from-gate", "artist": "Zeta", "title": "Gate",
        "country": "AR", "campaign": "rock", "deterministic": True,
        "reference_text": "hola", "hypothesis_text": "hola",
        "quality_gate": {
            "incremental_cost_usd": 0.0,
            "items": [{
                "category": "timing", "state": "WARN",
                "incremental_cost_usd": 0.0,
                "evidence": {"offset_ms": 80, "offset_bound": "measured"},
            }],
        },
    }])
    assert report["deterministic_cost_is_zero"] is True
    assert report["splits"]["calibration"]["timing_mae_ms"] == pytest.approx(80)


def test_censored_timing_bounds_do_not_enter_mae_or_p95():
    base = {
        "artist": "Zeta", "title": "Cota", "country": "AR", "campaign": "rock",
        "reference_text": "a", "hypothesis_text": "a", "deterministic": True,
    }
    censored = run_benchmark([{
        **base,
        "song_id": "bounds",
        "quality_gate": {
            "incremental_cost_usd": 0.0,
            "items": [
                {"category": "timing", "state": "REVIEW", "incremental_cost_usd": 0.0,
                 "evidence": {"offset_ms": -150, "offset_bound": "at_or_before"}},
                {"category": "timing", "state": "PASS", "incremental_cost_usd": 0.0,
                 "evidence": {"offset_ms": 0, "offset_bound": "by_onset"}},
                {"category": "timing", "state": "WARN", "incremental_cost_usd": 0.0,
                 "evidence": {"offset_ms": 150, "offset_bound": "at_or_before"}},
            ],
        },
    }])
    metrics = censored["splits"]["calibration"]
    assert metrics["timing_status"] == "NOT_EVALUATED"
    assert metrics["timing_mae_ms"] is None
    assert metrics["timing_p95_ms"] is None
    assert metrics["timing_censored"]["count"] == 3
    assert metrics["timing_censored"]["at_or_before_ms"] == [-150, 150]
    assert metrics["timing_censored"]["by_onset_ms"] == [0]

    mixed = run_benchmark([{
        **base,
        "song_id": "mixed",
        "quality_gate": {
            "incremental_cost_usd": 0.0,
            "items": [
                {"category": "timing", "incremental_cost_usd": 0.0,
                 "evidence": {"offset_ms": 40, "offset_bound": "measured"}},
                {"category": "timing", "incremental_cost_usd": 0.0,
                 "evidence": {"offset_ms": 150, "offset_bound": "at_or_before"}},
            ],
        },
    }])
    got = mixed["splits"]["calibration"]
    assert got["timing_status"] == "EVALUATED"
    assert got["timing_mae_ms"] == pytest.approx(40)
    assert got["timing_p95_ms"] == pytest.approx(40)
    assert got["timing_censored"]["count"] == 1
    assert got["timing_censored"]["at_or_before_ms"] == [150]


def test_missing_evidence_is_not_a_zero():
    report = run_benchmark([])
    evaluation = report["splits"]["evaluation"]
    assert evaluation["wer_status"] == "NOT_EVALUATED"
    assert evaluation["wer_micro"] is None
    assert evaluation["timing_status"] == "NOT_EVALUATED"
    assert evaluation["timing_mae_ms"] is None
    assert evaluation["active_edit_ms"]["status"] == "NOT_EVALUATED"
    assert evaluation["active_edit_ms"]["mean"] is None
    assert report["deterministic_cost_is_zero"] is True


def test_active_edit_ms_absent_is_not_imputed():
    report = run_benchmark([
        {"song_id": "with", "artist": "A", "title": "Uno", "country": "AR", "campaign": "c",
         "reference_text": "a", "hypothesis_text": "a", "active_edit_ms": 1000},
        {"song_id": "without", "artist": "A", "title": "Dos", "country": "AR", "campaign": "c",
         "reference_text": "b", "hypothesis_text": "b"},
        {"song_id": "null", "artist": "A", "title": "Tres", "country": "AR", "campaign": "c",
         "reference_text": "c", "hypothesis_text": "c", "active_edit_ms": None},
    ])
    scored = (
        report["splits"]["calibration"]["active_edit_ms"]["songs"]
        + report["splits"]["evaluation"]["active_edit_ms"]["songs"]
    )
    assert scored == 1
    means = [
        report["splits"]["calibration"]["active_edit_ms"]["mean"],
        report["splits"]["evaluation"]["active_edit_ms"]["mean"],
    ]
    assert 1000 in means
    assert 0 not in means
