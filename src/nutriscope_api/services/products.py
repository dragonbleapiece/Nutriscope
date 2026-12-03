"""Service du catalogue : la fiche produit et son Nutri-Score, lus dans PostgreSQL.

Toute la logique « produit » est ici : les routes reçoivent un code, appellent une fonction de
ce module et renvoient un DTO. Les requêtes passent par l'ORM SQLAlchemy (``nutriscope.db.models``) :
``select(Product)`` et des conditions Python, jamais de SQL écrit à la main ni de concaténation
de chaînes. Les valeurs sont toujours envoyées en paramètres liés.

La fiche est construite par ``nutriscope.catalog.build_fiche``, la même fonction que pour les
outils de l'assistant : une seule définition de « fiche produit » dans tout le projet.
``Product.to_row`` ramène l'objet à la ligne à plat qu'elle attend.

Chaque fonction reçoit une ``Session`` (``api/deps.py``), qui n'emprunte une connexion qu'à la
première requête. Une base injoignable lève ``OperationalError``, traduite en 503 par
``core/errors.py``.

Exemple ::

    get_product(session, "3017620422003")["nutriscore"]   # 'E'
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select, union
from sqlalchemy.orm import Session

from nutriscope.catalog import EXTRA_NUTRIENTS, build_fiche, code_variants, normalize_text, to_number
from nutriscope_api.core.errors import NotFoundError
from nutriscope_api.services.prediction import with_estimate
from nutriscope.db.models import Brand, Product, Score, products_brands

# Composantes du Nutri-Score : ce qui ajoute des points (à limiter) et ce qui en retire (à favoriser)
NEGATIVE_COMPONENTS = ("kcal", "satures", "sucres", "sel")
POSITIVE_COMPONENTS = ("fibres", "proteines")
# En dessous de 3 caractères, l'index trigramme ne sert pas : parcours complet du catalogue (≈ 8 s mesurées)
MIN_SEARCH_LENGTH = 3


def find_row(session: Session, code: str) -> dict[str, Any]:
    """La ligne du produit (noms de colonnes de la base), ou ``NotFoundError``.

    Un UPC-A à 12 chiffres est aussi cherché sous sa forme EAN-13 (précédé d'un zéro), et inversement ;
    si les deux formes existent, le code exact passe en premier.
    """
    query = (select(Product)
             .where(Product.code.in_(code_variants(code)))
             .order_by((Product.code == code).desc())
             .limit(1))
    product = session.scalars(query).first()
    if product is None:
        raise NotFoundError(f"Produit {code} introuvable dans le catalogue")
    return product.to_row()


def name_condition(text: str):
    """Le nom ou une marque du produit contient ``text``, casse et accents ignorés.

    Les deux côtés passent par ``normalize_text`` : la fonction SQL de la base (``db/sql_objects.py``) et sa
    jumelle Python (``nutriscope.catalog``) retirent exactement les mêmes accents : « pate » trouve « Pâte ».
    ``autoescape`` : un ``%`` ou un ``_`` saisi par l'utilisateur est cherché tel quel, pas comme joker SQL.

    Mesuré sur la base complète (≈ 1 M produits) : l'**union** des deux recherches laisse chacune utiliser son
    index trigramme (``idx_product_name_search``, ``idx_brand_name_search``) et répond en ≈ 0,3 s ; un ``OR``
    entre le nom et la marque force un parcours complet (≈ 3,3 s). La dénomination (``generic_name``) n'est
    pas cherchée : non indexée, elle coûte ≈ 0,7 s et elle est vide dans le catalogue chargé.
    """
    needle = normalize_text(text)
    by_name = select(Product.code).where(func.normalize_text(Product.name).contains(needle, autoescape=True))
    by_brand = (select(products_brands.c.product_code).join(Brand)
                .where(func.normalize_text(Brand.name).contains(needle, autoescape=True)))
    return Product.code.in_(union(by_name, by_brand))


def list_products(session: Session, *, limit: int, offset: int, nutriscore: str | None = None,
                  rayon: str | None = None, q: str | None = None, predictor: Any = None,
                  min_confidence: float = 0.5) -> dict[str, Any]:
    """Une page du catalogue, triée par code-barres (champs de ``ProductPageDTO``).

    ``total`` compte tous les produits qui passent les filtres, pas seulement ceux de la page.
    Un filtre absent n'ajoute aucune condition. ``q`` cherche dans le nom et les marques (``name_condition``).
    """
    conditions = []
    if q and q.strip():
        conditions.append(name_condition(q.strip()))
    if nutriscore:
        # EXISTS sur la table score : ne gêne pas le LEFT JOIN qui charge le score de chaque produit
        conditions.append(Product.score.has(Score.nutriscore_grade == nutriscore.lower()))
    if rayon:
        conditions.append(Product.pnns_group_1 == rayon)

    total = session.scalar(select(func.count()).select_from(Product).where(*conditions))
    page = session.scalars(select(Product).where(*conditions)
                           .order_by(Product.code).limit(limit).offset(offset)).all()
    return {"total": total, "limit": limit, "offset": offset,
            "produits": [with_estimate(build_fiche(row := product.to_row()), row, predictor, min_confidence)
                         for product in page]}


def get_product(session: Session, code: str, predictor: Any = None, min_confidence: float = 0.5) -> dict[str, Any]:
    """La fiche produit (champs de ``ProductDTO``), liste d'ingrédients comprise.

    Sans Nutri-Score officiel, la lettre est estimée par le modèle (``services/prediction.py``).
    """
    row = find_row(session, code)
    return with_estimate(build_fiche(row, ingredients=True), row, predictor, min_confidence)


def get_score(session: Session, code: str, predictor: Any = None, min_confidence: float = 0.5) -> dict[str, Any]:
    """Le Nutri-Score du produit et ses composantes (champs de ``ScoreDTO``).

    Sans Nutri-Score officiel, la lettre est estimée par le modèle ; les points (``score_nutriscore``)
    restent ``null`` : le modèle prédit une lettre, pas un barème.
    """
    row = find_row(session, code)
    fiche = with_estimate(build_fiche(row), row, predictor, min_confidence)
    nutrients = fiche["nutriments"]
    negative = {key: nutrients[key] for key in NEGATIVE_COMPONENTS}
    positive = {key: nutrients[key] for key in POSITIVE_COMPONENTS}
    positive["fruits_legumes_pct"] = to_number(row.get(EXTRA_NUTRIENTS["fruits_legumes_pct"]))
    return {
        "code": fiche["code"],
        "nom": fiche["nom"],
        "nutriscore": fiche["nutriscore"],
        "score_nutriscore": fiche["score_nutriscore"],
        "nova": fiche["nova"],
        "eco_score": row.get("environmental_score_grade"),
        "a_limiter": negative,
        "a_favoriser": positive,
        "donnees_incompletes": fiche["donnees_incompletes"],
        "nutriscore_source": fiche["nutriscore_source"],
        "confiance": fiche["confiance"],
    }
