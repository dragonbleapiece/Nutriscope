"""Route des signalements (NSP-7) : enregistrement, validation, base arrêtée."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from api_fakes import NUTELLA, UNKNOWN, down_engine
from nutriscope.db.models import ProductReport

URL = "/api/v1/reports"


def test_report_is_saved(client, fake_db):
    response = client.post(URL, json={"code": NUTELLA, "type": "incoherence", "message": "  Sel trop bas  "})
    assert response.status_code == 201
    body = response.json()
    assert (body["code"], body["type"], body["message"]) == (NUTELLA, "incoherence", "Sel trop bas")
    with Session(fake_db) as session:
        saved = session.scalars(select(ProductReport)).one()
    assert (saved.id, saved.product_code, saved.kind) == (body["id"], NUTELLA, "incoherence")


def test_missing_product_can_be_reported_without_message(client):
    response = client.post(URL, json={"code": UNKNOWN, "type": "produit_manquant"})
    assert response.status_code == 201
    assert response.json()["message"] is None


@pytest.mark.parametrize("payload", [
    {"code": "abc", "type": "incoherence"},
    {"code": NUTELLA, "type": "autre"},
    {"code": NUTELLA, "type": "incoherence", "message": "x" * 501},
    {"type": "incoherence"},
])
def test_invalid_report_is_422(client, payload):
    assert client.post(URL, json=payload).status_code == 422


def test_report_with_database_down_is_503(app_factory):
    client = app_factory(engine=down_engine())
    assert client.post(URL, json={"code": NUTELLA, "type": "incoherence"}).status_code == 503
