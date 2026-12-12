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


# Gate A detectors are shadow-only. Unset means "record, never apply".
# Any of 0/off/false/no/kill/disabled stops that detector. There is no
# value that mutates lyrics, timings, renders, or delivery state.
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
_GATE_A_KILLED = {'0', 'false', 'no', 'off', 'kill', 'disabled'}


def detector_mode(code):
    """Return ``shadow`` or ``off``. Apply/enforce values stay shadow."""
    name = _GATE_A_FLAGS.get(str(code or '').upper())
    if not name:
        return 'off'
    raw = os.getenv(name, 'shadow').strip().lower()
    if raw in _GATE_A_KILLED:
        return 'off'
    return 'shadow'


def detector_enabled(code):
    return detector_mode(code) == 'shadow'
