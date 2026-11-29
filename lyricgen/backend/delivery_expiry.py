"""Portal delivery lifetime: 30 days from publication, deletion off by default.

The clock is the publication (or republication). The migration backfill is the
only place that applies the 2026-12-29 grace for stock already on the portal.
New publications and republications start a fresh countdown and do not inherit
that grace.

Nothing here deletes objects or sends mail unless the matching flag is on.
``ENVIRONMENT=test`` refuses the job entirely. The legacy reaper inventory in
``delivery_retention`` is a separate code path and is not invoked from here.
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta, timezone

logger = logging.getLogger("genly.delivery_expiry")

DEFAULT_RETENTION_DAYS = 30
# 2026-12-29 00:00 and 2026-12-30 00:00 in America/Argentina/Buenos_Aires (UTC-3, no DST).
# Grace replaces a natural expiry that falls *before* 29 Dec. The deadline is the
# exclusive end of that calendar day, so the file remains available through 29 Dec.
GRACE_START = datetime(2026, 12, 29, 3, 0, tzinfo=timezone.utc)
GRACE_DEADLINE = datetime(2026, 12, 30, 3, 0, tzinfo=timezone.utc)
ART = timezone(timedelta(hours=-3))
QUIET_HOURS_DEFAULT = "16-18,22-24"
NOTICE_WINDOWS = (("1d", timedelta(days=1)), ("7d", timedelta(days=7)))
REMAKE_BLOCK_UNLESS = frozenset({"done"})
DELIVERABLE_FILES = {
    "video": "lyric_video.mp4",
    "short": "short.mp4",
    "thumbnail": "thumbnail.jpg",
    "umg_master": "umg_master.mov",
    "umg_short": "umg_short.mov",
}
_TRUE = {"1", "true", "yes", "on"}
_SEGMENT = r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}"
_FILE = r"(?:lyric_video\.mp4|short\.mp4|thumbnail\.jpg|umg_master\.mov|umg_short\.mov)"
_KEY_RE = re.compile(
    rf"^(?P<prefix>{_SEGMENT}/{_SEGMENT}/)"
    rf"(?:{_FILE}(?:\.published-[0-9a-f]{{32}}|\.v[1-9][0-9]{{0,5}})?|"
    rf"\.portal-prores/[0-9a-f]{{64}}/(?:umg_master|umg_short)\.mov)$"
)
_LIST_CAP = 500
POLICY = (
    "expiry_dry_run_unless_delete_flag;"
    "hold_if_unapproved_or_stale_or_open_request_or_hidden_or_local_job_not_done;"
    "missing_local_job_is_not_a_hold;"
    "never_inputs_or_keys_outside_the_delivery_allowlist;"
    "shared_job_with_a_live_keeper_protects_working_vN_and_portal_prores;"
    "legacy_reaper_inventory_unchanged"
)


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _TRUE


def job_enabled() -> bool:
    return _flag("DELIVERY_EXPIRY_JOB_ENABLED")


def delete_enabled() -> bool:
    return _flag("DELIVERY_EXPIRY_DELETE_ENABLED")


def notices_enabled() -> bool:
    return _flag("DELIVERY_EXPIRY_NOTICES_ENABLED")


def environment_name() -> str:
    return (os.environ.get("ENVIRONMENT") or os.environ.get("ENV") or "").strip().lower()


def retention_days() -> int:
    """Promised window for a new publication. Garbage or non-positive values stay at 30."""
    raw = os.environ.get("DELIVERY_PORTAL_RETENTION_DAYS", "").strip()
    if not raw:
        return DEFAULT_RETENTION_DAYS
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_RETENTION_DAYS
    if value < 1:
        return DEFAULT_RETENTION_DAYS
    return min(value, 3650)


def _coerce(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def expires_at_for_publication(published_at, *, days: int | None = None):
    """Countdown for a publication. Does not apply the stock grace."""
    anchor = _coerce(published_at)
    if anchor is None:
        return None
    window = DEFAULT_RETENTION_DAYS if days is None else days
    return anchor + timedelta(days=window)


def backfill_expires_at(added_at, *, days: int = DEFAULT_RETENTION_DAYS):
    """Natural publication+days, lifted to the end of 2026-12-29 ART when earlier.

    Used only by the migration. Republication goes through
    ``expires_at_for_publication`` and starts a new window with no grace.
    """
    natural = expires_at_for_publication(added_at, days=days)
    if natural is None:
        return None
    if natural < GRACE_START:
        return GRACE_DEADLINE
    return natural


def stamp_publication(delivery, published_at, *, content_changed: bool) -> None:
    """Reset the publication clock. A new cut also resets the download record.

    A same-cut re-send keeps the download counters: the client already has
    this file. Notices are cleared either way because the windows moved.
    """
    published_at = _coerce(published_at)
    delivery.expires_at = expires_at_for_publication(published_at, days=retention_days()) if published_at else None
    delivery.notice_7d_sent_at = None
    delivery.notice_1d_sent_at = None
    if content_changed:
        delivery.download_count = 0
        delivery.first_downloaded_at = None
        delivery.last_downloaded_at = None


def record_successful_download(db, delivery_id: int, when=None) -> bool:
    """Count a signed download. No IP, user-agent, token or name is stored."""
    from database import Delivery

    moment = _coerce(when) or datetime.now(timezone.utc)
    row = db.query(Delivery).filter(Delivery.id == delivery_id).first()
    if row is None:
        return False
    row.download_count = int(row.download_count or 0) + 1
    if row.first_downloaded_at is None:
        row.first_downloaded_at = moment
    row.last_downloaded_at = moment
    db.commit()
    return True


def quiet_hours(now=None) -> bool:
    """True during the UMG portal peaks: 16–18 and 22–24 ART, unless set to off."""
    spec = os.environ.get("DELIVERY_EXPIRY_QUIET_HOURS_ART", QUIET_HOURS_DEFAULT).strip().lower()
    if spec in {"off", "none", "-"}:
        return False
    windows = _parse_quiet_hours(spec)
    if not windows:
        windows = _parse_quiet_hours(QUIET_HOURS_DEFAULT)
    moment = (_coerce(now) or datetime.now(timezone.utc)).astimezone(ART)
    return any(start <= moment.hour < end for start, end in windows)


def _parse_quiet_hours(spec: str) -> list[tuple[int, int]]:
    windows = []
    for chunk in spec.split(","):
        piece = chunk.strip()
        if not piece or "-" not in piece:
            continue
        start_text, end_text = piece.split("-", 1)
        try:
            start, end = int(start_text), int(end_text)
        except ValueError:
            continue
        if 0 <= start < end <= 24:
            windows.append((start, end))
    return windows


def hold_reason(delivery, *, open_request: bool, job, now) -> str | None:
    """Why this active row must not be deleted. None means it is eligible."""
    if getattr(delivery, "removed_at", None) is not None:
        return "removed"
    expires = _coerce(getattr(delivery, "expires_at", None))
    if expires is None:
        return "no_expiry"
    if not getattr(delivery, "tenant_snapshot", None) or not getattr(delivery, "job_id", None):
        return "incomplete_identity"
    if expires > now:
        return "not_expired"
    if getattr(delivery, "approved_at", None) is None:
        return "pending_approval"
    if getattr(delivery, "stale_since", None) is not None:
        return "remake_in_progress"
    if (getattr(delivery, "client_visibility", None) or "").strip().lower() == "hidden":
        return "hidden_by_operator"
    if open_request:
        return "open_change_request"
    if job is not None and (getattr(job, "status", None) or "") not in REMAKE_BLOCK_UNLESS:
        return "job_not_done"
    return None


def notice_kind(delivery, now) -> str | None:
    """Soonest unsent window, or None. Expired rows and rows we will not delete are not nagged."""
    expires = _coerce(getattr(delivery, "expires_at", None))
    if expires is None or getattr(delivery, "removed_at", None) is not None:
        return None
    if not getattr(delivery, "tenant_snapshot", None) or not getattr(delivery, "job_id", None):
        return None
    if getattr(delivery, "approved_at", None) is None:
        return None
    if getattr(delivery, "stale_since", None) is not None:
        return None
    if (getattr(delivery, "client_visibility", None) or "").strip().lower() == "hidden":
        return None
    remaining = expires - now
    if remaining <= timedelta(0):
        return None
    if getattr(delivery, "notice_1d_sent_at", None) is None and remaining <= timedelta(days=1):
        return "1d"
    if getattr(delivery, "notice_7d_sent_at", None) is None and remaining <= timedelta(days=7):
        return "7d"
    return None


def _safe_prefix(delivery) -> str | None:
    import storage

    tenant_raw = getattr(delivery, "tenant_snapshot", None) or ""
    job_raw = getattr(delivery, "job_id", None) or ""
    if not str(tenant_raw).strip() or not str(job_raw).strip():
        return None
    tenant = storage._safe_filename(str(tenant_raw))
    job = storage._safe_filename(str(job_raw))
    prefix = f"{tenant}/{job}/"
    if prefix.startswith("inputs/") or ".." in prefix:
        return None
    return prefix


def key_allowed(key: str, *, prefix: str, protected: list[str]) -> bool:
    if not isinstance(key, str):
        return False
    candidate = key.strip()
    if not candidate or len(candidate) > 1024 or ".." in candidate or "\\" in candidate:
        return False
    if candidate.startswith("/") or candidate.startswith("inputs/"):
        return False
    if not candidate.startswith(prefix):
        return False
    if not _KEY_RE.match(candidate):
        return False
    for guard in protected:
        if guard and candidate.startswith(guard):
            return False
    return True


def _published_keys(delivery) -> list[str]:
    keys = getattr(delivery, "published_file_keys", None)
    if not isinstance(keys, dict):
        return []
    return [value for value in keys.values() if isinstance(value, str)]


def _working_keys(delivery, prefix: str) -> list[str]:
    import storage

    names = []
    for file_type in list(getattr(delivery, "file_types", None) or []):
        filename = DELIVERABLE_FILES.get(file_type)
        if filename:
            names.append(filename)
    # Current ProRes masters live next to the MP4 even when the snapshot
    # omitted them. Only the known filenames are named.
    for filename in ("umg_master.mov", "umg_short.mov"):
        if filename not in names and file_type_declared(delivery, filename):
            names.append(filename)
    return [storage._object_key(
        delivery.tenant_snapshot, delivery.job_id, filename,
    ) for filename in names]


def file_type_declared(delivery, filename: str) -> bool:
    reverse = {name: file_type for file_type, name in DELIVERABLE_FILES.items()}
    return reverse.get(filename) in set(getattr(delivery, "file_types", None) or [])


def archived_keys(job) -> list[str]:
    versions = getattr(job, "previous_versions", None) if job is not None else None
    if not isinstance(versions, list):
        return []
    found = []
    for entry in versions:
        mapping = entry.get("keys") if isinstance(entry, dict) else None
        if isinstance(mapping, dict):
            found.extend(value for value in mapping.values() if isinstance(value, str))
    return found


def deletion_keys(clean_rows, keeper_rows, *, listed, archived_by_job, protected) -> tuple[list[str], list[str]]:
    """Allowlisted keys for ``clean_rows`` that no keeper still needs.

    A live delivery of the same job protects the mutable working files, every
    ``.vN`` and the ``.portal-prores/`` cache. Immutable ``.published-``
    objects are removed only when no keeper points at that exact key.
    """
    protected = [item for item in (protected or []) if item]
    keeper_exact = set()
    keeper_jobs = set()
    for row in keeper_rows:
        prefix = _safe_prefix(row)
        if prefix:
            keeper_jobs.add(prefix)
        for key in _published_keys(row):
            keeper_exact.add(key)
        if getattr(row, "published_file_keys", None) is None and prefix:
            for key in _working_keys(row, prefix):
                keeper_exact.add(key)

    accepted, rejected = [], []
    seen = set()
    for row in clean_rows:
        prefix = _safe_prefix(row)
        if not prefix:
            continue
        job_id = str(getattr(row, "job_id", "") or "")
        named = []
        named.extend(_published_keys(row))
        named.extend(_working_keys(row, prefix))
        named.extend(archived_by_job.get(job_id, []))
        listed_keys = listed.get(prefix) if isinstance(listed, dict) else None
        if isinstance(listed_keys, list):
            named.extend(listed_keys)
        shared_job = prefix in keeper_jobs
        for key in named:
            if key in seen:
                continue
            seen.add(key)
            if not key_allowed(key, prefix=prefix, protected=protected):
                if isinstance(key, str) and key.strip():
                    rejected.append(key)
                continue
            immutable = ".published-" in key
            if shared_job and not immutable:
                rejected.append(key)
                continue
            if key in keeper_exact:
                rejected.append(key)
                continue
            accepted.append(key)
    return accepted, rejected


def backfill_delivery_expirations(connection) -> int:
    """Set expires_at on active deliveries only. Other tables are not read or written."""
    import sqlalchemy as sa

    rows = connection.execute(sa.text(
        "SELECT id, added_at FROM deliveries "
        "WHERE removed_at IS NULL AND expires_at IS NULL AND added_at IS NOT NULL"
    )).fetchall()
    updated = 0
    statement = sa.text(
        "UPDATE deliveries SET expires_at = :exp "
        "WHERE id = :id AND removed_at IS NULL AND expires_at IS NULL"
    )
    for row in rows:
        mapping = row._mapping if hasattr(row, "_mapping") else None
        added = mapping["added_at"] if mapping is not None else row[1]
        identity = mapping["id"] if mapping is not None else row[0]
        expires = backfill_expires_at(added)
        if expires is None:
            continue
        connection.execute(statement, {"exp": expires, "id": identity})
        updated += 1
    return updated


def _iso(value):
    moment = _coerce(value)
    return moment.isoformat() if moment else None


def _empty_report(now, status: str) -> dict:
    return {
        "status": status,
        "dry_run": True,
        "delete_enabled": delete_enabled(),
        "notices_enabled": notices_enabled(),
        "job_enabled": job_enabled(),
        "environment": environment_name(),
        "now": now.isoformat(),
        "retention_days": retention_days(),
        "scanned": 0,
        "eligible": 0,
        "held": [],
        "would_hide": [],
        "would_delete": 0,
        "would_delete_keys": [],
        "rejected_keys": [],
        "deleted": 0,
        "deleted_keys": [],
        "hidden": 0,
        "notices_planned": [],
        "notices_sent": 0,
        "notices_status": "not_sent",
        "errors": [],
        "policy": POLICY,
        "complete": status not in {"inventory_failed", "blocked"},
    }


def run_expiry_job(*, source: str = "manual", apply: bool = False, ignore_quiet_hours: bool = False,
                   now=None, load=None, delete_keys=None, send=None, list_keys=None,
                   persist_hides=None, persist_notices=None) -> dict:
    """Dry-run unless ``apply`` and ``DELIVERY_EXPIRY_DELETE_ENABLED`` are both set.

    ``source='reaper'`` does nothing unless ``DELIVERY_EXPIRY_JOB_ENABLED`` is set,
    so the production reaper keeps its current inventory-only retention behavior.
    A quiet-hours override never deletes.
    """
    moment = _coerce(now) or datetime.now(timezone.utc)
    if environment_name() == "test":
        report = _empty_report(moment, "refused_test_environment")
        report["complete"] = True
        return report
    if source == "reaper" and not job_enabled():
        return _empty_report(moment, "disabled")
    if ignore_quiet_hours and apply:
        report = _empty_report(moment, "refused_quiet_hours_override")
        report["complete"] = True
        return report
    if quiet_hours(moment) and not ignore_quiet_hours:
        return _empty_report(moment, "skipped_quiet_hours")

    deleting = bool(apply) and delete_enabled()
    report = _empty_report(moment, "dry_run" if not deleting else "applied")
    report["dry_run"] = not deleting
    try:
        context = (load or _load_context)()
    except Exception as exc:
        report.update(status="inventory_failed", complete=False, errors=[type(exc).__name__])
        return report
    if context.get("error"):
        report.update(status="blocked", complete=False, dry_run=True, errors=[context["error"]])
        return report

    rows = list(context.get("rows") or [])
    open_ids = set(context.get("open_change_request_ids") or [])
    jobs = context.get("jobs_by_id")
    protected = context.get("protected_prefixes")
    report["scanned"] = len(rows)
    if jobs is None or protected is None:
        report.update(status="blocked", dry_run=True, complete=False,
                      errors=["job_lookup_failed" if jobs is None else "protection_unknown"])
        return report

    active = [row for row in rows if getattr(row, "removed_at", None) is None]
    already = [row for row in rows
               if getattr(row, "removed_at", None) is not None
               and getattr(row, "removal_reason", None) == "expired"]
    eligible, held = [], []
    for row in active:
        reason = hold_reason(
            row, open_request=getattr(row, "id", None) in open_ids,
            job=jobs.get(str(getattr(row, "job_id", "") or "")), now=moment,
        )
        if reason:
            held.append({"delivery_id": getattr(row, "id", None), "reason": reason})
        else:
            eligible.append(row)
    report["held"] = held
    report["eligible"] = len(eligible)
    report["would_hide"] = [row.id for row in eligible]

    notices = []
    for row in active:
        if getattr(row, "id", None) in open_ids:
            continue
        job = jobs.get(str(getattr(row, "job_id", "") or ""))
        if job is not None and (getattr(job, "status", None) or "") not in REMAKE_BLOCK_UNLESS:
            continue
        kind = notice_kind(row, moment)
        if kind:
            notices.append({
                "delivery_id": row.id,
                "portal_id": getattr(row, "portal_id", None) or "argentina",
                "kind": kind,
                "expires_at": _iso(row.expires_at),
            })
    report["notices_planned"] = notices

    listed = _list_job_prefixes(eligible + already, list_keys or _list_prefix)
    archived = {}
    for job_id, job in jobs.items():
        archived[str(job_id)] = archived_keys(job)
    keepers = [row for row in active if row not in eligible]
    would, rejected = deletion_keys(
        eligible + already, keepers, listed=listed, archived_by_job=archived, protected=protected,
    )
    report["would_delete_keys"] = would
    report["would_delete"] = len(would)
    report["rejected_keys"] = rejected

    hider = persist_hides if persist_hides is not None else (_persist_hides if load is None else _mutate_hides)
    notice_writer = persist_notices if persist_notices is not None else (
        _persist_notices if load is None else _mutate_notices)
    if not deleting:
        _finish_notices(report, notices, rows, send, stamp=True, persist_notices=notice_writer)
        _write_manifest(report)
        logger.info(
            "[DELIVERY-EXPIRY] dry-run status=%s scanned=%s eligible=%s would_delete=%s notices_planned=%s",
            report["status"], report["scanned"], report["eligible"], report["would_delete"],
            len(notices),
        )
        return report

    try:
        hidden_rows = list(hider(eligible, moment) or [])
    except Exception as exc:
        report.update(status="blocked", dry_run=True, complete=False, errors=[type(exc).__name__])
        return report
    hidden_rows = list(already) + list(hidden_rows)
    keepers = [row for row in active if getattr(row, "removed_at", None) is None]
    keys, rejected = deletion_keys(
        hidden_rows, keepers, listed=listed, archived_by_job=archived, protected=protected,
    )
    report["rejected_keys"] = rejected
    try:
        deleted, failed = (delete_keys or _delete_keys)(keys) if keys else ([], [])
    except Exception as exc:
        report.update(status="blocked", complete=False, errors=[type(exc).__name__])
        return report
    report["deleted_keys"] = deleted
    report["deleted"] = len(deleted)
    report["would_delete_keys"] = keys
    report["would_delete"] = len(keys)
    report["hidden"] = len([row for row in hidden_rows if row not in already])
    if failed:
        report["errors"].extend(failed)
        report["status"] = "partial"
        report["complete"] = False
    else:
        report["status"] = "applied"
        report["complete"] = True
    _finish_notices(report, notices, rows, send, stamp=True, persist_notices=notice_writer)
    _write_manifest(report)
    logger.info(
        "[DELIVERY-EXPIRY] applied status=%s hidden=%s deleted=%s failed=%s",
        report["status"], report["hidden"], report["deleted"], len(report["errors"]),
    )
    return report


def maybe_run_from_reaper() -> dict:
    """Hook for the reaper. With the job flag off this is not called."""
    return run_expiry_job(source="reaper", apply=True)


def _mutate_hides(rows, now):
    hidden = []
    for row in rows:
        if getattr(row, "removed_at", None) is None:
            row.removed_at = now
            row.removal_reason = "expired"
        hidden.append(row)
    return hidden


def _persist_hides(rows, now):
    """Hide only rows that are still eligible, then return the in-memory copies."""
    from database import Delivery, DeliveryChangeRequest, DeliveriesSessionLocal, Job, SessionLocal

    wanted = {row.id: row for row in rows}
    if not wanted:
        return []
    db = DeliveriesSessionLocal()
    jobs = SessionLocal()
    try:
        stored = (db.query(Delivery).filter(Delivery.id.in_(list(wanted)), Delivery.removed_at.is_(None))
                  .populate_existing().all())
        open_ids = {
            delivery_id for (delivery_id,) in db.query(DeliveryChangeRequest.delivery_id)
            .filter(DeliveryChangeRequest.resolved_at.is_(None),
                    DeliveryChangeRequest.delivery_id.in_(list(wanted))).all()
        }
        job_ids = {row.job_id for row in stored}
        job_map = {}
        if job_ids:
            for job in jobs.query(Job).filter(Job.job_id.in_(job_ids)).all():
                job_map[job.job_id] = job
        hidden = []
        for stored_row in stored:
            memory = wanted[stored_row.id]
            if hold_reason(stored_row, open_request=stored_row.id in open_ids,
                           job=job_map.get(stored_row.job_id), now=now):
                continue
            stored_row.removed_at = now
            stored_row.removal_reason = "expired"
            memory.removed_at = now
            memory.removal_reason = "expired"
            hidden.append(memory)
        db.commit()
        return hidden
    except Exception:
        db.rollback()
        raise
    finally:
        jobs.close()
        db.close()


def _mutate_notices(updates) -> None:
    for row, kind, moment in updates:
        if kind == "1d":
            row.notice_1d_sent_at = moment
            if row.notice_7d_sent_at is None:
                row.notice_7d_sent_at = moment
        elif kind == "7d":
            row.notice_7d_sent_at = moment


def _persist_notices(updates) -> None:
    if not updates:
        return
    from database import Delivery, DeliveriesSessionLocal

    db = DeliveriesSessionLocal()
    try:
        ids = [row.id for row, _kind, _moment in updates]
        stored = {row.id: row for row in db.query(Delivery).filter(Delivery.id.in_(ids)).all()}
        for memory, kind, moment in updates:
            row = stored.get(memory.id)
            if row is None:
                continue
            if kind == "1d":
                row.notice_1d_sent_at = moment
                if row.notice_7d_sent_at is None:
                    row.notice_7d_sent_at = moment
            elif kind == "7d":
                row.notice_7d_sent_at = moment
            _mutate_notices([(memory, kind, moment)])
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _finish_notices(report, notices, rows, send, *, stamp: bool, persist_notices=None) -> None:
    if not notices_enabled():
        report["notices_status"] = "flag_off"
        report["notices_sent"] = 0
        return
    if not notices:
        report["notices_status"] = "nothing_due"
        return
    sender = send or _send_notices
    try:
        result = sender(notices, rows)
    except Exception as exc:
        report["notices_status"] = "send_failed"
        report["errors"].append(type(exc).__name__)
        return
    sent_ids = set(result.get("sent_ids") or [])
    report["notices_status"] = result.get("status") or "sent"
    report["notices_sent"] = len(sent_ids)
    if not stamp or not sent_ids:
        return
    by_id = {row.id: row for row in rows}
    moment = _coerce(report.get("now")) or datetime.now(timezone.utc)
    updates = []
    for notice in notices:
        if notice["delivery_id"] not in sent_ids:
            continue
        row = by_id.get(notice["delivery_id"])
        if row is not None:
            updates.append((row, notice["kind"], moment))
    if persist_notices is not None:
        persist_notices(updates)
    else:
        _mutate_notices(updates)


def _send_notices(notices, rows) -> dict:
    """Hand one digest per portal and window to the mailer. Sends nothing without recipients or SMTP."""
    import emails
    import umg_publication_notice as portal_mail

    if environment_name() == "test" or not notices_enabled():
        return {"sent_ids": [], "status": "not_sent"}
    if not emails._enabled:
        return {"sent_ids": [], "status": "smtp_not_configured"}
    by_id = {row.id: row for row in rows}
    groups: dict[tuple[str, str], list] = {}
    for notice in notices:
        groups.setdefault((notice["portal_id"], notice["kind"]), []).append(notice)
    sent: list[int] = []
    for (portal_id, kind), items in groups.items():
        addresses = portal_mail.recipients(portal_id)
        if not addresses:
            continue
        subject, body_items = _notice_content(kind, items, by_id, portal_id)
        if any(emails._staging_gate(address, subject) is None for address in addresses):
            logger.info("[DELIVERY-EXPIRY] aviso %s portal=%s retenido por el gate de staging", kind, portal_id)
            continue
        for address in addresses:
            emails.send_delivery_expiry_notice(
                address, portal_id=portal_id, kind=kind, items=body_items,
                portal_url=portal_mail.portal_url(portal_id),
            )
        sent.extend(item["delivery_id"] for item in items)
    if not sent:
        return {"sent_ids": [], "status": "no_recipients"}
    return {"sent_ids": sent, "status": "sent"}


def _notice_content(kind: str, items, by_id, portal_id: str):
    rows = []
    for item in items:
        row = by_id.get(item["delivery_id"])
        rows.append({
            "artist": getattr(row, "artist_snapshot", "") or "",
            "song": getattr(row, "song_title_snapshot", "") or "",
            "expires_at": item.get("expires_at") or "",
        })
    when = "mañana" if kind == "1d" else "en 7 días"
    subject = f"Genly · {len(rows)} archivo{'s' if len(rows) != 1 else ''} del portal vence{'n' if len(rows) != 1 else ''} {when}"
    return subject, rows


def _list_job_prefixes(rows, list_keys) -> dict:
    listed = {}
    for row in rows:
        prefix = _safe_prefix(row)
        if not prefix or prefix in listed:
            continue
        try:
            found = list_keys(prefix)
        except Exception:
            found = None
        if found is None or len(found) > _LIST_CAP:
            listed[prefix] = None
        else:
            listed[prefix] = list(found)
    return listed


def _list_prefix(prefix: str):
    import storage

    client = storage._get_client()
    if client is None or not prefix or prefix.startswith("inputs/") or ".." in prefix:
        return None
    try:
        paginator = client.get_paginator("list_objects_v2")
        found = []
        for page in paginator.paginate(Bucket=storage.R2_BUCKET, Prefix=prefix):
            for obj in page.get("Contents") or []:
                found.append(obj["Key"])
                if len(found) > _LIST_CAP:
                    return None
        return found
    except Exception as exc:
        logger.warning("[DELIVERY-EXPIRY] no se pudo listar un prefijo (%s)", type(exc).__name__)
        return None


def _delete_keys(keys: list[str]) -> tuple[list[str], list[str]]:
    import storage

    deleted, failed = [], []
    protected = _protection_prefixes()
    if protected is None:
        return [], ["protection_unknown"]
    for key in keys:
        match = _KEY_RE.match(key or "")
        prefix = match.group("prefix") if match else ""
        if not key_allowed(key, prefix=prefix, protected=protected):
            failed.append("rejected")
            continue
        try:
            storage.delete_object(key)
            deleted.append(key)
        except Exception as exc:
            failed.append(type(exc).__name__)
    return deleted, failed


def _protection_prefixes():
    """Reaper live-input prefixes plus r2-guard, always including ``inputs/``.

    None means the protect set is unknown and the caller must not delete.
    """
    import storage

    try:
        live = storage._active_input_keys()
    except Exception:
        return None
    if live is None:
        return None
    guard = _r2_guard_prefixes()
    if guard is None:
        return None
    prefixes = ["inputs/", *guard, *live]
    return [item for item in prefixes if isinstance(item, str) and item]


def _r2_guard_prefixes():
    """Prefixes from railway/r2-guard.toml when that file exists.

    A missing file is an empty extra list. An unreadable file blocks deletion.
    """
    from pathlib import Path

    configured = os.environ.get("R2_GUARD_CONFIG", "").strip()
    path = Path(configured) if configured else Path(__file__).resolve().parents[2] / "railway" / "r2-guard.toml"
    if not path.is_file():
        return []
    try:
        import tomllib
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    raw = data.get("protected_prefixes")
    if raw is None and isinstance(data.get("protect"), dict):
        raw = data["protect"].get("prefixes")
    if raw is None:
        return []
    if not isinstance(raw, list) or any(not isinstance(item, str) or not item for item in raw):
        return None
    return list(raw)


def _load_context() -> dict:
    from database import Delivery, DeliveryChangeRequest, DeliveriesSessionLocal, Job, SessionLocal

    deliveries = DeliveriesSessionLocal()
    try:
        rows = (deliveries.query(Delivery)
                .filter((Delivery.removed_at.is_(None)) | (Delivery.removal_reason == "expired"))
                .all())
        open_ids = {
            delivery_id for (delivery_id,) in deliveries.query(DeliveryChangeRequest.delivery_id)
            .filter(DeliveryChangeRequest.resolved_at.is_(None)).all()
        }
        # Detach the values the planner needs so the connection is not held
        # across R2 calls. Expiration commits happen on these instances only
        # when the caller keeps the session; the default path copies state.
        snapshot = [_snapshot_delivery(row) for row in rows]
    except Exception as exc:
        deliveries.rollback()
        return {"error": type(exc).__name__}
    finally:
        deliveries.close()

    job_ids = {row.job_id for row in snapshot if row.job_id}
    jobs = SessionLocal()
    try:
        found = {}
        if job_ids:
            for job in jobs.query(Job).filter(Job.job_id.in_(job_ids)).all():
                found[job.job_id] = _snapshot_job(job)
    except Exception:
        return {"error": "job_lookup_failed", "rows": snapshot, "open_change_request_ids": open_ids,
                "jobs_by_id": None, "protected_prefixes": None}
    finally:
        jobs.close()
    return {
        "rows": snapshot,
        "open_change_request_ids": open_ids,
        "jobs_by_id": found,
        "protected_prefixes": _protection_prefixes(),
    }


def _snapshot_delivery(row):
    from types import SimpleNamespace
    return SimpleNamespace(
        id=row.id, job_id=row.job_id, portal_id=row.portal_id,
        tenant_snapshot=row.tenant_snapshot, file_types=list(row.file_types or []),
        published_file_keys=dict(row.published_file_keys) if isinstance(row.published_file_keys, dict) else row.published_file_keys,
        added_at=row.added_at, expires_at=row.expires_at, removed_at=row.removed_at,
        removal_reason=row.removal_reason, approved_at=row.approved_at,
        stale_since=row.stale_since, client_visibility=row.client_visibility,
        notice_7d_sent_at=row.notice_7d_sent_at, notice_1d_sent_at=row.notice_1d_sent_at,
        artist_snapshot=row.artist_snapshot, song_title_snapshot=row.song_title_snapshot,
        download_count=row.download_count,
    )


def _snapshot_job(job):
    from types import SimpleNamespace
    versions = job.previous_versions if isinstance(job.previous_versions, list) else []
    return SimpleNamespace(status=job.status, previous_versions=versions)


def _write_manifest(report: dict) -> None:
    path = os.environ.get("DELIVERY_EXPIRY_MANIFEST_PATH", "").strip()
    if not path:
        return
    import json
    from pathlib import Path
    try:
        Path(path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        report.setdefault("errors", []).append(type(exc).__name__)
