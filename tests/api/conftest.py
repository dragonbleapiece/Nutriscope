"""Fixtures des tests de l'API : ni PostgreSQL, ni modèle, ni index requis.

1. **Une application par test**, construite avec ``create_app(Settings(...))`` : les tests ne lisent
   pas le ``.env`` et ne touchent à aucun service réel.
2. **Une base SQLite en mémoire** (``make_engine``), créée à partir des classes ORM et remplie avec
   les lignes d'exemple : les requêtes du service y passent vraiment. ``down_engine`` simule une
   base arrêtée.
3. **Un faux moteur de substitution** et **un faux assistant**, branchés par les fabriques de
   ``create_app``. Les tests vérifient *notre* code (routes, erreurs, documentation), pas le modèle.

Les métriques Prometheus sont globales au processus : les compteurs s'accumulent d'un test à
l'autre, on ne vérifie donc que la présence des séries, jamais une valeur exacte.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from api_fakes import ROWS, FakeAssistant, FakePredictor, FakeSubstitutionEngine, make_engine
from nutriscope_api.core.config import Settings
from nutriscope_api.main import create_app


# --- Fixtures -----------------------------------------------------------------------------------

@pytest.fixture()
def settings() -> Settings:
    return Settings(environment="test", log_level="WARNING", db_password="test", substitutes_max=5)


@pytest.fixture()
def fake_db():
    engine = make_engine(ROWS)
    yield engine
    engine.dispose()


@pytest.fixture()
def substitution_engine() -> FakeSubstitutionEngine:
    return FakeSubstitutionEngine()


@pytest.fixture()
def assistant() -> FakeAssistant:
    return FakeAssistant()


@pytest.fixture()
def predictor() -> FakePredictor:
    return FakePredictor()


@pytest.fixture()
def client(settings, fake_db, substitution_engine, assistant, predictor):
    """Un client HTTP sur une application neuve ; ``with`` déclenche le cycle de vie (démarrage, arrêt)."""
    app = create_app(settings, substitution_factory=lambda _: substitution_engine,
                     assistant_factory=lambda _: assistant, predictor_factory=lambda _: predictor)
    with TestClient(app) as test_client:
        app.state.engine = fake_db  # après le démarrage : remplace l'Engine PostgreSQL (qui n'a rien ouvert) par la base SQLite
        yield test_client


@pytest.fixture()
def app_factory(settings, fake_db):
    """Pour les tests qui veulent leur propre moteur, leur propre assistant ou une base arrêtée."""

    def build(*, substitution: Any = None, assistant_factory=None, engine: Engine | None = None,
              predictor: Any = None) -> TestClient:
        app = create_app(settings, substitution_factory=lambda _: substitution,
                         assistant_factory=assistant_factory or (lambda _: FakeAssistant()),
                         predictor_factory=lambda _: predictor)
        test_client = TestClient(app)
        test_client.__enter__()
        app.state.engine = engine or fake_db
        return test_client

    clients: list[TestClient] = []

    def tracked(**kwargs) -> TestClient:
        test_client = build(**kwargs)
        clients.append(test_client)
        return test_client

    yield tracked
    for test_client in clients:
        test_client.__exit__(None, None, None)
