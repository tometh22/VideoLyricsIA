"""Opt out of a lyric look's background grade without dropping the look.

Duotono (and every other look) paints an ffmpeg grade over the whole frame,
letterbox bars included. ``lyric_look_bg_grade: false`` skips that filter.
Typography, variant, motion and the title card stay. A job without the key
renders the grade it always did.
"""
import dataclasses
import uuid

import fx_compositor
import lyric_looks as L
import lyric_look_runtime as RT
import lyric_recipes as R
from database import EditorDocument, EditorVersion, Job
from tests.conftest import auth
from tests.test_edit_metadata import (
    _admin_identity,
    _capture_enqueue_calls,
    _create_pending_review_job,
)
from tests.test_editor_documents import _token_for, _users_and_job

# La Renga, "A La Carga Mi Rock'n Roll", rock, variant 2: palette tóxico,
# Knewave + Rubik Dirt, accent #9EF01A. The green wash is the duotone grade
# of that accent, not a baked layer in the background video.
_ARTIST = "La Renga"
_TITLE = "A La Carga Mi Rock'n Roll"
_SEED = R.seed_key_for(_ARTIST, _TITLE)
_ROCK_V2 = {
    "lyric_genre": "rock",
    "lyric_variant": 2,
    "lyric_variant_sig": ["keep-me"],
}
_LINES = [{"start": 0.0, "end": 2.4, "text": "a la carga mi rock and roll"}]


def _opts(extra=None, *, look="duotono"):
    params = dict(_ROCK_V2)
    if extra:
        params.update(extra)
    opts, update = RT.prepare_opts(
        job_id="15c5a575f577", lyric_look=look, artist=_ARTIST, song_title=_TITLE,
        render_params=params, detect_genre=False,
    )
    return opts, update


def _pair(extra=None):
    on, _ = _opts(extra)
    off, _ = _opts({**(extra or {}), RT.BG_GRADE_KEY: False})
    graded = RT.resolve_for_render("duotono", on)
    bare = RT.resolve_for_render("duotono", off)
    return graded, bare


def test_default_duotono_grade_is_unchanged():
    original, update = RT.prepare_opts(
        job_id="j", lyric_look="duotono", artist=_ARTIST, song_title=_TITLE,
        render_params={}, detect_genre=False,
    )
    explicit, _ = RT.prepare_opts(
        job_id="j", lyric_look="duotono", artist=_ARTIST, song_title=_TITLE,
        render_params={RT.BG_GRADE_KEY: True}, detect_genre=False,
    )
    assert RT.BG_GRADE_KEY not in update
    assert original["bg_grade"] is True and explicit["bg_grade"] is True
    designed = RT.resolve_for_render("duotono", original)
    assert designed == L.LOOKS["duotono"]
    assert designed.grade.startswith("hue=s=0")
    assert RT.resolve_for_render("duotono", explicit) == designed
    # A missing opts key (variant prep failed) also keeps the grade.
    assert RT.resolve_for_render("duotono", {}) == L.LOOKS["duotono"]


def test_toxico_variant_drops_only_the_duotone_grade():
    graded, bare = _pair()
    recipe = R.recipe_for("duotono", "rock", _SEED, 2)
    assert recipe.palette == "toxico"
    assert recipe.fonts == ("knewave", "rubik-dirt")
    assert recipe.colors[2] == "#9EF01A"
    expected = R._duotone_grade("#EEF6E0", "#9EF01A")
    assert graded.grade == expected
    assert graded.grade.startswith("hue=s=0")
    # Black (the letterbox) is remapped onto the accent shadow. That is the
    # green wash. An empty grade leaves those pixels alone.
    assert "0/0.33" in graded.grade
    assert bare.grade == ""
    assert bare == dataclasses.replace(graded, grade="")
    assert bare.font_file == "Knewave-Regular.ttf"
    assert bare.key_font == "RubikDirt-Regular.ttf"
    assert bare.effect == graded.effect == "embers"
    assert bare.motion == "boil" and bare.layout == "line"
    assert L.title_faces(bare) == L.title_faces(graded)
    assert L.title_faces(bare) == ("RubikDirt-Regular.ttf", "Knewave-Regular.ttf")

    import ass_render
    title = ass_render.title_card_lines(
        _ARTIST, _TITLE, 4.0, width=1920, height=1080, text_scale=1.0,
        lyric_font_family="Knewave", artist_font_family="Rubik Dirt",
    )
    ass_on = L.build_look_ass(
        _LINES, graded, width=1920, height=1080, duration=8.0, title_lines=title,
    )
    ass_off = L.build_look_ass(
        _LINES, bare, width=1920, height=1080, duration=8.0, title_lines=title,
    )
    assert ass_on == ass_off
    assert "Knewave" in ass_off and "Rubik Dirt" in ass_off


def test_opt_out_skips_the_ffmpeg_grade_and_keeps_the_effect(monkeypatch):
    graded, bare = _pair()
    monkeypatch.setattr(
        fx_compositor, "effect_path",
        lambda name: "/tmp/embers.mp4" if name == "embers" else None,
    )
    natural, complex_filter, extra = fx_compositor.build_video_filter(
        ass_basename="lyrics.ass", font_dir="/fonts", width=1920, height=1080,
        effect=bare.effect, style="oscuro", grade_override=bare.grade,
    )
    assert complex_filter and extra
    assert "hue=s=0" not in natural
    assert graded.grade not in natural
    # Embers keeps its own gain curve. The duotone is the grade step that
    # used to sit between the blend and the pixel format.
    assert "[bl]format=yuv420p" in natural
    # The look's grade replaces the palette grade. Skipping it must not
    # fall back to style=oscuro, or the beach would still be recolored.
    assert "saturation=1.10" not in natural
    tinted, _, _ = fx_compositor.build_video_filter(
        ass_basename="lyrics.ass", font_dir="/fonts", width=1920, height=1080,
        effect="", style="oscuro", grade_override=graded.grade,
    )
    assert tinted.startswith(graded.grade + ",subtitles=")


def test_other_looks_keep_their_grade_unless_the_job_opts_out():
    opts, _ = RT.prepare_opts(
        job_id="j", lyric_look="cine", artist="A", song_title="B",
        render_params={"lyric_variant": 0}, detect_genre=False,
    )
    assert RT.resolve_for_render("cine", opts).grade == L.LOOKS["cine"].grade
    opts["bg_grade"] = False
    bare = RT.resolve_for_render("cine", opts)
    assert bare.grade == ""
    assert bare == dataclasses.replace(L.LOOKS["cine"], grade="")


def test_legacy_job_can_opt_out_without_restyling(monkeypatch):
    monkeypatch.setattr(RT, "sibling_signatures", lambda *a: set())
    opts, _ = RT.prepare_opts(
        job_id="j", lyric_look="duotono", artist=_ARTIST, song_title=_TITLE,
        render_params={"lyric_look_legacy": True, RT.BG_GRADE_KEY: False,
                       "lyric_color": "#19E0BC"},
        detect_genre=False,
    )
    assert opts["legacy"] is True and opts["bg_grade"] is False
    look = RT.resolve_for_render("duotono", opts)
    assert look == dataclasses.replace(L.LOOKS["duotono"], grade="")
    assert RT.primary_override(opts, "#19E0BC") == "#19E0BC"


def test_retry_params_keep_a_stored_opt_out_and_ignore_a_missing_one():
    base = {"lyric_genre": "rock", "lyric_variant": 2}
    assert RT.with_persisted_bg_grade(base, {}) == base
    assert RT.with_persisted_bg_grade(base, None) == base
    carried = RT.with_persisted_bg_grade(base, {RT.BG_GRADE_KEY: False, "font": "anton"})
    assert carried[RT.BG_GRADE_KEY] is False
    assert carried["lyric_variant"] == 2
    assert "font" not in carried
    turned_on = RT.with_persisted_bg_grade(base, {RT.BG_GRADE_KEY: True})
    assert turned_on[RT.BG_GRADE_KEY] is True


def test_edit_persists_the_flag_without_touching_lyrics_or_the_variant(
    client, admin_token, db, monkeypatch,
):
    captured = _capture_enqueue_calls(monkeypatch)
    user_id, tenant_id = _admin_identity(db)
    lines = [{"start": 1.0, "end": 3.5, "text": "a la carga"}]
    job_id = _create_pending_review_job(
        db, tenant_id, user_id,
        artist=_ARTIST, song_title=_TITLE, segments_json=lines,
        segments_revision=147,
        render_params={
            "lyric_look": "duotono", **_ROCK_V2,
            "lyric_font_main": "knewave", "lyric_font_key": "rubik-dirt",
            "lyric_accent_color": "#9EF01A",
            "title_template": "centered",
        },
    )
    res = client.post(
        f"/edit/{job_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"edit_type": "typography", "lyric_look_bg_grade": False},
    )
    assert res.status_code == 202, res.text
    row = db.query(Job).filter(Job.job_id == job_id).one()
    db.refresh(row)
    assert row.render_params["lyric_look_bg_grade"] is False
    assert row.render_params["lyric_look"] == "duotono"
    assert row.render_params["lyric_variant"] == 2
    assert row.render_params["lyric_variant_sig"] == ["keep-me"]
    assert row.render_params["lyric_font_main"] == "knewave"
    assert row.render_params["lyric_accent_color"] == "#9EF01A"
    assert row.render_params["title_template"] == "centered"
    assert row.segments_json == lines
    assert row.segments_revision == 147
    assert captured[0]["edit_type"] == "typography"
    assert captured[0]["edit_params"]["lyric_look_bg_grade"] is False
    assert "segments" not in captured[0]["edit_params"]
    assert "lyric_look" not in captured[0]["edit_params"]

    # A later edit that does not mention the flag must not turn the grade back on.
    row.status = "pending_review"
    db.commit()
    again = client.post(
        f"/edit/{job_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"edit_type": "typography", "font_scale": 1.1},
    )
    assert again.status_code == 202, again.text
    db.refresh(row)
    assert row.render_params["lyric_look_bg_grade"] is False
    assert row.segments_revision == 147

    row.status = "pending_review"
    db.commit()
    restore = client.post(
        f"/edit/{job_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"edit_type": "typography", "lyric_look_bg_grade": True},
    )
    assert restore.status_code == 202, restore.text
    db.refresh(row)
    assert row.render_params["lyric_look_bg_grade"] is True
    assert captured[-1]["edit_params"]["lyric_look_bg_grade"] is True


def test_lyrics_edit_rerenders_the_grade_without_moving_revision(
    client, monkeypatch, db,
):
    import main
    enqueued = []
    monkeypatch.setattr(main, "enqueue_edit", lambda **kwargs: enqueued.append(kwargs) or "noop")
    first, _, _job = _users_and_job("duotono_grade")
    lines = [{"start": 0.0, "end": 2.0, "text": "igual"}]
    job_id = f"ed_{uuid.uuid4().hex[:9]}"
    db.add(Job(
        job_id=job_id, user_id=first.id, tenant_id=first.tenant_id,
        artist=_ARTIST, song_title=_TITLE, filename="test.mp3",
        status="done", delivery_profile="youtube", progress=100,
        bg_r2_key_cached="backgrounds/la-renga/bg_cached.mp4",
        segments_json=lines, segments_revision=147, edit_count=0,
        delivery_qc={"status": "COMPLETE", "schema_version": 1},
        render_params={
            "lyric_look": "duotono", **_ROCK_V2,
            "_rendered_segments_revision": 147,
            "_rendered_at": "2026-01-01T00:00:00+00:00",
        },
    ))
    db.flush()
    db.add(EditorDocument(
        job_id=job_id, tenant_id=first.tenant_id,
        current_segments=lines, original_segments=lines, revision=147,
    ))
    db.add(EditorVersion(
        id=str(uuid.uuid4()), job_id=job_id, tenant_id=first.tenant_id,
        revision=147, segments=lines, reason="manual",
    ))
    db.commit()
    token = _token_for(first)
    response = client.post(
        f"/edit/{job_id}",
        headers=auth(token),
        json={
            "edit_type": "lyrics",
            "base_revision": 147,
            "segments": lines,
            "lyric_look_bg_grade": False,
        },
    )
    assert response.status_code == 202, response.text
    row = db.query(Job).filter(Job.job_id == job_id).one()
    db.refresh(row)
    document = db.query(EditorDocument).filter(EditorDocument.job_id == job_id).one()
    assert row.render_params["lyric_look_bg_grade"] is False
    assert row.render_params["lyric_look"] == "duotono"
    assert row.render_params["lyric_variant"] == 2
    assert row.segments_revision == 147
    assert document.revision == 147
    assert row.segments_json[0]["text"] == "igual"
    assert enqueued[0]["edit_params"]["lyric_look_bg_grade"] is False
    assert enqueued[0]["edit_params"]["segments"][0]["text"] == "igual"


def test_edit_rejects_a_non_boolean_grade_flag(client, admin_token, db):
    user_id, tenant_id = _admin_identity(db)
    job_id = _create_pending_review_job(db, tenant_id, user_id)
    res = client.post(
        f"/edit/{job_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"edit_type": "typography", "lyric_look_bg_grade": "quizas"},
    )
    assert res.status_code == 422
