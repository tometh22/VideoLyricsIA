"""Explicit, fail-closed enrollment shared by workers, approval and publication."""
import os


def enabled(name):
    return os.getenv(name, '0').strip().lower() in {'1', 'true', 'yes', 'on'}


def enrolled(job):
    ids = {v.strip() for v in os.getenv('QUALITY_PILOT_JOB_IDS', '').split(',') if v.strip()}
    # Freeze an explicit manifest of at most 30 masters. Campaign membership
    # alone must not silently expand the paid pilot.
    return 0 < len(ids) <= 30 and str(getattr(job, 'job_id', '')) in ids


def full_review(job):
    return enabled('QUALITY_FULL_REVIEW_ENABLED') and enrolled(job)


def review_required(job):
    return enabled('QUALITY_DELIVERY_REVIEW_REQUIRED') and enrolled(job)


def autoapply(job):
    owner = os.getenv('CHANGE_REQUEST_OWNER_ENVIRONMENT', '').strip()
    return (enabled('CHANGE_REQUEST_AUTOAPPLY_ENABLED') and enrolled(job)
            and bool(owner) and owner == os.getenv('ENVIRONMENT', '').strip())


# Gate A records findings and does not rewrite lyrics, timings or renders.
# ``0/off/false/no/kill/disabled`` stops that detector.
# Official-lyrics detectors (A-REF, A-REP) also accept ``enforce``: unresolved
# REVIEW findings then block publication. Every other detector stays shadow
# even if the env var says apply/enforce. Unset official-lyrics detectors are
# ``enforce`` only when ENVIRONMENT is exactly ``staging``; anywhere else,
# including production, unset stays ``shadow``.
# ``QUALITY_GATE_LYRICS_MODE=shadow`` (or ``off``) is the kill switch: it
# wins over the staging default without a code deploy.
_GATE_A_FLAGS = {
    'A-EVIDENCE': 'QUALITY_GATE_A_EVIDENCE',
    'A-WINDOWS': 'QUALITY_GATE_A_WINDOWS',
    'A-REG': 'QUALITY_GATE_A_REG',
    'A-WT': 'QUALITY_GATE_A_WT',
    'A-VOC': 'QUALITY_GATE_A_VOC',
    'A-REP': 'QUALITY_GATE_A_REP',
    'A-REF': 'QUALITY_GATE_A_REF',
    'A-ALERTS': 'QUALITY_GATE_A_ALERTS',
}
OFFICIAL_LYRICS_DETECTORS = ('A-REF', 'A-REP')
_GATE_A_KILLED = {'0', 'false', 'no', 'off', 'kill', 'disabled'}
_ENFORCE_VALUES = {'enforce', 'block', 'blocking'}
_SHADOW_VALUES = {'shadow', 'observe', 'alert', 'apply'}


def _environment():
    return os.getenv('ENVIRONMENT', '').strip().lower()


def official_lyrics_default():
    """Staging blocks on official lyrics. Production and every other env observe."""
    return 'enforce' if _environment() == 'staging' else 'shadow'


def detector_mode(code):
    """Return ``off``, ``shadow`` or ``enforce``.

    ``enforce`` is only possible for official-lyrics detectors. Unknown values
    stay ``shadow`` so a typo cannot start blocking.
    """
    key = str(code or '').upper()
    name = _GATE_A_FLAGS.get(key)
    if not name:
        return 'off'
    raw = os.getenv(name)
    if raw is not None and raw.strip().lower() in _GATE_A_KILLED:
        return 'off'
    if key not in OFFICIAL_LYRICS_DETECTORS:
        return 'shadow'
    master = os.getenv('QUALITY_GATE_LYRICS_MODE', '').strip().lower()
    if master in _GATE_A_KILLED or master == 'kill':
        return 'off'
    if master in _SHADOW_VALUES:
        return 'shadow'
    if raw is not None and raw.strip():
        value = raw.strip().lower()
        if value in _ENFORCE_VALUES:
            return 'enforce'
        return 'shadow'
    if master in _ENFORCE_VALUES:
        return 'enforce'
    return official_lyrics_default()


def detector_enabled(code):
    """True when the detector runs. ``enforce`` still records findings."""
    return detector_mode(code) in {'shadow', 'enforce'}
