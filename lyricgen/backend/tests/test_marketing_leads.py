from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from database import SalesLead
from marketing import CreateLeadRequest, persist_lead


def test_concurrent_replay_has_one_notification_owner(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/leads.db")
    SalesLead.__table__.create(engine)
    payload = dict(name="Demo", email="demo@example.org", idempotency_key=uuid4(),
                   modality="studio", entry_page="/labels", language="en", source="google")

    def send(_):
        with Session(engine) as db:
            row, owner = persist_lead(db, CreateLeadRequest(**payload), None)
            return row.id, owner

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(send, range(3)))
    assert len({row for row, _ in results}) == 1
    assert sum(owner for _, owner in results) == 1
    with Session(engine) as db:
        with pytest.raises(HTTPException) as exc:
            persist_lead(db, CreateLeadRequest(**{**payload, "message": "changed"}), None)
        assert exc.value.status_code == 409
        for _ in range(2):
            _, created = persist_lead(db, CreateLeadRequest(name="Legacy", email="legacy@example.org"), None)
            assert created


def test_attribution_rejects_personal_or_secret_data():
    with pytest.raises(ValidationError):
        CreateLeadRequest(name="Demo", email="a@b.com", entry_page="/?reset_password=secret")


def test_public_actions_are_aggregate_counters(tmp_path):
    from database import MarketingCount
    from marketing import PublicInteraction, count_interaction

    engine = create_engine(f"sqlite:///{tmp_path}/counts.db")
    MarketingCount.__table__.create(engine)
    with Session(engine) as db:
        event = PublicInteraction(action="draft_prepared", page="/labels")
        count_interaction(db, event)
        count_interaction(db, event)
        assert db.query(MarketingCount).one().total == 2
        with pytest.raises(ValidationError):
            PublicInteraction(action="lead_received", page="/labels")
