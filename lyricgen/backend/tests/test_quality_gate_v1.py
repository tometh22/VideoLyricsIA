"""Shadow Gate A: schema v1, evidence, windows, and lyric detectors."""
from types import SimpleNamespace

import pytest

import quality_gate_a
import quality_gate_evidence
import quality_gate_schema as schema
import quality_rollout
import review_signals
import targeted_consensus as tc
import transcription_quality as tq
from quality_gate_editor import observe_editor_checkpoint
from quality_shadow import build_quality_gate_event


IDENTITY = {
    "job_id": "5d2e03f29a97",
    "delivery_id": 1600,
    "asset_hash": "sha256:" + "ab" * 32,
    "pipeline_version": "test-release",
    "renderer_version": "test-release",
    "confidence_calibration_status": "uncalibrated",
}


def _segment(start, end, text, words=None):
    row = {"start": start, "end": end, "text": text}
    if words is not None:
        row["words"] = words
    return row


def _words(text, start=0.0):
    tokens = text.split()
    return [
        {"word": token, "start": start + index, "end": start + index + 0.8}
        for index, token in enumerate(tokens)
    ]


def test_schema_never_records_missing_evidence_or_errors_as_pass():
    missing = schema.build_record(
        IDENTITY, detector_version="A-EVIDENCE@1", category="audio_coverage",
        reason_code="asr_words_unavailable", state="PASS", evidence_missing=True,
    )
    failed = schema.build_record(
        IDENTITY, detector_version="A-EVIDENCE@1", category="audio_coverage",
        reason_code="coverage_measurement_failed", state="PASS",
        infrastructure_error=True,
    )
    assert missing["schema"] == "genly.quality_gate.v1"
    assert missing["state"] == "NOT_EVALUATED"
    assert failed["state"] == "ERROR"
    assert failed["severity"] == "critical"
    assert missing["incremental_cost_usd"] == 0.0
    assert failed["incremental_cost_usd"] == 0.0
    for field in schema.RECORD_FIELDS:
        assert field in missing
    assert schema.rollup_state(["PASS", "NOT_EVALUATED"]) == "NOT_EVALUATED"
    assert schema.rollup_state(["REVIEW", "NOT_EVALUATED", "WARN"]) == "REVIEW"
    assert schema.rollup_state(["ERROR", "PASS"]) == "ERROR"
    assert schema.rollup_state([]) == "NOT_EVALUATED"
    assert schema.resolution_rate(1, 4) == 0.25
    assert schema.resolution_rate(0, 0) is None


def test_detector_flags_are_shadow_by_default_and_cannot_apply(monkeypatch):
    for name in quality_rollout._GATE_A_FLAGS.values():
        monkeypatch.delenv(name, raising=False)
    assert quality_rollout.detector_mode("A-REG") == "shadow"
    assert quality_rollout.detector_enabled("A-WT") is True
    monkeypatch.setenv("QUALITY_GATE_A_REG", "apply")
    assert quality_rollout.detector_mode("A-REG") == "shadow"
    monkeypatch.setenv("QUALITY_GATE_A_VOC", "0")
    assert quality_rollout.detector_enabled("A-VOC") is False
    assert quality_rollout.detector_mode("A-UNKNOWN") == "off"


def test_missing_coverage_is_not_evaluated_and_not_a_measured_risk():
    quality = tq.evaluate(
        [_segment(1, 2, "linea intacta")],
        {
            "evidence_status": "not_evaluated",
            "evidence_reason": "asr_words_unavailable",
            "audio_coverage": 0.2,
            "uncovered_seconds": 40,
            "text_mismatches": 3,
            "voiced_gap_s": 12,
        },
    )
    codes = {reason["code"] for reason in quality["reasons"]}
    assert quality["decision"] != "pass"
    assert quality["render_blocked"] is True
    assert quality["evidence_evaluation"]["state"] == "NOT_EVALUATED"
    assert quality["evidence_evaluation"]["reason"] == "asr_words_unavailable"
    assert "quality_evidence_unavailable" in codes
    assert "low_audio_coverage" not in codes
    assert "voiced_gap" not in codes
    assert "text_audio_mismatch" not in codes


def test_fresh_coverage_replaces_stale_numbers_or_marks_not_evaluated():
    stale = {"audio_coverage": 1.0, "uncovered_seconds": 0, "is_live": True,
             "text_mismatches": 0, "voiced_gap_s": 0}
    missing = quality_gate_evidence.fresh_coverage_metrics(
        [_segment(0, 2, "hola mundo")], words=[], previous=stale,
    )
    assert missing["evidence_status"] == "not_evaluated"
    assert "audio_coverage" not in missing
    assert missing["is_live"] is True

    segments = [_segment(0, 3, "hola mundo")]
    measured = quality_gate_evidence.fresh_coverage_metrics(
        segments, words=_words("hola mundo"), previous=stale,
    )
    assert measured["evidence_status"] == "available"
    assert measured["audio_coverage"] == pytest.approx(1.0)
    assert measured["is_live"] is True
    assert measured["voiced_gaps_measured"] is False


def test_measured_clean_coverage_is_available_not_a_generic_review(monkeypatch):
    monkeypatch.setattr(tq, "calibration_identity", lambda: {
        "calibrated": True, "calibration_id": "bench",
        "artifact_sha256": "x", "release_report_sha256": "y",
        "manifest_sha256": "z", "policy_version": tq.POLICY_VERSION,
        "config_fingerprint": "fp",
    })
    quality = tq.evaluate(
        [_segment(0, 2, "hola mundo")],
        {
            "audio_coverage": 1.0, "uncovered_seconds": 0,
            "text_mismatches": 0, "voiced_gap_s": 0,
            "evidence_status": "available",
        },
    )
    codes = {reason["code"] for reason in quality["reasons"]}
    assert "quality_evidence_unavailable" not in codes
    assert quality["evidence_evaluation"]["state"] == "AVAILABLE"


def test_actionable_windows_prefer_short_high_signal_inside_the_same_budget():
    long_gap = {"start": 0, "end": 30, "reasons": ["voiced_gap"], "id": "long"}
    short_gap = {"start": 40, "end": 46, "reasons": ["voiced_gap"], "id": "short"}
    mismatch = {"start": 90, "end": 120, "reasons": ["text_mismatch"], "id": "mismatch"}
    selected, meta = tc.select_actionable_windows(
        [mismatch, long_gap, short_gap], max_windows=2,
        max_billed_s=20, max_clip_s=40,
    )
    assert [item["id"] for item in selected] == ["short"]
    assert meta["selection_policy"] == "top_k_short_high_signal"
    assert meta["windows_skipped_budget"] >= 1
    assert meta["selected_billed_seconds"] <= 20

    roomy, _meta = tc.select_actionable_windows(
        [long_gap], max_windows=1, max_billed_s=80, max_clip_s=40,
    )
    assert roomy[0]["end"] - roomy[0]["start"] <= 16.0
    assert roomy[0]["coverage_complete"] is False
    assert long_gap["coverage_complete"] is False


def test_resolution_rate_is_recorded_without_raising_the_budget(monkeypatch):
    monkeypatch.setenv("TARGETED_CONSENSUS_MAX_BILLED_SECONDS", "5")
    monkeypatch.setenv("TARGETED_CONSENSUS_MAX_WINDOWS", "3")
    _output, stats = tc.reprocess(
        {"segments": [], "_asr_words": []}, "mix.wav",
        [{"start": 0, "end": 10, "reasons": ["text_mismatch"]}],
        transcribe_fn=lambda *_a, **_k: [], stem_path="stem.wav",
    )
    assert stats["asr_calls"] == 0
    assert "cost_budget" in stats["declined"]
    assert stats["selection_policy"] == "top_k_short_high_signal"
    assert stats["audio_seconds_billed"] == 0.0
    assert stats["resolution_rate"] is None


def test_word_timing_flags_missing_and_stale_tokens_without_rewriting():
    stale = _segment(
        134.4, 138.0, "carnavalito para cantar",
        words=[
            {"word": "bongo", "start": 132.0, "end": 133.0},
            {"word": "carnavalito", "start": 133.0, "end": 134.2},
            {"word": "para", "start": 134.2, "end": 135.0},
        ],
    )
    missing = _segment(10, 12, "cuatro de cuatro minutos")
    original = [dict(stale), dict(missing)]
    gate = quality_gate_a.build_gate_a(
        identity=IDENTITY, segments=[stale, missing],
        reference_text="", asr_words=[], metrics={
            "evidence_status": "not_evaluated",
            "evidence_reason": "asr_words_unavailable",
        },
        detectors=("A-WT", "A-ALERTS"),
    )
    assert stale["text"] == original[0]["text"]
    assert "words" not in missing
    codes = {item["reason_code"] for item in gate["items"]}
    assert "stale_word_timings" in codes
    assert "missing_word_timestamps" in codes
    stale_item = next(item for item in gate["items"] if item["reason_code"] == "stale_word_timings")
    assert stale_item["evidence"]["display_tokens"][:3] == ["carnavalito", "para", "cantar"]
    assert "bongo" in stale_item["evidence"]["word_tokens"]
    assert stale_item["recommended_action"] == "re-align line"
    assert gate["song_state"] == "REVIEW"
    assert gate["mutates_output"] is False
    assert all(item["incremental_cost_usd"] == 0.0 for item in gate["items"])


def test_version_regression_alerts_and_does_not_block_the_save():
    previous = [_segment(10, 14, "sensación de vida motivación")]
    current = [_segment(10, 14, "otra frase distinta ahora")]
    before = [dict(previous[0]), dict(current[0])]
    job = SimpleNamespace(
        job_id="job-reg", tenant_id="tenant", user_id=3,
        status="transcribed_pending", segments_json=current,
        input_audio_sha256="cd" * 32,
        transcription_quality={
            "decision": "review_required",
            "reference_hypothesis": {
                "reference_text": "sensación de vida motivación",
            },
        },
    )

    class DB:
        def __init__(self):
            self.events = []

        def add(self, obj):
            self.events.append(obj)

    db = DB()
    stored = observe_editor_checkpoint(
        db, job, document=None, reason="restore",
        previous_segments=previous, segments=current, revision=4,
    )
    assert stored is True
    assert previous[0] == before[0]
    assert current[0] == before[1]
    assert job.status == "transcribed_pending"
    assert job.segments_json == current
    assert job.transcription_quality["decision"] == "review_required"
    gate = job.transcription_quality["quality_gate"]
    assert gate["song_state"] == "REVIEW"
    assert any(item["reason_code"] == "valid_text_regressed" for item in gate["items"])
    assert any(item["evidence"].get("checkpoint") == "restore" for item in gate["items"])
    again = observe_editor_checkpoint(
        db, job, document=None, reason="restore",
        previous_segments=previous, segments=current, revision=4,
    )
    assert again is False
    assert len(db.events) == 1
    serialized = str(db.events[0].properties)
    assert "sensación" not in serialized
    assert "motivacion" not in serialized
    assert "vida" not in serialized


def test_vocalization_repetition_and_reference_are_alerts_only():
    reference = "\n".join([
        "uh-oh uh-oh",
        "cae la lluvia sobre el pueblo",
        "vamos todos a cantar",
        "vamos todos a cantar",
    ])
    segments = [
        _segment(1, 4, "cae la lluvia sobre el pueblo", words=_words("cae la lluvia sobre el pueblo", 1)),
        _segment(20, 24, "vamos todos a cantar", words=_words("vamos todos a cantar", 20)),
    ]
    asr = _words("cae la lluvia sobre el pueblo vamos todos a cantar")
    gate = quality_gate_a.build_gate_a(
        identity=IDENTITY, segments=segments, reference_text=reference,
        asr_words=asr, metrics={
            "audio_coverage": 1.0, "uncovered_seconds": 0, "text_mismatches": 0,
            "voiced_gap_s": 9.5, "voiced_gaps": 1, "voiced_gaps_measured": True,
            "evidence_status": "available",
        },
        evidence_evaluation={"state": "AVAILABLE", "voiced_gaps_measured": True},
        detectors=("A-VOC", "A-REP", "A-REF", "A-ALERTS"),
    )
    codes = {item["reason_code"] for item in gate["items"]}
    assert "omitted_reference_vocalization" in codes
    assert "missing_repetition" in codes
    assert "voiced_singing_gap" in codes
    vocal = next(item for item in gate["items"] if item["reason_code"] == "omitted_reference_vocalization")
    assert vocal["evidence"]["invents_text"] is False
    assert vocal["evidence"]["auto_insert"] is False
    assert vocal["recommended_action"] == "listen"
    assert segments[0]["text"] == "cae la lluvia sobre el pueblo"
    repetition = next(item for item in gate["items"] if item["reason_code"] == "missing_repetition")
    assert repetition["evidence"]["reference_count"] == 2
    assert repetition["evidence"]["output_count"] == 1


def test_reference_version_mismatch_warns_without_replacing_text():
    reference = "del viejo rock and roll en la noche larga de verano"
    segments = [_segment(0, 8, "hola mundo esta es una toma distinta del master")]
    asr = _words("hola mundo esta es una toma distinta del master")
    before = segments[0]["text"]
    gate = quality_gate_a.build_gate_a(
        identity=IDENTITY, segments=segments, reference_text=reference,
        asr_words=asr, metrics={
            "audio_coverage": 1, "uncovered_seconds": 0,
            "text_mismatches": 0, "voiced_gap_s": 0,
            "evidence_status": "available", "voiced_gaps_measured": False,
        },
        evidence_evaluation={"state": "AVAILABLE", "voiced_gaps_measured": False},
        detectors=("A-REF",),
    )
    codes = {item["reason_code"] for item in gate["items"]}
    assert "reference_audio_version_mismatch" in codes
    assert "missing_reference_phrase" in codes
    mismatch = next(item for item in gate["items"] if item["reason_code"] == "reference_audio_version_mismatch")
    assert mismatch["state"] == "WARN"
    assert mismatch["evidence"]["auto_apply"] is False
    assert segments[0]["text"] == before
    assert gate["song_state"] == "REVIEW"


def test_alert_consolidation_keeps_a_top_n_with_timestamps():
    records = []
    for index in range(8):
        records.append({
            "kind": "lyric_review_item",
            "reason": f"signal-{index}",
            "start_s": 100 - index,
            "end_s": 102 - index,
            "payload": {"required": index == 7, "item_id": f"id-{index}"},
            "evidence": {"note": index},
        })
    packed = review_signals.consolidate_alerts(records, limit=5)
    assert packed["schema"] == "genly.quality_gate.v1"
    assert packed["alert_count"] == 8
    assert len(packed["alerts"]) == 5
    assert packed["suppressed_count"] == 3
    assert packed["alerts"][0]["reason"] == "signal-7"
    assert packed["alerts"][0]["start_s"] == 93
    assert packed["alerts"][0]["evidence"]["note"] == 7


def test_gate_ledger_strips_lyric_text():
    gate = quality_gate_a.build_gate_a(
        identity=IDENTITY,
        segments=[_segment(131.36, 135.8, "carnavalito para cantar")],
        previous_segments=[_segment(131.36, 135.8, "ayes de un yaravi profundo")],
        reference_text="ayes de un yaravi profundo",
        asr_words=_words("ayes de un yaravi profundo"),
        save_reason="autosave",
        metrics={"evidence_status": "not_evaluated", "evidence_reason": "asr_words_unavailable"},
        detectors=("A-REG", "A-WT"),
    )
    event = build_quality_gate_event(
        SimpleNamespace(job_id="5d2e03f29a97", tenant_id="t", user_id=1), gate,
    )
    blob = str(event["properties"])
    assert "yaravi" not in blob
    assert "carnavalito" not in blob
    assert "cantar" not in blob
    assert event["properties"]["song_state"] in schema.STATES
    assert event["properties"]["incremental_cost_usd"] == 0.0
    assert event["properties"]["mutates_output"] is False


def test_split_display_cards_do_not_look_like_a_missing_reference_line():
    reference = "cae la lluvia sobre el pueblo"
    segments = [
        _segment(1, 2, "cae la lluvia"),
        _segment(2, 4, "sobre el pueblo"),
    ]
    gate = quality_gate_a.build_gate_a(
        identity=IDENTITY, segments=segments, reference_text=reference,
        asr_words=_words("cae la lluvia sobre el pueblo"),
        metrics={
            "audio_coverage": 1, "uncovered_seconds": 0,
            "text_mismatches": 0, "voiced_gap_s": 0,
            "evidence_status": "available", "voiced_gaps_measured": False,
        },
        evidence_evaluation={"state": "AVAILABLE", "voiced_gaps_measured": False},
        detectors=("A-REF", "A-REP"),
    )
    codes = {item["reason_code"] for item in gate["items"]}
    assert "missing_reference_phrase" not in codes
    assert "reference_phrases_present" in codes
    assert segments[0]["text"] == "cae la lluvia"


def test_matching_words_without_timestamps_are_not_a_pass():
    segment = _segment(1, 3, "hola mundo", words=[{"word": "hola"}, {"word": "mundo"}])
    gate = quality_gate_a.build_gate_a(
        identity=IDENTITY, segments=[segment], detectors=("A-WT",),
    )
    item = gate["items"][0]
    assert item["reason_code"] == "word_timestamps_invalid"
    assert item["state"] == "REVIEW"
    assert segment["text"] == "hola mundo"
    assert "start" not in segment["words"][0]


def test_editor_shadow_keeps_a_signed_delivery_fingerprint():
    from delivery_qc_runtime import delivery_qc_source_fingerprint

    job = SimpleNamespace(
        job_id="job-qc", tenant_id="tenant", user_id=1,
        status="done", segments_json=[{"start": 0, "end": 1, "text": "hola mundo"}],
        transcription_quality={"decision": "review_required"},
        delivery_qc={"status": "COMPLETE"},
        audio_revision=0, input_audio_sha256=None, umg_spec=None,
        filename="a.wav", workload_class="interactive",
    )
    job.delivery_qc["source_fingerprint"] = delivery_qc_source_fingerprint(job)
    signed = job.delivery_qc["source_fingerprint"]
    before = dict(job.transcription_quality)

    class DB:
        def __init__(self):
            self.events = []

        def add(self, obj):
            self.events.append(obj)

    stored = observe_editor_checkpoint(
        DB(), job, document=None, reason="autosave",
        previous_segments=[{"start": 0, "end": 1, "text": "hola mundo listo ya"}],
        segments=[{"start": 0, "end": 1, "text": "hola mundo"}],
        revision=2,
    )
    assert stored is True
    assert job.transcription_quality == before
    assert "quality_gate" not in job.transcription_quality
    assert delivery_qc_source_fingerprint(job) == signed
    assert job.status == "done"


def test_killed_detector_is_omitted_and_song_is_not_a_pass(monkeypatch):
    monkeypatch.setenv("QUALITY_GATE_A_WT", "off")
    gate = quality_gate_a.build_gate_a(
        identity=IDENTITY, segments=[_segment(1, 2, "sin tiempos por palabra")],
        detectors=("A-WT",),
    )
    assert gate["items"] == []
    assert gate["song_state"] == "NOT_EVALUATED"
