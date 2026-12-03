"""DTO partagés par plusieurs routes : le format d'erreur et la santé.

**DTO** (*Data Transfer Object*) : un modèle Pydantic qui transporte les données entre le JSON
et les services. En entrée, il valide (422 détaillé si le JSON est faux) ; en sortie
(``response_model``), il filtre ce qui sort et documente la réponse dans Swagger.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ErrorDTO(BaseModel):
    """Le format de toutes les erreurs métier (voir ``core/errors.py``)."""

    detail: str = Field(examples=["Produit 3017620422003 introuvable"])
    code: str = Field(examples=["not_found"])


def error_responses(*codes: int) -> dict:
    """Raccourci pour documenter les erreurs d'une route : ``responses=error_responses(404, 503)``."""
    labels = {404: "Produit introuvable", 422: "Paramètre invalide ou demande sans sens métier",
              503: "Dépendance indisponible (base, modèle, index) : réessayer plus tard"}
    return {code: {"model": ErrorDTO, "description": labels.get(code, "Erreur")} for code in codes}


class ReadinessDTO(BaseModel):
    status: Literal["ok", "degraded"]
    version: str = Field(examples=["0.6.0"])
    environment: str = Field(examples=["dev"])
    database: bool = Field(description="La base PostgreSQL répond à ``SELECT 1``")
    substitution: bool = Field(description="Le moteur de substitution est chargé")
    prediction: bool = Field(default=False, description="Le modèle de Nutri-Score est chargé (sans lui, les produits "
                                                        "sans Nutri-Score n'ont pas d'estimation ; l'API reste « ok »)")


class LatencyDTO(BaseModel):
    method: str = Field(examples=["GET"])
    route: str = Field(examples=["/api/v1/products/{code}"])
    calls: int
    median_ms: float
    p95_ms: float
