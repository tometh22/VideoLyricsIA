"""Official-lyrics enforce and the sensitive-background detector.

Synthetic jobs only. The vision provider is injected, so nothing calls Gemini.
"""
from types import SimpleNamespace
from pathlib import Path

import pytest

import quality_gate_background as background
import quality_gate_lyrics as lyrics
import quality_rollout


PHRASE = "la misma mujer de siempre"
CHORUS = "vuelve el marinero bengali"


class _Ledger:
    def __init__(self):
        self.rows = []

    def add(self, row):
        self.rows.append(row)


def _job(**overrides):
    quality = {
        "reference_hypothesis": {
            "reference_text": f"{PHRASE}\n{CHORUS}\n{CHORUS}\n",
        },
    }
    base = dict(
        job_id="cr511misma",
        tenant_id="tenant-1",
        song_title="La Misma Mujer",
        artist="Artista",
        segments_revision=4,
        segments_json=[
            {"start": 12.0, "end": 16.0, "text": "una linea que no es la oficial"},
            {"start": 65.0, "end": 70.0, "text": CHORUS},
        ],
        transcription_quality=quality,
        input_audio_sha256=None,
        bg_r2_key_cached="",
        render_params={},
        status="done",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _staging(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.delenv("QUALITY_GATE_LYRICS_MODE", raising=False)
    for name in ("QUALITY_GATE_A_REF", "QUALITY_GATE_A_REP"):
        monkeypatch.delenv(name, raising=False)


def _silence_background(monkeypatch):
    monkeypatch.setenv("QUALITY_GATE_BACKGROUND_MODE", "off")


def test_official_lyrics_default_is_enforce_only_on_staging(monkeypatch):
    for name in quality_rollout._GATE_A_FLAGS.values():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("QUALITY_GATE_LYRICS_MODE", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "staging")
    assert quality_rollout.official_lyrics_default() == "enforce"
    assert quality_rollout.detector_mode("A-REF") == "enforce"
    assert quality_rollout.detector_mode("A-REP") == "enforce"
    assert quality_rollout.detector_enabled("A-REF") is True
    monkeypatch.setenv("ENVIRONMENT", "production")
    assert quality_rollout.detector_mode("A-REF") == "shadow"
    monkeypatch.setenv("ENVIRONMENT", "test")
    assert quality_rollout.detector_mode("A-REP") == "shadow"
    monkeypatch.setenv("QUALITY_GATE_A_REG", "enforce")
    assert quality_rollout.detector_mode("A-REG") == "shadow"
    monkeypatch.setenv("QUALITY_GATE_A_REF", "typo")
    monkeypatch.setenv("ENVIRONMENT", "staging")
    assert quality_rollout.detector_mode("A-REF") == "shadow"


def test_kill_switch_returns_to_shadow_without_a_code_change(monkeypatch):
    _staging(monkeypatch)
    monkeypatch.setenv("QUALITY_GATE_LYRICS_MODE", "shadow")
    assert quality_rollout.detector_mode("A-REF") == "shadow"
    assert quality_rollout.detector_mode("A-REP") == "shadow"
    view = lyrics.publication_view(_job(), scan_background=False)
    assert view["blocked"] is False
    assert view["official_lyrics"]["items"]
    assert "no frena" in view["message"]
    monkeypatch.setenv("QUALITY_GATE_LYRICS_MODE", "off")
    assert quality_rollout.detector_mode("A-REF") == "off"
    assert lyrics.publication_view(_job(), scan_background=False)["blocked"] is False


def test_missing_phrase_and_chorus_block_with_an_actionable_message(monkeypatch):
    _staging(monkeypatch)
    _silence_background(monkeypatch)
    view = lyrics.publication_view(_job(), scan_background=False)
    assert view["blocked"] is True
    assert view["code"] == "official_lyrics_unresolved"
    text = view["message"]
    assert PHRASE in text
    assert "no hay un tiempo" in text or "no está en la letra" in text
    assert CHORUS in text
    assert "1:05" in text
    states = {item["state"] for item in view["official_lyrics"]["items"]}
    assert "PASS" not in states
    assert any(item["reason_code"] == "missing_reference_phrase" for item in view["alerts"])
    assert any(item["reason_code"] == "missing_repetition" for item in view["alerts"])


def test_not_evaluated_and_error_warn_and_do_not_block_or_pass(monkeypatch):
    _staging(monkeypatch)
    _silence_background(monkeypatch)
    empty = _job(segments_json=[], transcription_quality={})
    missing = lyrics.publication_view(empty, scan_background=False)
    assert missing["blocked"] is False
    assert missing["warnings"]
    assert all(item["state"] in {"NOT_EVALUATED", "ERROR"} for item in missing["warnings"])
    assert all(item["state"] != "PASS" for item in missing["warnings"])

    def _boom(job, segments):
        raise RuntimeError("detector down")

    monkeypatch.setattr(lyrics, "_recompute", _boom)
    broken = lyrics.publication_view(_job(transcription_quality={}), scan_background=False)
    assert broken["blocked"] is False
    assert broken["warnings"][0]["state"] == "ERROR"
    assert broken["warnings"][0]["state"] != "PASS"


def test_version_mismatch_blocks_when_enforced(monkeypatch):
    _staging(monkeypatch)
    _silence_background(monkeypatch)

    def _mismatch(job, segments):
        return [{
            "state": "WARN",
            "reason_code": "reference_audio_version_mismatch",
            "category": "reference_version",
            "detector_version": "A-REFVER@1",
            "evidence": {},
            "start_ms": None,
            "end_ms": None,
        }]

    monkeypatch.setattr(lyrics, "_recompute", _mismatch)
    view = lyrics.publication_view(_job(), scan_background=False)
    assert view["blocked"] is True
    assert "no coincide" in view["message"]


def test_override_requires_a_reason_and_is_written_to_the_ledger(monkeypatch):
    _staging(monkeypatch)
    _silence_background(monkeypatch)
    job = _job()
    db = _Ledger()
    user = {"id": 42}
    with pytest.raises(lyrics.OfficialLyricsBlocked) as missing:
        lyrics.enforce_publication(db, job, user, override=True, override_reason="  ", path="publish")
    assert missing.value.status_code == 422
    assert missing.value.detail["code"] == "override_reason_required"
    assert db.rows == []

    with pytest.raises(lyrics.OfficialLyricsBlocked) as blocked:
        lyrics.enforce_publication(db, job, user, override=False, path="approve")
    assert blocked.value.status_code == 409
    assert PHRASE in blocked.value.detail["message"]

    before = lyrics.publication_view(job, scan_background=False)
    decision = lyrics.enforce_publication(
        db, job, user, override=True, override_reason="UMG pidió esta versión", path="publish",
    )
    assert decision["blocked"] is False
    rows = job.transcription_quality["quality_gate_overrides"]
    assert rows[-1]["user_id"] == 42
    assert rows[-1]["reason"] == "UMG pidió esta versión"
    assert rows[-1]["scope"] == "official_lyrics"
    assert rows[-1]["at"]
    assert set(before["blocking_keys"]).issubset(set(rows[-1]["item_keys"]))
    assert db.rows[-1].name == lyrics.OVERRIDE_EVENT
    assert db.rows[-1].user_id == 42
    assert db.rows[-1].properties["reason"] == "UMG pidió esta versión"
    assert PHRASE not in str(db.rows[-1].properties)

    job.transcription_quality = {
        **job.transcription_quality,
        "reference_hypothesis": {"reference_text": "una frase oficial nueva que falta\n"},
    }
    again = lyrics.publication_view(job, scan_background=False)
    assert again["blocked"] is True
    assert "una frase oficial nueva que falta" in again["message"]


def test_each_publication_path_calls_the_guard_and_qc_override_does_not_skip_it():
    root = Path(__file__).resolve().parents[1]
    main = (root / "main.py").read_text()
    approve = main.split("def approve_job(", 1)[1].split("\ndef ", 1)[0]
    publish = main.split("def admin_create_delivery_from_job(", 1)[1].split("\ndef ", 1)[0]
    assert approve.index("admin_override") < approve.index("enforce_publication")
    assert "enforce_publication" in publish
    assert "path=\"publish\"" in publish or "path='publish'" in publish
    campaigns = (root / "art_track_campaigns.py").read_text()
    create = campaigns.split("def create_delivery_batch(", 1)[1].split("\ndef ", 1)[0]
    worker = campaigns.split("def process_delivery_batch(", 1)[1].split("\ndef ", 1)[0]
    assert "split_jobs" in create
    assert "lyrics_gate_override" in create
    assert "worker_block" in worker
    assert "official_lyrics_unresolved" in campaigns
    assert "sensitive_background_unresolved" in campaigns
    gate = (root / "delivery_qc_runtime.py").read_text()
    wrapper = gate.split("def delivery_readiness_gate(", 1)[1].split("\ndef ", 1)[0]
    assert "attach_publication_preview" in wrapper
    preview = lyrics.attach_publication_preview(_job(), {"blocked": False, "can_approve": True, "reason": "ok"})
    assert preview["blocked"] is False
    assert preview["can_approve"] is True
    assert "official_lyrics" in preview
    assert "background_sensitivity" in preview


def test_batch_split_and_worker_honor_the_override(monkeypatch):
    _staging(monkeypatch)
    _silence_background(monkeypatch)
    job = _job()
    db = _Ledger()
    held = lyrics.split_jobs(
        db, [job], {"id": 7}, override=False, reason="",
        background_override=False, background_reason="", job_ids=None, path="batch",
        scan_budget=0,
    )
    assert [entry["job_id"] for entry in held["blocked"]] == [job.job_id]
    assert held["overrides"] == {}

    released = lyrics.split_jobs(
        db, [job], {"id": 7}, override=True, reason="lo pidió el cliente",
        background_override=False, background_reason="", job_ids=None, path="batch",
        scan_budget=0,
    )
    assert released["blocked"] == []
    assert job.job_id in released["overrides"]
    fresh = _job()
    view = lyrics.publication_view(fresh, scan_background=False)
    opened = lyrics.worker_block(fresh, None)
    assert opened["blocked"] is True
    assert opened["code"] == "official_lyrics_unresolved"
    covered = lyrics.worker_block(fresh, {
        "lyrics_gate_override": {"reason": "lo pidió el cliente", "item_keys": view["blocking_keys"]},
    })
    assert covered["blocked"] is False
    fresh.segments_json = [{"start": 1, "end": 2, "text": "otra cosa distinta"}]
    changed = lyrics.publication_view(fresh, scan_background=False)
    assert not set(changed["blocking_keys"]).issubset(set(view["blocking_keys"]))
    still = lyrics.worker_block(fresh, {
        "lyrics_gate_override": {"reason": "lo pidió el cliente", "item_keys": view["blocking_keys"]},
    })
    assert still["blocked"] is True


def test_background_detector_alerts_caches_and_never_passes_on_failure(monkeypatch):
    background.clear_memory_cache()
    monkeypatch.delenv("QUALITY_GATE_BACKGROUND_KILL", raising=False)
    monkeypatch.setenv("QUALITY_GATE_BACKGROUND_MODE", "shadow")
    monkeypatch.setenv("ENVIRONMENT", "production")
    calls = {"n": 0}

    def vision(payload, mime_type="image/jpeg"):
        calls["n"] += 1
        return {"people": True, "weapon": False, "violence": True, "notes": "soldado y sangre"}

    job = _job(bg_r2_key_cached="backgrounds/libre.jpg")
    first = background.scan_job(job, vision=vision, loader=lambda _job: (b"frame-bytes", "image/jpeg"))
    assert first["state"] == "REVIEW"
    assert first["blocked"] is False
    assert first["incremental_cost_usd"] == pytest.approx(0.001)
    assert {item["reason_code"] for item in first["alerts"]} == {
        "sensitive_background_people", "sensitive_background_violence",
    }
    second = background.scan_job(job, vision=vision, loader=lambda _job: (b"frame-bytes", "image/jpeg"))
    assert calls["n"] == 1
    assert second["cached"] is True
    assert second["incremental_cost_usd"] == 0.0
    assert second["paid_on_first_call_usd"] == pytest.approx(0.001)

    def explode(payload, mime_type="image/jpeg"):
        raise TimeoutError("gemini down")

    other = _job(job_id="cr510libre", bg_r2_key_cached="backgrounds/other.jpg")
    failed = background.scan_job(other, vision=explode, loader=lambda _job: (b"other-bytes", "image/jpeg"))
    assert failed["state"] == "ERROR"
    assert failed["state"] != "PASS"
    assert failed["blocked"] is False
    assert failed["incremental_cost_usd"] == 0.0

    incomplete = background.evaluate_image(b"partial", vision=lambda payload, mime_type="image/jpeg": {"people": True})
    assert incomplete["state"] == "REVIEW"
    assert incomplete["state"] != "PASS"
    assert any(item["state"] == "NOT_EVALUATED" for item in incomplete["warnings"])
    blank = background.evaluate_image(b"blank-bytes", vision=lambda payload, mime_type="image/jpeg": {})
    assert blank["state"] == "NOT_EVALUATED"
    assert blank["blocked"] is False
    assert blank["state"] != "PASS"

    monkeypatch.setenv("QUALITY_GATE_BACKGROUND_MODE", "enforce")
    monkeypatch.setenv("QUALITY_GATE_BACKGROUND_KILL", "1")
    killed = background.scan_job(job, vision=vision, loader=lambda _job: (_ for _ in ()).throw(AssertionError("no reload")))
    assert killed["mode"] == "shadow"
    assert killed["state"] == "REVIEW"
    assert killed["blocked"] is False

    monkeypatch.delenv("QUALITY_GATE_BACKGROUND_KILL", raising=False)
    enforced = background.scan_job(job, vision=vision, loader=lambda _job: (_ for _ in ()).throw(AssertionError("cache")))
    assert enforced["blocked"] is True
    with pytest.raises(lyrics.OfficialLyricsBlocked) as exc:
        lyrics.enforce_publication(
            None, job, {"id": 1}, path="publish", scan_background=False,
        )
    assert exc.value.detail["code"] == "sensitive_background_unresolved"
    lyrics.enforce_publication(
        _Ledger(), job, {"id": 9},
        background_override=True, background_override_reason="el cliente eligió esa imagen",
        path="publish", scan_background=False,
    )
    scopes = {row["scope"] for row in job.transcription_quality["quality_gate_overrides"]}
    assert "sensitive_background" in scopes


def test_scan_metadata_does_not_change_the_qc_fingerprint():
    from delivery_qc_runtime import delivery_qc_source_fingerprint

    job = _job()
    before = delivery_qc_source_fingerprint(job)
    quality = dict(job.transcription_quality)
    quality["background_sensitivity_cache"] = {"ab" * 32: {"state": "PASS"}}
    quality["quality_gate_background"] = {"state": "REVIEW"}
    quality["quality_gate_overrides"] = [{"reason": "el cliente lo pidió", "scope": "official_lyrics"}]
    job.transcription_quality = quality
    assert delivery_qc_source_fingerprint(job) == before


def test_background_override_is_not_limited_to_the_lyrics_selection(monkeypatch):
    _staging(monkeypatch)
    monkeypatch.setenv("QUALITY_GATE_BACKGROUND_MODE", "enforce")
    digest = "cd" * 32
    lyrics_job = _job()
    clean = _job(
        job_id="cr510libre",
        song_title="Libre",
        bg_r2_key_cached="backgrounds/libre.jpg",
        segments_json=[
            {"start": 1.0, "end": 4.0, "text": PHRASE},
            {"start": 10.0, "end": 14.0, "text": CHORUS},
            {"start": 20.0, "end": 24.0, "text": CHORUS},
        ],
    )
    clean.transcription_quality = {
        **clean.transcription_quality,
        "background_sensitivity_cache": {
            "key:backgrounds/libre.jpg": digest,
            digest: {
                "state": "REVIEW",
                "asset_hash": f"sha256:{digest}",
                "alerts": [{
                    "state": "REVIEW",
                    "reason_code": "sensitive_background_violence",
                    "message": "El fondo muestra sangre o violencia.",
                }],
                "incremental_cost_usd": 0.001,
            },
        },
    }
    released = lyrics.split_jobs(
        _Ledger(), [lyrics_job, clean], {"id": 7},
        override=True, reason="la letra ya fue revisada",
        background_override=True, background_reason="el cliente eligió esa imagen",
        job_ids={lyrics_job.job_id}, background_job_ids=None,
        path="batch", scan_budget=0,
    )
    assert released["blocked"] == []
    assert {lyrics_job.job_id, clean.job_id} <= set(released["overrides"])


def test_replay_writes_the_override_again_after_a_rollback(monkeypatch):
    _staging(monkeypatch)
    _silence_background(monkeypatch)
    job = _job()
    first = _Ledger()
    decision = lyrics.enforce_publication(
        first, job, {"id": 42}, override=True, override_reason="UMG pidió esta versión", path="publish",
    )
    fresh = _job()
    second = _Ledger()
    lyrics.replay_overrides(second, fresh, decision["recorded_overrides"])
    assert fresh.transcription_quality["quality_gate_overrides"][-1]["reason"] == "UMG pidió esta versión"
    assert second.rows[-1].name == lyrics.OVERRIDE_EVENT
    assert second.rows[-1].properties["replayed_after_rollback"] is True
    publish = Path(__file__).resolve().parents[1].joinpath("main.py").read_text()
    body = publish.split("def admin_create_delivery_from_job(", 1)[1].split("\ndef ", 1)[0]
    replay_at = body.index("replay_overrides")
    rollback_at = body.rindex("db.rollback()", 0, replay_at)
    assert body.index("preflight_keys") < rollback_at < replay_at


def test_background_without_an_asset_is_not_a_pass(monkeypatch):
    monkeypatch.setenv("QUALITY_GATE_BACKGROUND_MODE", "enforce")
    view = background.preview_job(_job())
    assert view["state"] == "ABSENT"
    assert view["blocked"] is False
    assert view["state"] != "PASS"
