"""Route des signalements (NSP-7) : un produit manquant ou une fiche incohérente.

Exemple ::

    curl -X POST http://127.0.0.1:8000/api/v1/reports -H "Content-Type: application/json" \\
         -d '{"code": "3017620422003", "type": "incoherence", "message": "Le sel semble trop bas"}'
"""

from __future__ import annotations

from fastapi import APIRouter, status

from nutriscope_api.api.deps import SessionDep
from nutriscope_api.schemas.common import error_responses
from nutriscope_api.schemas.reports import ReportCreateDTO, ReportDTO
from nutriscope_api.services import reports as report_service

router = APIRouter(prefix="/reports", tags=["reports"])


@router.post("", response_model=ReportDTO, status_code=status.HTTP_201_CREATED,
             summary="Signaler un produit manquant ou une incohérence", responses=error_responses(422, 503))
def post_report(report: ReportCreateDTO, session: SessionDep) -> ReportDTO:
    """Enregistre le signalement pour l'équipe data. Le produit n'a pas à exister dans le catalogue
    (``produit_manquant`` sert justement aux produits introuvables)."""
    return ReportDTO(**report_service.create_report(session, code=report.code, kind=report.type,
                                                    message=report.message))
