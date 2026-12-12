"""Gate C shadow checks: pixels, kill switch, and no paid OCR by default."""
from __future__ import annotations

import inspect
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from quality_gate_c import (
    STATES,
    GateThresholds,
    aggregate_state,
    make_finding,
    plan_timeline,
    run_gate_c,
    self_test,
)
from quality_gate_c import _context


def _frame(paint, size=(320, 180), background=(24, 24, 28)):
    image = Image.new("RGB", size, background)
    paint(ImageDraw.Draw(image))
    return image


def _line(image, role, t, line_index=0):
    return {"image": image, "role": role, "t": t, "line_index": line_index}


def _visible_line(image):
    return [
        _line(_frame(lambda draw: None), "pre_onset", 0.85),
        _line(image, "onset", 1.0),
        _line(image, "post_onset", 1.15),
        _line(image, "hold", 2.0),
        _line(image, "pre_exit", 2.95),
    ]


def _run(frames, **kwargs):
    return run_gate_c(
        job_id="job",
        segments=[{"start": 1.0, "end": 3.0, "text": "hola"}],
        prepared_frames=frames,
        ocr_callback=kwargs.get("ocr_callback"),
        environ=kwargs.get("environ"),
    )


def test_self_test_fixture_passes_without_media_or_cost():
    report = self_test()
    assert report["ok"] is True
    assert report["incremental_cost_usd"] == 0.0
    assert report["cases"]["visible_on_time"]["state"] == "PASS"


def test_states_are_never_promoted_to_pass():
    assert aggregate_state([]) == "NOT_EVALUATED"
    assert aggregate_state(["PASS", "ERROR"]) == "ERROR"
    assert aggregate_state(["PASS", "NOT_EVALUATED"]) == "NOT_EVALUATED"
    assert aggregate_state(["NOT_EVALUATED", "REVIEW"]) == "REVIEW"
    assert aggregate_state(["WARN", "PASS"]) == "WARN"
    finding = make_finding(
        state="PASS", reason_code="asset_missing", category="visual",
        detector_version="C-VIS@1", start_ms=0, end_ms=1, evidence={},
        ctx=_context(job_id="j", delivery_id=1, asset_hash=None, pipeline_version=None, renderer_version=None),
    )
    assert finding["state"] == "NOT_EVALUATED"
    assert finding["incremental_cost_usd"] == 0.0
    broken = make_finding(
        state="PASS", reason_code="frame_extract_failed", category="visual",
        detector_version="C-VIS@1", start_ms=None, end_ms=None, evidence={},
        ctx=_context(job_id="j", delivery_id=None, asset_hash=None, pipeline_version=None, renderer_version=None),
    )
    assert broken["state"] == "ERROR"


def test_missing_asset_and_empty_timeline_are_not_pass():
    missing = run_gate_c(
        video_path="/tmp/genly-does-not-exist.mp4",
        segments=[{"start": 0.0, "end": 1.0, "text": "hola"}],
        job_id="missing",
    )
    assert missing["state"] == "NOT_EVALUATED"
    assert missing["items"][0]["reason_code"] == "asset_missing"
    assert missing["items"][0]["state"] != "PASS"
    assert missing["blocking"] is False
    assert missing["rerender"] is False
    assert missing["incremental_cost_usd"] == 0.0
    empty = run_gate_c(segments=[], job_id="empty")
    assert empty["state"] == "NOT_EVALUATED"
    assert empty["items"][0]["reason_code"] == "no_timeline"


def test_invalid_segment_is_not_evaluated():
    bundle = run_gate_c(prepared_frames=[], segments=[{"start": "later", "end": 2, "text": "hola"}])
    assert bundle["state"] == "NOT_EVALUATED"
    assert any(item["reason_code"] == "invalid_segment" and item["state"] == "NOT_EVALUATED" for item in bundle["items"])


def test_loader_failure_is_error_not_pass(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"not-a-video")

    def boom(_path, _second):
        raise RuntimeError("ffmpeg failed")

    bundle = run_gate_c(
        video_path=str(video),
        segments=[{"start": 0.0, "end": 1.0, "text": "hola"}],
        frame_loader=boom,
    )
    assert bundle["state"] == "ERROR"
    assert any(item["state"] == "ERROR" for item in bundle["items"])
    assert all(item["state"] != "PASS" for item in bundle["items"] if item["reason_code"] == "frame_extract_failed")
    assert bundle["incremental_cost_usd"] == 0.0


def test_plan_samples_transitions_onsets_fades_and_windows():
    plan = plan_timeline(
        [{
            "start": 1.0, "end": 3.0, "text": "hola mundo",
            "words": [{"start": 1.2, "word": "hola"}, {"start": 1.6, "word": "mundo"}],
            "fade_in": 0.2, "fade_out": 0.3,
        }],
        [{"start": 4.0, "end": 5.0}],
    )
    roles = {sample["role"] for sample in plan["samples"]}
    assert {"pre_onset", "onset", "post_onset", "hold", "pre_exit", "fade_in", "fade_out", "word_onset", "flagged"} <= roles
    assert all(sample["t"] >= 0 for sample in plan["samples"])
    capped = plan_timeline(
        [{"start": 1.0, "end": 3.0, "text": "hola"}],
        thresholds=GateThresholds(max_frames=2),
    )
    assert len(capped["samples"]) == 2
    assert "onset" in {sample["role"] for sample in capped["samples"]}
    assert capped["dropped"] > 0


def test_ocr_fallback_is_never_called_unless_explicitly_enabled():
    speck = _frame(lambda draw: draw.rectangle((156, 86, 164, 94), fill=(255, 255, 255)))
    frames = _visible_line(speck)
    called = []
    quiet = _run(frames, ocr_callback=lambda items: called.append(items), environ={})
    assert called == []
    assert quiet["incremental_cost_usd"] == 0.0
    assert not any(item["reason_code"] == "ocr_fallback_unconfigured" for item in quiet["items"])
    configured = _run(frames, ocr_callback=None, environ={"QUALITY_GATE_C_OCR_FALLBACK": "1"})
    assert any(
        item["reason_code"] == "ocr_fallback_unconfigured" and item["state"] == "NOT_EVALUATED"
        for item in configured["items"]
    )
    assert configured["incremental_cost_usd"] == 0.0
    called.clear()
    _run(frames, ocr_callback=lambda items: called.append(list(items)) or [], environ={"QUALITY_GATE_C_OCR_FALLBACK": "1"})
    assert called and called[0][0]["reason_code"] == "deterministic_inconclusive"


def test_module_does_not_import_render_or_paid_clients():
    source = Path(run_gate_c.__code__.co_filename).read_text(encoding="utf-8")
    for banned in ("import pipeline", "import ass_render", "import lyric_looks", "import transcription_worker", "google.genai", "import delivery_ocr"):
        assert banned not in source


def test_extract_frame_reads_an_existing_file_without_rendering(tmp_path):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not installed")
    video = tmp_path / "solid.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1", str(video)],
        check=True,
    )
    from quality_gate_c import load_extract_frame
    dest = tmp_path / "frame.png"
    load_extract_frame()(str(video), 0.2, str(dest))
    assert dest.stat().st_size > 32
    bundle = run_gate_c(
        video_path=str(video),
        segments=[{"start": 0.2, "end": 0.8, "text": "hola"}],
        job_id="decoded",
    )
    assert bundle["state"] != "ERROR"
    assert bundle["incremental_cost_usd"] == 0.0
    assert bundle["rerender"] is False
    assert bundle["blocking"] is False


def test_shadow_attach_is_off_until_enabled_and_preserves_approval(monkeypatch, tmp_path):
    from delivery_qc_runtime import _attach_quality_gate_shadow, run_delivery_qc_for_job

    monkeypatch.delenv("QUALITY_GATE_C_ENABLED", raising=False)
    monkeypatch.delenv("QUALITY_GATE_C_KILL", raising=False)
    approval = {"blocked": True, "reason": "open_fail", "can_approve": False}
    report = {"approval": approval, "decision": "BLOCK", "issues": [{"code": "MEDIA"}], "artifact_sha256": "abc"}
    job = SimpleNamespace(job_id="job-1", transcription_quality={"pipeline_release": "rev", "unsafe_windows": []})
    _attach_quality_gate_shadow(report, job=job, video_path=str(tmp_path / "missing.mp4"), segments=[{"start": 0, "end": 1, "text": "hola"}])
    assert "quality_gate" not in report
    assert report["approval"] is approval

    monkeypatch.setenv("QUALITY_GATE_C_ENABLED", "shadow")
    monkeypatch.setenv("QUALITY_GATE_C_KILL", "1")
    _attach_quality_gate_shadow(report, job=job, video_path=str(tmp_path / "missing.mp4"), segments=[])
    assert "quality_gate" not in report

    monkeypatch.delenv("QUALITY_GATE_C_KILL")
    _attach_quality_gate_shadow(report, job=job, video_path=str(tmp_path / "missing.mp4"), segments=[{"start": 0, "end": 1, "text": "hola"}])
    assert report["approval"] == approval
    assert report["decision"] == "BLOCK"
    assert report["issues"] == [{"code": "MEDIA"}]
    assert report["quality_gate"]["state"] == "NOT_EVALUATED"
    assert report["quality_gate"]["blocking"] is False
    assert report["quality_gate"]["incremental_cost_usd"] == 0.0
    assert report["quality_gate"]["items"][0]["state"] == "NOT_EVALUATED"

    def explode(**_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("quality_gate_c.run_gate_c", explode)
    _attach_quality_gate_shadow(report, job=job, video_path=str(tmp_path / "missing.mp4"), segments=[])
    assert report["approval"] == approval
    assert report["issues"] == [{"code": "MEDIA"}]
    assert report["quality_gate"]["state"] == "ERROR"
    assert report["quality_gate"]["items"][0]["state"] == "ERROR"

    captured = {}

    def spy(**kwargs):
        captured.update(kwargs)
        return {"schema": "genly.quality_gate.v1", "gate": "C", "state": "REVIEW", "blocking": False,
                "incremental_cost_usd": 0.0, "items": [{"state": "REVIEW", "reason_code": "clipped_or_offscreen_text"}]}

    monkeypatch.setattr("quality_gate_c.run_gate_c", spy)
    _attach_quality_gate_shadow(report, job=job, video_path=str(video := tmp_path / "x.mp4"), segments=[])
    assert captured["ocr_callback"] is None
    assert "run_delivery_qc_for_job" in inspect.getsource(run_delivery_qc_for_job)
    assert "_attach_quality_gate_shadow" in inspect.getsource(run_delivery_qc_for_job)
    assert video.name == "x.mp4"


def test_states_constant_matches_schema():
    assert STATES == ("PASS", "WARN", "REVIEW", "NOT_EVALUATED", "ERROR")


def test_a_line_with_no_frames_is_not_a_visual_pass():
    from quality_gate_c import evaluate_observations, plan_timeline

    lines = plan_timeline([
        {"start": 1.0, "end": 3.0, "text": "uno"},
        {"start": 3.0, "end": 5.0, "text": "dos"},
    ])["lines"]
    findings = evaluate_observations([], lines, ctx=_context(
        job_id="cap", delivery_id=None, asset_hash=None,
        pipeline_version=None, renderer_version=None,
    ))
    assert findings
    assert all(item["reason_code"] != "visual_pass" for item in findings)
    unsampled = [item for item in findings if item["reason_code"] == "visual_not_sampled"]
    assert len(unsampled) == 2
    assert all(item["state"] == "NOT_EVALUATED" for item in unsampled)
    assert aggregate_state(item["state"] for item in findings) == "NOT_EVALUATED"


def test_previous_line_ink_is_not_an_early_appearance():
    text = _frame(lambda draw: draw.rectangle((80, 76, 240, 112), fill=(245, 245, 245)))
    blank = _frame(lambda draw: None)

    def probes(line_index, start, pre_image):
        return [
            _line(pre_image, "pre_onset", round(start - 0.15, 3), line_index),
            _line(text, "onset", start, line_index),
            _line(text, "post_onset", round(start + 0.15, 3), line_index),
            _line(text, "hold", start + 1.0, line_index),
            _line(text, "pre_exit", start + 1.9, line_index),
        ]

    bundle = run_gate_c(
        job_id="back-to-back",
        segments=[
            {"start": 1.0, "end": 3.0, "text": "uno"},
            {"start": 3.0, "end": 5.0, "text": "dos"},
        ],
        prepared_frames=probes(0, 1.0, blank) + probes(1, 3.0, text),
    )
    assert not any(item["reason_code"] == "appearance_early" for item in bundle["items"])
    second = [
        item for item in bundle["items"]
        if item["category"] == "timing" and item["evidence"].get("line_index") == 1
    ]
    assert any(item["reason_code"] == "timing_pass" for item in second)
    assert second[0]["evidence"]["pre_onset_ignored"] == "other_line_active"
    # A line with no neighbour still treats ink before its start as early.
    early = _run([
        _line(text, "pre_onset", 0.85),
        _line(text, "onset", 1.0),
        _line(text, "post_onset", 1.15),
        _line(text, "hold", 2.0),
        _line(text, "pre_exit", 2.95),
    ])
    assert any(item["reason_code"] == "appearance_early" for item in early["items"])
