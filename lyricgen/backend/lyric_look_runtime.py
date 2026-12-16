"""Render-time resolution of a job's lyric look (genre + variant + overrides).

Keeps pipeline.py thin: the pipeline builds `opts` once per job with
`prepare_opts`, persists what it decided (detected genre, concrete variant,
signature) and hands `opts` to every render (master, short, edit). Each render
calls `resolve_for_render`, which is pure given `opts` (+ the background
brightness, which only tunes the grade).

opts keys: genre, genre_detected, variant, seed_key, font_main, font_key, ink,
alt, accent, legacy, bg_grade.

``bg_grade`` is False only when the job's ``lyric_look_bg_grade`` is False.
That skips the look's ffmpeg grade (Duotono's two-ink tint, and any other
look's color grade) and leaves the typography, layout and title card alone.
Missing or True keeps the grade exactly as before.

A job rendered before variants existed carries ``lyric_look_legacy`` (set by
the edit pipeline on its first edit): it keeps rendering the look exactly as
designed — variant 0, no genre, the text colour applied the old way — until
the operator explicitly picks a genre/variant/font/colour for it.
"""
from __future__ import annotations

import dataclasses
import logging
import subprocess

import lyric_looks as L
import lyric_recipes as R

logger = logging.getLogger("genly.lyric_look_runtime")

OPT_FIELDS = ("lyric_genre", "lyric_variant", "lyric_font_main", "lyric_font_key",
              "lyric_alt_color", "lyric_accent_color")


def normalize_variant(value) -> int | None:
    """int ≥ 0, or None for "automatic"."""
    if value is None or str(value).strip() == "":
        return None
    try:
        v = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return v if 0 <= v <= 9999 else None


# render_params key. False skips the look's background grade; anything else
# (missing, True) keeps today's tint. Not a clean_fields() value: False must
# survive, and an empty string is not a second spelling of "off".
BG_GRADE_KEY = "lyric_look_bg_grade"


def bg_grade_on(value) -> bool:
    """The look's background color grade stays on unless the job opts out.

    Only a stored False turns it off. None, True and a missing key render the
    grade the look was designed with, so jobs that predate the option are
    unchanged.
    """
    return value is not False


def with_persisted_bg_grade(params: dict, persisted: dict | None) -> dict:
    """Copy a stored grade opt-out onto the params ``prepare_opts`` will see.

    A retry rebuilds those params from pipeline kwargs and would otherwise
    drop a flag that lives only on the job row. An absent key is not copied,
    so the default stays "apply the grade".
    """
    out = dict(params)
    if isinstance(persisted, dict) and BG_GRADE_KEY in persisted:
        out[BG_GRADE_KEY] = persisted[BG_GRADE_KEY]
    return out


def clean_fields(**kw) -> dict:
    """Validated lyric-variant fields; empty/unknown values dropped."""
    out = {}
    g = R.normalize_genre(kw.get("lyric_genre"))
    if g:
        out["lyric_genre"] = g
    v = normalize_variant(kw.get("lyric_variant"))
    if v is not None:
        out["lyric_variant"] = v
    for k in ("lyric_font_main", "lyric_font_key"):
        f = str(kw.get(k) or "").strip()
        if f in R.FONTS:
            out[k] = f
    for k in ("lyric_alt_color", "lyric_accent_color"):
        c = R._hex_or_empty(kw.get(k))
        if c:
            out[k] = c
    return out


def sibling_signatures(job_id: str, lyric_look: str) -> set:
    """Recipe signatures already used by sibling songs with the same look:
    same campaign, else same artist in the same tenant (recent 300)."""
    try:
        from database import SessionLocal, Job
        db = SessionLocal()
        try:
            me = db.query(Job).filter(Job.job_id == job_id).first()
            if me is None:
                return set()
            q = db.query(Job.render_params).filter(Job.job_id != job_id,
                                                   Job.tenant_id == me.tenant_id)
            if getattr(me, "campaign_id", None):
                q = q.filter(Job.campaign_id == me.campaign_id)
            else:
                q = q.filter(Job.artist == me.artist)
            sigs = set()
            for (rp,) in q.order_by(Job.created_at.desc()).limit(300):
                rp = rp or {}
                if rp.get("lyric_look") == lyric_look and rp.get("lyric_variant_sig"):
                    sigs.add(tuple(tuple(x) if isinstance(x, list) else x
                                   for x in rp["lyric_variant_sig"]))
            return sigs
        finally:
            db.close()
    except Exception as exc:  # pragma: no cover - best effort
        logger.info("[LOOK] sibling lookup failed for %s: %s", job_id, exc)
        return set()


def _sig_json(sig: tuple) -> list:
    return [list(x) if isinstance(x, tuple) else x for x in sig]


def _sig_is_original(sig) -> bool:
    """Whether a persisted ``lyric_variant_sig`` is the look's original design
    (Recipe.signature = (look, fonts, palette); the original's palette is
    "original")."""
    try:
        return str(list(sig)[2]) == "original"
    except (TypeError, IndexError):
        return False


def wants_original(*, operator_genre="", variant=None, persisted_sig=None) -> bool:
    """The default of a look is its ORIGINAL design.

    An operator who picks a look and leaves genre AND variant on "automatic"
    (or asks for variant 0 without a genre) gets the look exactly as designed:
    variant 0 in the look's native family (lyric_recipes.NATIVE), never a
    recipe drawn from the detected genre's pools — those mixed in cheap
    overlays (shapes / prism) and off-brand fonts (incident 11-nov-2026). The
    detected genre still drives "Otra variante" (variant ≥ 1).

    ``persisted_sig`` is the signature already rendered for THIS variant: a
    job that rendered a non-original recipe for variant 0 before this rule
    keeps it, so a retry or an edit never restyles a delivered video.
    """
    if R.normalize_genre(operator_genre):
        return False
    if normalize_variant(variant) not in (None, 0):
        return False
    if persisted_sig:
        return _sig_is_original(persisted_sig)
    return True


def prepare_opts(*, job_id: str, lyric_look: str, artist: str = "", song_title: str = "",
                 lyrics_text: str = "", render_params: dict | None = None,
                 detect_genre: bool = True) -> tuple[dict, dict]:
    """(opts, render_params_update) for a job about to render with a look.

    - automatic genre + automatic (or 0) variant = the look's original design
      (`wants_original`): variant 0, no genre.
    - otherwise: operator genre wins; else a previously detected one; else
      detect now. Operator variant wins; else a previously chosen one; else
      choose the first variant not used by sibling songs.
    """
    rp = dict(render_params or {})
    if not L.get_look(lyric_look):
        return {}, {}
    if rp.get("lyric_look_legacy"):
        seed_key = R.seed_key_for(artist, song_title) if (artist or song_title) else job_id
        rec = R.recipe_for(lyric_look, "", seed_key, 0)
        return ({"genre": "", "variant": 0, "seed_key": seed_key, "legacy": True,
                 "font_main": "", "font_key": "", "ink": "", "alt": "", "accent": "",
                 "bg_grade": bg_grade_on(rp.get(BG_GRADE_KEY, True))},
                {"lyric_look_legacy": True, "lyric_variant": 0,
                 "lyric_variant_sig": _sig_json(rec.signature)})
    genre = R.normalize_genre(rp.get("lyric_genre"))
    detected = R.normalize_genre(rp.get("lyric_genre_detected"))
    update = {}
    if not genre and not detected and detect_genre:
        try:
            import genre_detect
            detected, src = genre_detect.detect(artist, song_title, lyrics_text, job_id=job_id)
            if detected:
                update["lyric_genre_detected"] = detected
        except Exception as exc:  # pragma: no cover
            logger.warning("[LOOK] genre detection failed for %s: %s", job_id, exc)
    seed_key = R.seed_key_for(artist, song_title) if (artist or song_title) else job_id
    variant = normalize_variant(rp.get("lyric_variant"))
    if wants_original(operator_genre=genre, variant=variant,
                      persisted_sig=rp.get("lyric_variant_sig")):
        # The detected genre stays persisted (it feeds "Otra variante"), but
        # the default render is the look as designed.
        eff_genre, variant = "", 0
    else:
        eff_genre = genre or detected
    if variant is None:
        variant = R.choose_auto_variant(lyric_look, eff_genre, seed_key,
                                        sibling_signatures(job_id, lyric_look))
    # Always persisted (also when the operator chose it): edits, retries and
    # the preview must find the exact variant this render used.
    update["lyric_variant"] = variant
    rec = R.recipe_for(lyric_look, eff_genre, seed_key, variant)
    update["lyric_variant_sig"] = _sig_json(rec.signature)
    opts = {
        "genre": eff_genre, "variant": variant, "seed_key": seed_key,
        "font_main": rp.get("lyric_font_main") or "", "font_key": rp.get("lyric_font_key") or "",
        "ink": rp.get("lyric_color") or "", "alt": rp.get("lyric_alt_color") or "",
        "accent": rp.get("lyric_accent_color") or "",
        "bg_grade": bg_grade_on(rp.get(BG_GRADE_KEY, True)),
    }
    return opts, update


def bg_luma(path: str | None) -> float | None:
    """Mean brightness (0..1) of one background frame; None on failure."""
    if not path:
        return None
    try:
        out = subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-ss", "1", "-i", path, "-frames:v", "1",
             "-vf", "scale=64:36,format=gray", "-f", "rawvideo", "-"],
            capture_output=True, timeout=30).stdout
        return (sum(out) / (len(out) * 255.0)) if out else None
    except Exception:
        return None


def primary_override(opts: dict | None, lyric_color: str | None) -> str:
    """Text colour build_look_ass paints over the resolved look. With variant
    opts the colour already lives in the resolved look (applying it again
    would undo look-specific rules, e.g. Neón's white tube core); legacy jobs
    and renders whose variant preparation failed keep the old behaviour."""
    if opts and not opts.get("legacy"):
        return ""
    return lyric_color or ""


def resolve_for_render(lyric_look: str, opts: dict | None, *, bg_path: str | None = None):
    """The Look to render (None when there is no look)."""
    if not L.get_look(lyric_look):
        return None
    opts = opts or {}
    look, _info = R.resolve(
        lyric_look, genre=opts.get("genre", ""), variant=opts.get("variant") or 0,
        seed_key=opts.get("seed_key", ""),
        overrides={"font_main": opts.get("font_main", ""), "font_key": opts.get("font_key", ""),
                   "ink": opts.get("ink", ""), "alt": opts.get("alt", ""),
                   "accent": opts.get("accent", "")},
        bg_luma=bg_luma(bg_path))
    # The grade is the only layer this option removes. Fonts, motion, layout
    # and the title card stay on the same Look; an empty grade makes the
    # compositor leave the background (and its black letterbox bars) untinted.
    if look is not None and opts.get("bg_grade") is False:
        look = dataclasses.replace(look, grade="")
    return look


def owns_background(lyric_look: str, opts: dict | None) -> bool:
    look = resolve_for_render(lyric_look, opts)
    return look is not None and look.background in ("flat", "gradient")
