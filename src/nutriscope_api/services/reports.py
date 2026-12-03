"""Service des signalements (NSP-7) : la seule écriture de l'API.

Un utilisateur signale un produit absent du catalogue ou une fiche incohérente ; le signalement est
rangé dans la table ``product_reports`` (migration ``0002``), à relire par l'équipe data. Aucune donnée
personnelle n'est enregistrée : ni compte, ni adresse IP, seulement le code, le type et le message.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from nutriscope.db.models import ProductReport


def create_report(session: Session, *, code: str, kind: str, message: str | None) -> dict[str, Any]:
    """Enregistre le signalement et le renvoie (champs de ``ReportDTO``)."""
    report = ProductReport(product_code=code, kind=kind, message=(message or "").strip() or None)
    session.add(report)
    session.commit()
    return {"id": report.id, "code": report.product_code, "type": report.kind, "message": report.message,
            "cree_le": report.created_at}
