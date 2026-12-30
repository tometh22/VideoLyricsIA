from reference_hypothesis import (
    audio_only_batch_mode,
    build,
    build_from_candidate,
    build_unavailable,
    recover_from_machine_evidence,
    validate_binding,
)
from machine_evidence import build_machine_evidence, finalize_machine_evidence


def test_reference_hypothesis_is_audio_bound_and_memory_completion_forbidden():
    hypothesis = build(
        text="one\n two ",
        provider="gemini-2.5-flash-audio",
        audio_sha256="a" * 64,
        audio_revision=3,
        source_kind="gemini_complete_audio_derived",
        complete_audio_verified=True,
    )
    assert hypothesis["line_count"] == 2
    assert hypothesis["verification"]["memory_completion_prohibited"] is True
    assert validate_binding(
        hypothesis, audio_sha256="a" * 64, audio_revision=3,
    ) == (True, "ok")
    assert validate_binding(
        hypothesis, audio_sha256="b" * 64, audio_revision=3,
    ) == (False, "reference_audio_mismatch")


def test_unavailable_hypothesis_is_valid_only_for_the_exact_audio():
    hypothesis = build_unavailable(
        provider="gemini-2.5-flash-audio",
        audio_sha256="c" * 64,
        audio_revision=4,
    )
    assert hypothesis["availability"] == "unavailable"
    assert hypothesis["reference_text"] == ""
    assert hypothesis["review_status"] == "manual_full_review_required"
    assert validate_binding(
        hypothesis, audio_sha256="c" * 64, audio_revision=4,
    ) == (True, "ok")
    assert validate_binding(
        hypothesis, audio_sha256="c" * 64, audio_revision=5,
    ) == (False, "reference_audio_revision_mismatch")


def test_external_lyrics_are_disabled_only_for_required_batch_ingestion():
    assert audio_only_batch_mode(reference_required=True, workload_class="batch")
    assert not audio_only_batch_mode(
        reference_required=False, workload_class="batch",
    )
    assert not audio_only_batch_mode(
        reference_required=True, workload_class="interactive",
    )


def test_missing_gemini_candidate_continues_as_manual_review_marker():
    hypothesis, manual = build_from_candidate(
        {}, fallback_text="", audio_sha256="d" * 64, audio_revision=2,
    )
    assert manual is True
    assert hypothesis["availability"] == "unavailable"
    assert hypothesis["review_status"] == "manual_full_review_required"


def _recoverable_machine_evidence(*, audio_sha256="e" * 64, audio_revision=2,
                                 view="full_audio_with_reference",
                                 transformation="gemini_cleanup_raw"):
    segments = [{"segment_id": "line-1", "start": 0, "end": 1, "text": "Hola"}]
    quality = {
        "pipeline_release": "release-sha",
        "pipeline_config_fingerprint": "config-sha",
        "reference_attestation": {"text_status": "audio_attested"},
    }
    captured = build_machine_evidence({
        "segments": segments,
        "_recognition_attempt_count": 1,
        "_recognition_hypotheses": [{
            "family": "google/gemini-2.5-flash-audio",
            "kind": "text",
            "events": [{"text": "Hola\nmundo"}],
            "attempt_id": 0,
            "view": view,
            "transformation": transformation,
        }],
    })
    return segments, finalize_machine_evidence(
        captured,
        original_segments=segments,
        quality=quality,
        audio_sha256=audio_sha256,
        audio_revision=audio_revision,
    )


def test_missing_reference_recovers_only_from_valid_audio_bound_machine_evidence():
    segments, evidence = _recoverable_machine_evidence()
    hypothesis, reason = recover_from_machine_evidence(
        evidence,
        original_segments=segments,
        audio_sha256="e" * 64,
        audio_revision=2,
    )
    assert reason == "ok"
    assert hypothesis["reference_text"] == "Hola\nmundo"
    assert hypothesis["source"]["version"]["recovered_from"] == "machine_evidence"
    assert validate_binding(
        hypothesis, audio_sha256="e" * 64, audio_revision=2,
    ) == (True, "ok")


def test_missing_reference_recovery_refuses_tampered_or_wrong_audio_evidence():
    segments, evidence = _recoverable_machine_evidence()
    tampered = dict(evidence)
    tampered["hypotheses_by_family"] = [
        dict(row) for row in evidence["hypotheses_by_family"]
    ]
    tampered["hypotheses_by_family"][0]["events"] = [{"text": "texto alterado"}]
    assert recover_from_machine_evidence(
        tampered,
        original_segments=segments,
        audio_sha256="e" * 64,
        audio_revision=2,
    )[0] is None
    assert recover_from_machine_evidence(
        evidence,
        original_segments=segments,
        audio_sha256="f" * 64,
        audio_revision=2,
    ) == (None, "reference_recovery_audio_mismatch")


def test_audio_only_full_recording_reference_can_be_recovered():
    segments, evidence = _recoverable_machine_evidence(
        view="full_audio_without_reference",
        transformation="gemini_reference_hypothesis_raw",
    )
    hypothesis, reason = recover_from_machine_evidence(
        evidence, original_segments=segments,
        audio_sha256="e" * 64, audio_revision=2,
    )
    assert reason == "ok"
    assert hypothesis["reference_text"] == "Hola\nmundo"
    assert validate_binding(
        hypothesis, audio_sha256="e" * 64, audio_revision=2,
    ) == (True, "ok")


def test_install_copies_identical_audio_and_refuses_another_revision_or_sha():
    from reference_hypothesis import (
        OUTCOME_ALREADY_BOUND,
        OUTCOME_COPIED,
        OUTCOME_UNAVAILABLE,
        install_bound_reference,
    )
    donor = build(
        text="Hola\nmundo",
        provider="gemini-2.5-flash-audio",
        audio_sha256="a" * 64,
        audio_revision=1,
        source_kind="gemini_complete_audio_derived",
        complete_audio_verified=True,
    )
    copied, outcome = install_bound_reference(
        {}, audio_sha256="a" * 64, audio_revision=1, donor=donor,
    )
    assert outcome == OUTCOME_COPIED
    assert copied["reference_hypothesis"]["reference_text"] == "Hola\nmundo"
    assert copied["reference_hypothesis"] is not donor
    foreign, outcome = install_bound_reference(
        {}, audio_sha256="b" * 64, audio_revision=1, donor=donor,
    )
    assert outcome == OUTCOME_UNAVAILABLE
    assert foreign["reference_hypothesis"]["reference_text"] == ""
    assert foreign["reference_hypothesis"]["audio_sha256"] == "b" * 64
    assert foreign["manual_full_review_required"] is True
    other_revision, outcome = install_bound_reference(
        {}, audio_sha256="a" * 64, audio_revision=2, donor=donor,
    )
    assert outcome == OUTCOME_UNAVAILABLE
    assert validate_binding(
        donor, audio_sha256="a" * 64, audio_revision=2,
    ) == (False, "reference_audio_revision_mismatch")
    again, second = install_bound_reference(
        foreign, audio_sha256="b" * 64, audio_revision=1, donor=donor,
    )
    assert second == OUTCOME_ALREADY_BOUND
    assert again["reference_hypothesis"] == foreign["reference_hypothesis"]


def test_generation_does_not_replace_a_foreign_or_approved_reference():
    from reference_hypothesis import reference_generation_may_replace
    foreign = build(
        text="otra",
        provider="gemini-2.5-flash-audio",
        audio_sha256="c" * 64,
        audio_revision=1,
        source_kind="gemini_complete_audio_derived",
        complete_audio_verified=True,
    )
    assert reference_generation_may_replace(
        foreign, audio_sha256="d" * 64, audio_revision=1,
    ) is False
    marker = build_unavailable(audio_sha256="d" * 64, audio_revision=1)
    assert reference_generation_may_replace(
        marker, audio_sha256="d" * 64, audio_revision=1,
    ) is True
    approved = dict(marker)
    approved["review_status"] = "human_line_review_approved"
    assert reference_generation_may_replace(
        approved, audio_sha256="d" * 64, audio_revision=1,
    ) is False


def test_done_campaign_job_without_bound_reference_fails_integrity():
    from types import SimpleNamespace
    from reference_hypothesis import build_unavailable as unavailable
    from reference_hypothesis import done_reference_gap

    bare = SimpleNamespace(
        status="done", workload_class="batch", campaign_id="camp",
        render_params={}, job_id="done-bare",
        input_audio_sha256="a" * 64, audio_revision=1,
        transcription_quality={},
    )
    assert done_reference_gap(bare) == "reference_hypothesis_missing"
    bound = SimpleNamespace(**bare.__dict__)
    bound.transcription_quality = {
        "reference_hypothesis": unavailable(audio_sha256="a" * 64, audio_revision=1),
    }
    assert done_reference_gap(bound) is None
    foreign = SimpleNamespace(**bare.__dict__)
    foreign.transcription_quality = {
        "reference_hypothesis": unavailable(audio_sha256="b" * 64, audio_revision=1),
    }
    assert done_reference_gap(foreign) == "reference_audio_mismatch"
    interactive = SimpleNamespace(
        status="done", workload_class="interactive", campaign_id=None,
        render_params={}, input_audio_sha256="a" * 64, audio_revision=1,
        transcription_quality={},
    )
    assert done_reference_gap(interactive) is None
    art = SimpleNamespace(
        status="done", workload_class="batch", campaign_id="camp",
        render_params={"art_track": True},
        input_audio_sha256="a" * 64, audio_revision=1,
        transcription_quality={},
    )
    assert done_reference_gap(art) is None


def test_reference_generation_job_id_is_stable():
    from reference_generation import reference_rq_job_id
    assert reference_rq_job_id("job", "a" * 64, 3) == reference_rq_job_id("job", "a" * 64, 3)
    assert reference_rq_job_id("job", "a" * 64, 3) != reference_rq_job_id("job", "b" * 64, 3)
