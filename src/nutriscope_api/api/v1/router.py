"""Le routeur de la version 1 : il assemble les routeurs de chaque ressource sous ``/api/v1``.

Une API vit longtemps et ses clients (l'appli du TP 24, d'autres équipes) ne se mettent pas
tous à jour en même temps. Le jour où une route doit changer de forme, on crée ``/api/v2`` à
côté, et ``/api/v1`` continue de répondre le temps que tout le monde migre.

Les sondes de santé et ``/metrics`` ne sont pas versionnées : elles sont déclarées à la racine
(``main.py``), là où les attendent le healthcheck de compose et Prometheus.
"""

from __future__ import annotations

from fastapi import APIRouter

from nutriscope_api.api.v1.routers import assistant, products, reports

v1_router = APIRouter(prefix="/api/v1")
for resource_router in (products.router, assistant.router, reports.router):
    v1_router.include_router(resource_router)
