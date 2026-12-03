"""Santé, latence, métriques Prometheus et documentation OpenAPI."""

from __future__ import annotations

from api_fakes import NUTELLA, down_engine


def test_liveness(client):
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_ok(client):
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_readiness_degraded_when_database_down(app_factory, substitution_engine):
    client = app_factory(substitution=substitution_engine, engine=down_engine())
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["database"] is False


def test_readiness_degraded_without_substitution(app_factory):
    response = app_factory(substitution=None).get("/health/ready")
    assert response.status_code == 503
    assert response.json()["substitution"] is False


def test_readiness_reports_the_prediction_model_without_degrading(app_factory, substitution_engine):
    response = app_factory(substitution=substitution_engine, predictor=None).get("/health/ready")
    assert response.status_code == 200                      # sans modèle, les scores officiels restent servis
    assert response.json()["prediction"] is False


def test_duration_header_and_latency_summary(client):
    response = client.get(f"/api/v1/products/{NUTELLA}")
    assert float(response.headers["X-Duration-ms"]) >= 0
    summary = client.get("/health/latency").json()
    routes = {(row["method"], row["route"]) for row in summary}
    assert ("GET", "/api/v1/products/{code}") in routes      # le gabarit, pas le code-barres


def test_prometheus_metrics(client):
    client.get(f"/api/v1/products/{NUTELLA}")
    client.post("/api/v1/assistant", json={"question": "Bonjour"})
    response = client.get("/metrics")
    assert response.status_code == 200
    # Noms lus par monitoring/prometheus/alerts.yml et le tableau de bord Grafana : ne pas les renommer
    for name in ("http_requests_total", "http_request_duration_seconds", "llm_request_duration_seconds",
                 "llm_requests_in_progress", "llm_generated_tokens_total", "llm_requests_total"):
        assert name in response.text
    assert 'path="/api/v1/products/{code}"' in response.text
    assert NUTELLA not in response.text


def test_openapi_documents_errors(client):
    schema = client.get("/openapi.json").json()
    product = schema["paths"]["/api/v1/products/{code}"]["get"]
    assert {"200", "404", "422", "503"} <= set(product["responses"])
    assert "/api/v1/assistant" in schema["paths"]
    assert "/metrics" not in schema["paths"]


def test_root_redirects_to_docs(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code in (302, 307)
    assert response.headers["location"] == "/docs"
