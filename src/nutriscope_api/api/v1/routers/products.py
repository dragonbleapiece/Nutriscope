"""Routes des produits : fiche, Nutri-Score expliqué, substituts.

Forme de chaque route : recevoir (paramètres validés, dépendances) → appeler **une** fonction
du service → renvoyer un DTO. Aucune règle métier ici, et aucun ``HTTPException`` : les
services lèvent des erreurs métier, traduites par ``core/errors.py``.

Les routes sont déclarées avec ``def`` (et non ``async def``) : la base et le moteur sont des
appels bloquants, que FastAPI exécute alors dans un fil séparé sans bloquer les autres requêtes.

Exemples ::

    curl "http://127.0.0.1:8000/api/v1/products?limit=20&offset=40&nutriscore=A"
    curl "http://127.0.0.1:8000/api/v1/products?q=nutella"
    curl http://127.0.0.1:8000/api/v1/products/3017620422003
    curl http://127.0.0.1:8000/api/v1/products/3017620422003/score
    curl "http://127.0.0.1:8000/api/v1/products/3017620422003/substitutes?n=5"
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query

from nutriscope_api.api.deps import PredictorDep, SessionDep, SettingsDep, SubstitutionDep
from nutriscope_api.core.errors import BusinessRuleError
from nutriscope_api.schemas.common import error_responses
from nutriscope_api.schemas.products import (BARCODE_PATTERN, EXAMPLE_CODE, Grade, ProductDTO, ProductPageDTO,
                                             ScoreDTO, SubstitutesDTO)
from nutriscope_api.services import products as product_service
from nutriscope_api.services.products import MIN_SEARCH_LENGTH
from nutriscope_api.services import substitution as substitution_service

router = APIRouter(prefix="/products", tags=["products"])

# Le code-barres est validé AVANT d'atteindre la base : « abc » ou « 123 » reçoivent un 422 explicite
Barcode = Annotated[str, Path(pattern=BARCODE_PATTERN, description="Code-barres EAN-8, UPC-A (12) ou EAN-13",
                              examples=[EXAMPLE_CODE])]

@router.get("", response_model=ProductPageDTO, summary="Liste des produits (paginée)",
            responses=error_responses(422, 503))
def get_products(
    session: SessionDep,
    settings: SettingsDep,
    predictor: PredictorDep,
    limit: int = Query(default=20, ge=1, le=100, description="Produits par page (100 au plus)"),
    offset: int = Query(default=0, ge=0, description="Nombre de produits à sauter"),
    nutriscore: Grade | None = Query(default=None, description="Ne garder qu'une lettre du Nutri-Score"),
    rayon: str | None = Query(default=None, max_length=100, description="Ne garder qu'un rayon (groupe PNNS 1)",
                              examples=["Sugary snacks"]),
    q: str | None = Query(default=None, min_length=MIN_SEARCH_LENGTH, max_length=100,
                          description="Texte cherché dans le nom ou la marque (casse et accents ignorés ; 3 caractères "
                                      "au moins, la taille d'un trigramme de l'index)", examples=["nutella"]),
) -> ProductPageDTO:
    """Le catalogue, page par page, trié par code-barres. Chaque produit a la même fiche que ``GET /products/{code}``.

    Paginée parce que le catalogue compte des milliers de produits : tout renvoyer d'un coup chargerait
    la base et le navigateur pour rien. Page suivante : ``offset + limit`` tant qu'il reste moins que ``total``.
    """
    return ProductPageDTO(**product_service.list_products(session, limit=limit, offset=offset,
                                                          nutriscore=nutriscore, rayon=rayon, q=q, predictor=predictor,
                                                          min_confidence=settings.prediction_min_confidence))


@router.get("/{code}", response_model=ProductDTO, summary="Fiche d'un produit",
            responses=error_responses(404, 422, 503))
def get_product(code: Barcode, session: SessionDep, settings: SettingsDep, predictor: PredictorDep) -> ProductDTO:
    """La fiche du produit : nom, marque, Nutri-Score, NOVA, rayon, labels et valeurs nutritionnelles pour 100 g.

    Une valeur inconnue vaut ``null``, jamais 0 ; ``donnees_incompletes`` le signale. Sans Nutri-Score officiel,
    la lettre est **estimée** par un modèle (``nutriscore_source: predit``, avec sa ``confiance``) ; sous le seuil
    de confiance, ou avec trop peu de nutriments, elle reste ``null`` (``donnees_insuffisantes``).
    """
    return ProductDTO(**product_service.get_product(session, code, predictor, settings.prediction_min_confidence))


@router.get("/{code}/score", response_model=ScoreDTO, summary="Nutri-Score expliqué d'un produit",
            responses=error_responses(404, 422, 503))
def get_score(code: Barcode, session: SessionDep, settings: SettingsDep, predictor: PredictorDep) -> ScoreDTO:
    """La lettre et les points du Nutri-Score, avec ses composantes : ce qui l'aggrave (``a_limiter`` : énergie,
    graisses saturées, sucres, sel) et ce qui l'améliore (``a_favoriser`` : fibres, protéines, fruits et légumes).

    Un produit connu sans Nutri-Score officiel répond 200 avec la lettre estimée (``nutriscore_source: predit``)
    ou ``nutriscore: null`` (``donnees_insuffisantes``) : ce n'est pas une erreur.
    """
    return ScoreDTO(**product_service.get_score(session, code, predictor, settings.prediction_min_confidence))


@router.get("/{code}/substitutes", response_model=SubstitutesDTO, summary="Substituts mieux notés",
            responses=error_responses(404, 422, 503))
def get_substitutes(
    code: Barcode,
    substitution: SubstitutionDep,
    settings: SettingsDep,
    n: int = Query(default=3, ge=1, description="Nombre maximal de substituts (borné par la configuration)"),
) -> SubstitutesDTO:
    """Des produits **du même rayon, mieux notés et nutritionnellement proches**, qui respectent les contraintes
    alimentaires du produit (vegan, sans gluten…). Classement : labels de qualité partagés, puis Nutri-Score,
    puis proximité.

    Une liste vide n'est pas une erreur (produit déjà classé A, ou rien d'assez proche). 422 : produit pour
    lequel la question n'a pas de sens (boisson alcoolisée, pas de Nutri-Score, valeurs incohérentes).
    """
    if n > settings.substitutes_max:
        raise BusinessRuleError(f"Au plus {settings.substitutes_max} substituts par appel")
    return SubstitutesDTO(**substitution_service.suggest(substitution, code, n))
