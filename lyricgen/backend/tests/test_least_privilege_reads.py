"""Lecturas que el rol de solo privilegio de staging no puede hacer.

El rol de deliveries/peer tiene SELECT en `deliveries`,
`delivery_change_requests` y en las columnas (id, username) de `users`.
No puede leer el resto de `users` ni `jobs` / `ai_provenance`.

* La pestaña Resueltos lista el username del resolver sin seleccionar la
  fila entera de `users`.
* Si la base peer falla, los costos responden 200 con `peer_unavailable`
  y no persisten un resultado a medias. Calibrar tarifas no escribe.
"""
import logging
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from sqlalchemy.exc import OperationalError, ProgrammingError

from tests.conftest import auth

PEER_URL = (
    "postgresql://peeruser:peer-secret-should-not-leak@db.internal:5432/prod"
)


class _RaisingQuery:
    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if name in {"all", "scalar", "one", "one_or_none", "first", "count"}:
            return self._boom
        return lambda *args, **kwargs: self

    def __iter__(self):
        self._boom()
        return iter(())

    def _boom(self, *args, **kwargs):
        raise OperationalError(
            "SELECT jobs",
            {},
            Exception(f"permission denied for table jobs {PEER_URL}"),
        )


class _RaisingSession:
    def __init__(self, events):
        self.events = events

    def query(self, *entities, **kwargs):
        return _RaisingQuery()

    def rollback(self):
        self.events.append("rollback")

    def close(self):
        self.events.append("close")


@contextmanager
def _failing_peer():
    events = []
    session = _RaisingSession(events)
    try:
        yield session
    finally:
        session.close()
        _failing_peer.events = events


def _assert_peer_degraded(body, events):
    assert body["peer_unavailable"] is True
    assert "rollback" in events
    assert events.index("rollback") < events.index("close")


def _assert_log_has_no_secret(caplog):
    records = [record for record in caplog.records if record.name == "genly.database"]
    blob = " ".join(record.getMessage() for record in records)
    assert blob
    assert "peer-secret-should-not-leak" not in blob
    assert "postgresql://" not in blob
    assert "db.internal" not in blob
    assert "OperationalError" in blob


@pytest.mark.parametrize("path", [
    "/admin/cost/unit-economics?period=2019-06",
    "/admin/cost/reconcile?period=2019-06",
    "/admin/cost/umg",
    "/admin/cost/business",
])
def test_cost_reads_degrade_when_peer_denies_jobs(
    client, admin_token, monkeypatch, caplog, path,
):
    import database

    monkeypatch.setattr(database, "scoped_peer_db", _failing_peer)
    with caplog.at_level(logging.WARNING, logger="genly.database"):
        response = client.get(path, headers=auth(admin_token))
    assert response.status_code == 200, response.text
    body = response.json()
    _assert_peer_degraded(body, _failing_peer.events)
    if path.startswith("/admin/cost/unit-economics") or path.startswith("/admin/cost/reconcile"):
        assert body["counted_environments"] == 1
    else:
        assert body["single_environment"] is True
        assert "permisos o conexión" in body["warning"]
    _assert_log_has_no_secret(caplog)


def test_calibrate_rates_does_not_persist_when_peer_read_fails(
    client, admin_token, db, monkeypatch, caplog,
):
    import billing_sources
    import database
    import rate_calibration
    from database import CostSnapshot

    period = "2020-01"
    stored = []

    def _store(*args, **kwargs):
        stored.append(True)
        raise AssertionError("una lectura peer fallida no puede guardar tarifas")

    monkeypatch.setattr(database, "scoped_peer_db", _failing_peer)
    monkeypatch.setattr(
        billing_sources, "fetch_gcp",
        lambda _period: billing_sources.SourceCost(
            "gcp", period, amount_usd=10.0, status="ok",
            breakdown=[{"service": "Vertex AI", "sku": "Veo", "cost": 10.0}],
        ),
    )
    monkeypatch.setattr(rate_calibration, "store_rates", _store)
    before = db.query(CostSnapshot).filter(
        CostSnapshot.period == period,
        CostSnapshot.source == "rate_calibration",
    ).count()

    with caplog.at_level(logging.WARNING, logger="genly.database"):
        response = client.post(
            f"/admin/cost/calibrate-rates?period={period}",
            headers=auth(admin_token),
        )
    assert response.status_code == 200, response.text
    body = response.json()
    _assert_peer_degraded(body, _failing_peer.events)
    assert body["calibrated"] is False
    assert body["stored"] is False
    assert stored == []
    db.rollback()
    assert db.query(CostSnapshot).filter(
        CostSnapshot.period == period,
        CostSnapshot.source == "rate_calibration",
    ).count() == before
    _assert_log_has_no_secret(caplog)


def test_background_mix_degrades_when_peer_cannot_read_jobs(
    client, admin_token, db, monkeypatch, caplog,
):
    import database
    from database import Delivery

    monkeypatch.delenv("SUPER_ADMIN_USERS", raising=False)
    monkeypatch.setattr(database, "scoped_peer_db", _failing_peer)
    job_id = uuid.uuid4().hex[:12]
    when = datetime(2026, 10, 2, tzinfo=timezone.utc)
    delivery = Delivery(
        job_id=job_id, label="Campaña", file_types=["video"],
        artist_snapshot="Artista", song_title_snapshot="Tema",
        tenant_snapshot="universal_music", added_by_user_id=1,
        added_at=when, portal_id="argentina",
    )
    db.add(delivery)
    db.commit()
    delivery_id = delivery.id
    try:
        with caplog.at_level(logging.WARNING, logger="genly.database"):
            response = client.get(
                "/admin/finance/background-mix", headers=auth(admin_token),
            )
        assert response.status_code == 200, response.text
        body = response.json()
        _assert_peer_degraded(body, _failing_peer.events)
        assert body["jobs_from_peer"] == 0
        assert body["single_environment"] is True
        _assert_log_has_no_secret(caplog)
    finally:
        db.rollback()
        db.query(Delivery).filter(Delivery.id == delivery_id).delete()
        db.commit()


def test_resolved_change_requests_select_only_id_and_username(
    client, admin_token, admin_user_id, db,
):
    """SELECT de la fila entera de users es permission denied.

    El listado resuelto tiene que seguir devolviendo `resolved_by` con el
    mismo shape (username o null) leyendo sólo id y username.
    """
    from database import Delivery, DeliveryChangeRequest, SessionLocal, User, get_deliveries_db
    from main import app

    when = datetime(2026, 10, 3, tzinfo=timezone.utc)
    job_id = uuid.uuid4().hex[:12]
    delivery = Delivery(
        job_id=job_id, label="Campaña", file_types=["video"],
        artist_snapshot="Artista LP", song_title_snapshot="Tema LP",
        tenant_snapshot="universal_music", added_by_user_id=admin_user_id,
        added_at=when, portal_id="argentina",
    )
    db.add(delivery)
    db.flush()
    request = DeliveryChangeRequest(
        delivery_id=delivery.id,
        comment="subir la tipografía",
        submitted_at=when,
        updated_at=when,
        resolved_at=when,
        resolved_by_user_id=admin_user_id,
        resolution_note="listo",
    )
    db.add(request)
    db.commit()
    request_id = request.id
    delivery_id = delivery.id

    class _Guarded:
        def __init__(self, session):
            self._session = session
            self.user_selects = []

        def query(self, *entities, **kwargs):
            if any(_forbidden_user_column(entity) for entity in entities):
                raise ProgrammingError(
                    "SELECT users",
                    {},
                    Exception("permission denied for table users"),
                )
            if entities and all(
                getattr(entity, "class_", None) is User for entity in entities
            ):
                self.user_selects.append(tuple(entity.key for entity in entities))
            return self._session.query(*entities, **kwargs)

        def __getattr__(self, name):
            return getattr(self._session, name)

    guard = _Guarded(None)

    def _override():
        session = SessionLocal()
        wrapped = _Guarded(session)
        guard.user_selects = wrapped.user_selects
        try:
            yield wrapped
        finally:
            session.close()

    app.dependency_overrides[get_deliveries_db] = _override
    try:
        response = client.get(
            "/admin/change-requests?status=resolved",
            headers=auth(admin_token),
        )
        assert response.status_code == 200, response.text
        body = response.json()
        item = next(row for row in body["items"] if row["id"] == request_id)
        assert item["resolved_by"] == "admin"
        assert item["resolution_note"] == "listo"
        assert item["resolved_at"] is not None
        assert guard.user_selects == [("id", "username")]
        assert "delivery" in item and item["delivery"]["artist"] == "Artista LP"
    finally:
        app.dependency_overrides.pop(get_deliveries_db, None)
        db.rollback()
        db.query(DeliveryChangeRequest).filter(
            DeliveryChangeRequest.id == request_id,
        ).delete()
        db.query(Delivery).filter(Delivery.id == delivery_id).delete()
        db.commit()


def _forbidden_user_column(entity):
    from database import User

    if entity is User:
        return True
    parent = getattr(entity, "class_", None)
    key = getattr(entity, "key", None)
    return parent is User and key not in {"id", "username"}
