"""Aesthetic preference profiles for Gate B.

A profile describes what a client, country or campaign prefers. It never
removes a look from the catalogue: a glowing or neon treatment stays
available and, when it is a poor fit, Gate B records a ``WARN``. Functional
defects stay ``REVIEW`` and are not decided here.

Profiles are a registry. Tests and operators can register another one
without editing a look. ``GENLY_QUALITY_GATE_PROFILE`` selects one by id.
"""
from __future__ import annotations

import os
import unicodedata
from dataclasses import dataclass, field


@dataclass(frozen=True)
class AestheticProfile:
    id: str
    # \\blur / look.glow at or above this (px at 1080p) is a strong halo.
    strong_glow: float = 4.0
    penalize_neon: bool = False
    prefer_neutral_colors: bool = False
    # Saturation above this on the primary fill is "not neutral".
    max_primary_saturation: float = 0.65
    prefer_multi_word_context: bool = False
    prefer_clean_sans: bool = False
    # medium / bold is the preferred weight. Heavier or lighter files warn.
    prefer_medium_bold: bool = False
    notes: str = ""
    extra: dict = field(default_factory=dict)


# Clean sans faces Chile has accepted (including the condensed faces used
# on Música Nuestra). Display, script, blackletter and neon tubes are not
# in this set; using one of them is a preference WARN, not a ban.
CLEAN_SANS = frozenset({
    "montserrat", "oswald", "barlow", "barlow condensed", "roboto",
    "poppins", "jost", "outfit", "nunito", "quicksand", "arial",
    "helvetica", "lato", "inter", "source sans",
})

# File-name fragments that sit outside a medium-bold weight.
OFF_WEIGHT = ("extrabold", "extra-bold", "black", "thin", "light", "hairline", "hair")


def _fold(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return text.lower()


PROFILES: dict[str, AestheticProfile] = {
    "umg_argentina": AestheticProfile(
        id="umg_argentina",
        penalize_neon=True,
        prefer_neutral_colors=True,
        prefer_multi_word_context=True,
        notes="UMG Argentina: neutral colour, no strong glow or neon, several words at once.",
    ),
    "umg_chile": AestheticProfile(
        id="umg_chile",
        prefer_clean_sans=True,
        prefer_medium_bold=True,
        notes="UMG Chile: clean sans, medium or bold weight. Reflow is a functional check (B-LB).",
    ),
}


def register_profile(profile: AestheticProfile) -> None:
    PROFILES[profile.id] = profile


def get_profile(profile_id: str | None) -> AestheticProfile | None:
    if not profile_id:
        return None
    return PROFILES.get(str(profile_id).strip())


def resolve_profile(context: dict | None = None) -> AestheticProfile | None:
    """Pick a profile from an explicit id, the env override, or client hints.

    Hints that select a profile: ``profile_id``, ``country``, ``portal``,
    ``tenant_id``, ``campaign_name``, ``campaign_id``. Chile wins over a
    generic Universal tenant. No match returns None (the preference
    detector then reports ``NOT_EVALUATED``, not ``PASS``).
    """
    ctx = context or {}
    explicit = str(ctx.get("profile_id") or "").strip()
    if explicit and explicit in PROFILES:
        return PROFILES[explicit]
    env = os.environ.get("GENLY_QUALITY_GATE_PROFILE", "").strip()
    if env and env in PROFILES:
        return PROFILES[env]
    blob = _fold(" ".join(str(ctx.get(key) or "") for key in (
        "country", "portal", "tenant_id", "campaign_name", "campaign_id",
        "delivery_profile",
    )))
    if "chile" in blob:
        return PROFILES["umg_chile"]
    if "argentina" in blob or "musica nuestra" in blob or "musicanuestra" in blob:
        return PROFILES["umg_argentina"]
    return None


def is_clean_sans(font_name: str) -> bool:
    folded = _fold(font_name).replace("-", " ")
    return any(name in folded for name in CLEAN_SANS)


def weight_outside_medium_bold(font_file: str) -> bool:
    folded = _fold(font_file).replace(" ", "").replace("_", "")
    return any(fragment.replace("-", "") in folded for fragment in OFF_WEIGHT)
