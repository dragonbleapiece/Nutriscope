"""Santé et mesures : ce que regardent la supervision et le healthcheck de compose.

Ces routes sont à la **racine** (pas sous ``/api/v1``) : compose sonde ``/health/live``, et les
sondes ne changent pas de version avec l'API.

- ``GET /health/live`` : le processus répond (liveness) ;
- ``GET /health/ready`` : la base répond et le moteur de substitution est chargé (readiness), 503 sinon ;
- ``GET /health/latency`` : médiane et p95 par route, mesurées par le middleware de ``main.py``.

L'assistant n'est pas dans la readiness : il est construit à la première question, et son
indisponibilité ne doit pas retirer du service les routes produits.
"""

from __future__ import annotations

import statistics

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from nutriscope_api import __version__
from nutriscope_api.schemas.common import LatencyDTO, ReadinessDTO

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", summary="Le processus répond-il ?")
def live() -> dict:
    return {"status": "ok"}


@router.get("/ready", response_model=ReadinessDTO, summary="L'API peut-elle servir les produits ?",
            responses={503: {"model": ReadinessDTO, "description": "Une dépendance manque"}})
def ready(request: Request):
    state = request.app.state
    try:
        with state.engine.connect() as connection:
            database = connection.execute(text("SELECT 1")).scalar() == 1
    except Exception:  # noqa: BLE001  (on veut répondre quoi qu'il arrive à la base)
        database = False
    substitution = state.substitution_engine is not None
    ok = database and substitution
    body = ReadinessDTO(status="ok" if ok else "degraded", version=__version__,
                        environment=state.settings.environment, database=database, substitution=substitution,
                        prediction=state.nutriscore_predictor is not None)
    return JSONResponse(body.model_dump(), status_code=200 if ok else 503)


def percentile(sorted_values: list[float], fraction: float) -> float:
    """La valeur sous laquelle tombe ``fraction`` des mesures (liste déjà triée)."""
    return sorted_values[min(len(sorted_values) - 1, round(fraction * (len(sorted_values) - 1)))]


@router.get("/latency", response_model=list[LatencyDTO], summary="Temps de réponse par route (médiane et p95, en ms)")
def latency(request: Request) -> list[LatencyDTO]:
    """Résumé des mesures depuis le démarrage (les 5 000 dernières requêtes)."""
    durations: dict[tuple[str, str], list[float]] = {}
    for measurement in list(request.app.state.measurements):
        key = (measurement["method"], measurement["route"])
        durations.setdefault(key, []).append(measurement["duration_ms"])
    summary = []
    for (method, route), values in sorted(durations.items()):
        values.sort()
        summary.append(LatencyDTO(method=method, route=route, calls=len(values),
                                  median_ms=round(statistics.median(values), 1),
                                  p95_ms=round(percentile(values, 0.95), 1)))
    return summary
