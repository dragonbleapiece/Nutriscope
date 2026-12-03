"""DTO des signalements (NSP-7) : un produit absent du catalogue, ou une fiche incohérente."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from nutriscope.db.models import REPORT_MESSAGE_MAX_LENGTH
from nutriscope_api.schemas.products import BARCODE_PATTERN, EXAMPLE_CODE

ReportKind = Literal["produit_manquant", "incoherence"]


class ReportCreateDTO(BaseModel):
    code: str = Field(pattern=BARCODE_PATTERN, description="Code-barres EAN-8, UPC-A ou EAN-13",
                      examples=[EXAMPLE_CODE])
    type: ReportKind = Field(description="``produit_manquant`` (introuvable) ou ``incoherence`` (fiche fausse)",
                             examples=["incoherence"])
    message: str | None = Field(default=None, max_length=REPORT_MESSAGE_MAX_LENGTH,
                                description="Précision facultative. Ne pas y écrire de donnée personnelle.",
                                examples=["Le sel indiqué semble 10 fois trop bas"])


class ReportDTO(ReportCreateDTO):
    id: int = Field(examples=[1])
    cree_le: datetime
