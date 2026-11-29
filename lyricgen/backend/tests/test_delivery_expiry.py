"""30-day portal expiry: clock, grace, dry-run and the flags that stay off."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from delivery_expiry import (
    GRACE_DEADLINE,
    GRACE_START,
    backfill_delivery_expirations,
    backfill_expires_at,
    deletion_keys,
    expires_at_for_publication,
    notice_kind,
    quiet_hours,
    retention_days,
    run_expiry_job,
    stamp_publication,
)


BACKEND = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 29, 15, 0, tzinfo=timezone.utc)  # 12:00 ART, outside quiet hours
PUBLISHED = "a" * 32
DIGEST = "b" * 64
PREFIX = "default/job123/"


def _utc(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _row(**overrides):
    base = dict(
        id=1, job_id="job123", portal_id="argentina", tenant_snapshot="default",
        file_types=["video", "umg_master"],
        published_file_keys={"video": PREFIX + "lyric_video.mp4.published-" + PUBLISHED},
        added_at=datetime(2026, 10, 1, tzinfo=timezone.utc),
        expires_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
        removed_at=None, removal_reason=None,
        approved_at=datetime(2026, 10, 2, tzinfo=timezone.utc),
        stale_since=None, client_visibility="auto",
        notice_7d_sent_at=None, notice_1d_sent_at=None,
        artist_snapshot="No Debe Salir", song_title_snapshot="Tampoco",
        download_count=0,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _job(status="done", versions=None):
    return SimpleNamespace(status=status, previous_versions=versions or [{
        "keys": {"video": PREFIX + "lyric_video.mp4.v1"},
    }])


def _context(rows, jobs=None, open_ids=None, protected=("inputs/",)):
    return {
        "rows": rows,
        "open_change_request_ids": set(open_ids or []),
        "jobs_by_id": jobs,
        "protected_prefixes": None if protected is None else list(protected),
    }


def _listed(prefix):
    return [
        prefix + "lyric_video.mp4",
        prefix + "notes.txt",
        "inputs/default/job123/audio.mp3",
        prefix + ".portal-prores/" + DIGEST + "/umg_master.mov",
        prefix + "lyric_video.mp4.published-" + ("c" * 32),
    ]


_UNSET = object()


def _run(monkeypatch, rows, *, apply=False, delete=False, notices=False, jobs=_UNSET,
         open_ids=None, protected=_UNSET, now=NOW, send=None, ignore=False,
         environment="development", source="manual"):
    monkeypatch.setenv("ENVIRONMENT", environment)
    monkeypatch.setenv("DELIVERY_EXPIRY_DELETE_ENABLED", "1" if delete else "")
    monkeypatch.setenv("DELIVERY_EXPIRY_NOTICES_ENABLED", "1" if notices else "")
    monkeypatch.delenv("DELIVERY_EXPIRY_JOB_ENABLED", raising=False)
    monkeypatch.delenv("DELIVERY_PORTAL_RETENTION_DAYS", raising=False)
    if jobs is _UNSET:
        jobs = {"job123": _job()}
    if protected is _UNSET:
        protected = ("inputs/",)
    calls = []

    def deleter(keys):
        calls.append(list(keys))
        return list(keys), []

    sent = []

    def default_send(planned, loaded):
        sent.append(planned)
        return {"sent_ids": [item["delivery_id"] for item in planned], "status": "sent"}

    report = run_expiry_job(
        source=source, apply=apply, ignore_quiet_hours=ignore, now=now,
        load=lambda: _context(rows, jobs, open_ids, protected),
        delete_keys=deleter, send=send or default_send, list_keys=_listed,
    )
    return report, calls, sent


def test_publication_clock_is_thirty_days_and_ignores_the_stock_grace():
    published = datetime(2026, 10, 1, tzinfo=timezone.utc)
    assert expires_at_for_publication(published) == published + timedelta(days=30)
    assert expires_at_for_publication(published) != GRACE_DEADLINE
    assert expires_at_for_publication(None) is None


def test_backfill_lifts_only_expiries_before_29_december_2026():
    early = backfill_expires_at(datetime(2026, 10, 1, tzinfo=timezone.utc))
    on_the_day = backfill_expires_at(datetime(2026, 11, 29, 15, 0, tzinfo=timezone.utc))
    later = backfill_expires_at(datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert early == GRACE_DEADLINE
    assert on_the_day == datetime(2026, 12, 29, 15, 0, tzinfo=timezone.utc)
    assert on_the_day >= GRACE_START
    assert later == datetime(2026, 12, 31, tzinfo=timezone.utc)


def test_retention_window_rejects_garbage(monkeypatch):
    monkeypatch.setenv("DELIVERY_PORTAL_RETENTION_DAYS", "0")
    assert retention_days() == 30
    monkeypatch.setenv("DELIVERY_PORTAL_RETENTION_DAYS", "no")
    assert retention_days() == 30
    monkeypatch.setenv("DELIVERY_PORTAL_RETENTION_DAYS", "45")
    assert retention_days() == 45


def test_republication_restarts_the_clock_and_a_new_cut_resets_downloads():
    published = datetime(2026, 11, 1, tzinfo=timezone.utc)
    row = SimpleNamespace(
        expires_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        notice_7d_sent_at=published, notice_1d_sent_at=published,
        download_count=4, first_downloaded_at=published, last_downloaded_at=published,
    )
    stamp_publication(row, datetime(2026, 11, 29, tzinfo=timezone.utc), content_changed=False)
    assert row.expires_at == datetime(2026, 12, 29, tzinfo=timezone.utc)
    assert row.download_count == 4 and row.first_downloaded_at == published
    assert row.notice_7d_sent_at is None and row.notice_1d_sent_at is None
    stamp_publication(row, datetime(2026, 12, 1, tzinfo=timezone.utc), content_changed=True)
    assert row.expires_at == datetime(2026, 12, 31, tzinfo=timezone.utc)
    assert row.download_count == 0
    assert row.first_downloaded_at is None and row.last_downloaded_at is None


def test_flags_off_do_not_delete_or_send(monkeypatch):
    row = _row()
    report, calls, sent = _run(monkeypatch, [row], apply=True, delete=False, notices=False)
    assert report["status"] == "dry_run" and report["dry_run"] is True
    assert report["deleted"] == 0 and report["notices_sent"] == 0
    assert report["notices_status"] == "flag_off"
    assert calls == [] and sent == []
    assert row.removed_at is None and row.removal_reason is None
    assert "No Debe Salir" not in json.dumps(report)


def test_test_environment_refuses_even_with_both_flags(monkeypatch):
    row = _row()
    report, calls, sent = _run(
        monkeypatch, [row], apply=True, delete=True, notices=True, environment="test",
    )
    assert report["status"] == "refused_test_environment"
    assert calls == [] and sent == []
    assert row.removed_at is None


def test_dry_run_lists_allowlisted_keys_and_a_second_pass_still_hides_nothing(monkeypatch):
    row = _row()
    report, calls, _sent = _run(monkeypatch, [row])
    assert calls == []
    assert row.removed_at is None
    accepted = set(report["would_delete_keys"])
    assert PREFIX + "lyric_video.mp4.published-" + PUBLISHED in accepted
    assert PREFIX + "lyric_video.mp4" in accepted
    assert PREFIX + "umg_master.mov" in accepted
    assert PREFIX + "lyric_video.mp4.v1" in accepted
    assert PREFIX + ".portal-prores/" + DIGEST + "/umg_master.mov" in accepted
    assert PREFIX + "notes.txt" not in accepted
    assert all(not key.startswith("inputs/") for key in accepted)
    again, calls_again, _sent = _run(monkeypatch, [row])
    assert calls_again == [] and row.removed_at is None and again["status"] == "dry_run"


def test_a_live_sibling_protects_working_files_versions_and_the_prores_cache():
    expired = _row()
    sibling_published = PREFIX + "lyric_video.mp4.published-" + ("d" * 32)
    sibling = _row(
        id=2, portal_id="chile",
        expires_at=datetime(2027, 1, 1, tzinfo=timezone.utc),
        published_file_keys={"video": sibling_published},
    )
    accepted, rejected = deletion_keys(
        [expired], [sibling],
        listed={PREFIX: _listed(PREFIX) + [sibling_published]},
        archived_by_job={"job123": [PREFIX + "lyric_video.mp4.v1"]},
        protected=["inputs/"],
    )
    assert PREFIX + "lyric_video.mp4.published-" + PUBLISHED in accepted
    assert sibling_published not in accepted
    assert PREFIX + "lyric_video.mp4" in rejected
    assert PREFIX + "lyric_video.mp4.v1" in rejected
    assert PREFIX + ".portal-prores/" + DIGEST + "/umg_master.mov" in rejected
    assert all(not key.startswith("inputs/") for key in accepted)


def test_holds_and_quiet_hours_never_delete(monkeypatch):
    pending = _row(approved_at=None)
    remake = _row(stale_since=NOW)
    hidden = _row(client_visibility="hidden")
    requested = _row()
    editing = _row()
    for row, kwargs in (
        (pending, {}),
        (remake, {}),
        (hidden, {}),
        (requested, {"open_ids": {1}}),
        (editing, {"jobs": {"job123": _job("editing")}}),
    ):
        report, calls, _sent = _run(monkeypatch, [row], apply=True, delete=True, **kwargs)
        assert report["would_hide"] == [] and calls == [] and row.removed_at is None
    missing_job, calls, _sent = _run(monkeypatch, [_row()], apply=True, delete=True, jobs={})
    assert missing_job["would_hide"] == [1] and calls
    blocked, calls, _sent = _run(monkeypatch, [_row()], apply=True, delete=True, jobs=None)
    assert blocked["status"] == "blocked" and calls == []
    unknown, calls, _sent = _run(monkeypatch, [_row()], apply=True, delete=True, protected=None)
    assert unknown["status"] == "blocked" and calls == []
    quiet, calls, _sent = _run(
        monkeypatch, [_row()], apply=True, delete=True,
        now=datetime(2026, 11, 29, 19, 30, tzinfo=timezone.utc),
    )
    assert quiet["status"] == "skipped_quiet_hours" and calls == []
    night, calls, _sent = _run(
        monkeypatch, [_row()], apply=True, delete=True,
        now=datetime(2026, 11, 30, 1, 30, tzinfo=timezone.utc),
    )
    assert night["status"] == "skipped_quiet_hours" and calls == []
    monkeypatch.setenv("DELIVERY_EXPIRY_QUIET_HOURS_ART", "off")
    assert quiet_hours(datetime(2026, 11, 29, 19, 30, tzinfo=timezone.utc)) is False


def test_quiet_hours_override_can_report_but_cannot_delete(monkeypatch):
    row = _row()
    during = datetime(2026, 11, 29, 19, 30, tzinfo=timezone.utc)
    refused, calls, _sent = _run(
        monkeypatch, [row], apply=True, delete=True, ignore=True, now=during,
    )
    assert refused["status"] == "refused_quiet_hours_override" and calls == []
    assert row.removed_at is None
    report, calls, _sent = _run(monkeypatch, [row], apply=False, ignore=True, now=during)
    assert report["status"] == "dry_run" and report["would_delete"] > 0 and calls == []
    assert row.removed_at is None


def test_apply_hides_then_deletes_and_a_second_run_is_idempotent(monkeypatch):
    row = _row()
    first, calls, _sent = _run(monkeypatch, [row], apply=True, delete=True)
    assert first["status"] == "applied" and first["hidden"] == 1
    assert row.removed_at == NOW and row.removal_reason == "expired"
    assert calls and calls[0] == first["deleted_keys"]
    hidden_at = row.removed_at
    second, calls, _sent = _run(monkeypatch, [row], apply=True, delete=True)
    assert second["hidden"] == 0 and second["eligible"] == 0
    assert row.removed_at == hidden_at
    assert calls[-1] == first["deleted_keys"]


def test_operator_soft_delete_is_left_alone_and_listing_failure_under_deletes(monkeypatch):
    soft = _row(removed_at=NOW, removal_reason=None)
    report, calls, _sent = _run(monkeypatch, [soft], apply=True, delete=True)
    assert report["would_delete_keys"] == [] and calls == []
    expired = _row()

    def boom(_prefix):
        raise RuntimeError("r2 down")

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DELIVERY_EXPIRY_DELETE_ENABLED", "")
    report = run_expiry_job(
        now=NOW, load=lambda: _context([expired], {"job123": _job()}),
        delete_keys=lambda keys: (keys, []), list_keys=boom,
    )
    named = set(report["would_delete_keys"])
    assert PREFIX + "lyric_video.mp4.published-" + PUBLISHED in named
    assert PREFIX + "notes.txt" not in named
    assert all(not key.startswith("inputs/") for key in named)


def test_notices_stay_off_and_do_not_cover_rows_we_will_not_delete(monkeypatch):
    soon = _row(expires_at=NOW + timedelta(days=3))
    report, _calls, sent = _run(monkeypatch, [soon], notices=False)
    assert report["notices_planned"] and sent == [] and soon.notice_7d_sent_at is None
    tomorrow = _row(expires_at=NOW + timedelta(hours=12))
    report, _calls, sent = _run(monkeypatch, [tomorrow], notices=True)
    assert report["notices_planned"][0]["kind"] == "1d"
    assert tomorrow.notice_1d_sent_at == NOW and tomorrow.notice_7d_sent_at == NOW
    assert "No Debe Salir" not in json.dumps(report)
    for row in (
        _row(approved_at=None, expires_at=NOW + timedelta(days=1)),
        _row(stale_since=NOW, expires_at=NOW + timedelta(days=1)),
        _row(client_visibility="hidden", expires_at=NOW + timedelta(days=1)),
        _row(expires_at=NOW - timedelta(days=1)),
    ):
        assert notice_kind(row, NOW) is None


def test_mail_is_not_sent_without_recipients_smtp_or_the_staging_gate(monkeypatch):
    import emails
    import umg_publication_notice as portal_mail
    from delivery_expiry import _send_notices

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DELIVERY_EXPIRY_NOTICES_ENABLED", "1")
    row = _row(expires_at=NOW + timedelta(days=1))
    notices = [{"delivery_id": 1, "portal_id": "argentina", "kind": "1d", "expires_at": row.expires_at.isoformat()}]
    monkeypatch.setattr(emails, "_enabled", False)
    assert _send_notices(notices, [row])["status"] == "smtp_not_configured"
    monkeypatch.setattr(emails, "_enabled", True)
    monkeypatch.setattr(portal_mail, "recipients", lambda _portal: [])
    assert _send_notices(notices, [row])["sent_ids"] == []
    monkeypatch.setattr(portal_mail, "recipients", lambda _portal: ["cliente@example.com"])
    monkeypatch.setattr(emails, "_staging_gate", lambda *_args, **_kwargs: None)
    called = []
    monkeypatch.setattr(emails, "send_delivery_expiry_notice", lambda *args, **kwargs: called.append(args))
    assert _send_notices(notices, [row])["status"] == "no_recipients"
    assert called == []


def test_expiry_mail_has_no_signed_url(monkeypatch):
    import emails
    captured = {}

    def capture(_to, subject, html_body):
        captured["subject"] = subject
        captured["html"] = html_body

    monkeypatch.setattr(emails, "_send_email", capture)
    emails.send_delivery_expiry_notice(
        "ops@example.com", portal_id="argentina", kind="7d",
        items=[{"song": "Canción", "artist": "Artista", "expires_at": "2026-12-06"}],
        portal_url="https://umg.genly.pro",
    )
    assert "Canción" in captured["html"]
    assert "https://umg.genly.pro" in captured["html"]
    assert "X-Amz" not in captured["html"] and "token=" not in captured["html"].lower()


def test_migration_backfill_touches_only_deliveries(tmp_path):
    import importlib.util
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, text

    source = (BACKEND / "alembic/versions/c0a7e3b91d54_delivery_portal_expiry.py").read_text()
    logic = (BACKEND / "delivery_expiry.py").read_text()
    assert "UPDATE jobs" not in source and "UPDATE users" not in source
    assert "UPDATE deliveries" in logic and "UPDATE jobs" not in logic

    engine = create_engine(f"sqlite:///{tmp_path}/expiry.db")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE deliveries (id INTEGER PRIMARY KEY, added_at DATETIME, "
            "removed_at DATETIME, expires_at DATETIME)"
        ))
        conn.execute(text("CREATE TABLE jobs (id INTEGER PRIMARY KEY, note TEXT)"))
        conn.execute(text("INSERT INTO jobs (id, note) VALUES (1, 'keep-me')"))
        conn.execute(text(
            "INSERT INTO deliveries (id, added_at, removed_at, expires_at) VALUES "
            "(1, '2026-10-01T00:00:00', NULL, NULL),"
            "(2, '2026-11-29T15:00:00', NULL, NULL),"
            "(3, '2026-12-01T00:00:00', NULL, NULL),"
            "(4, '2026-10-01T00:00:00', '2026-11-01T00:00:00', NULL),"
            "(5, '2026-10-01T00:00:00', NULL, '2026-11-15T00:00:00')"
        ))
    spec = importlib.util.spec_from_file_location(
        "expiry_migration", BACKEND / "alembic/versions/c0a7e3b91d54_delivery_portal_expiry.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.begin() as conn:
        module.op = Operations(MigrationContext.configure(conn))
        module.upgrade()
        module.upgrade()
        rows = {row[0]: row[1] for row in conn.execute(text("SELECT id, expires_at FROM deliveries"))}
        note = conn.execute(text("SELECT note FROM jobs")).scalar()
        module.downgrade()
        columns = {row[1] for row in conn.execute(text("PRAGMA table_info(deliveries)"))}
        note_after = conn.execute(text("SELECT note FROM jobs")).scalar()
    assert _utc(rows[1]) == GRACE_DEADLINE
    assert _utc(rows[2]) == datetime(2026, 12, 29, 15, 0, tzinfo=timezone.utc)
    assert _utc(rows[3]) == datetime(2026, 12, 31, tzinfo=timezone.utc)
    assert rows[4] is None
    assert _utc(rows[5]) == datetime(2026, 11, 15, tzinfo=timezone.utc)
    assert note == "keep-me" and note_after == "keep-me"
    assert "expires_at" not in columns
    assert backfill_delivery_expirations  # imported so the migration's call stays covered


def test_reaper_does_not_import_the_job_unless_its_flag_is_on():
    reaper = (BACKEND / "reaper.py").read_text()
    retention = (BACKEND / "delivery_retention.py").read_text()
    flag = reaper.index("DELIVERY_EXPIRY_JOB_ENABLED")
    assert reaper.index("from delivery_expiry import maybe_run_from_reaper") > flag
    assert "delivery_expiry" not in retention


def test_manual_script_cannot_apply_without_the_flag_or_during_quiet_hours(monkeypatch):
    script_path = BACKEND / "scripts/delivery_expiry_dry_run.py"
    spec_name = "delivery_expiry_dry_run"
    import importlib.util
    spec = importlib.util.spec_from_file_location(spec_name, script_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setattr(sys, "argv", ["delivery_expiry_dry_run.py"])
    assert module.main() == 1
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("DELIVERY_EXPIRY_DELETE_ENABLED", raising=False)
    monkeypatch.setattr(sys, "argv", ["delivery_expiry_dry_run.py", "--apply"])
    assert module.main() == 2
    monkeypatch.setenv("DELIVERY_EXPIRY_DELETE_ENABLED", "1")
    monkeypatch.setattr(sys, "argv", ["delivery_expiry_dry_run.py", "--apply", "--ignore-quiet-hours"])
    assert module.main() == 2


def test_delivery_model_does_not_store_download_identity():
    from database import Delivery
    names = set(Delivery.__table__.columns.keys())
    assert {"expires_at", "download_count", "first_downloaded_at", "last_downloaded_at", "removal_reason"} <= names
    assert not any("ip" in name or "user_agent" in name or "token" in name for name in names)
