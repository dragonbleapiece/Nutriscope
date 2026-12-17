"""Objets des tests de l'API : base SQLite en mémoire, faux moteur de substitution, faux assistant,
et données d'exemple.

Dans un module à part (et pas dans ``conftest.py``) pour que les tests puissent les importer sans
ambiguïté avec ``tests/conftest.py``.
"""

from __future__ import annotations

import sqlite3
from typing import Any

import pandas as pd
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from nutriscope.catalog import normalize_text
from nutriscope.assistant.agent import AssistantAnswer, ToolTrace
from nutriscope.nutriscore_model import Prediction
from nutriscope.substitution import OUTPUT_COLUMNS, NotSubstitutableError, ProductNotFoundError
from nutriscope.db.models import IMAGE_COLUMNS, Base, Brand, Label, Nutrition, Product, Score

NUTELLA = "3017620422003"
UPC_PRODUCT = "012345678905"          # UPC-A à 12 chiffres, stocké en base sous sa forme EAN-13
NO_SCORE = "20000001"                 # EAN-8 sans ligne dans la table score
UNKNOWN = "3000000000000"
ALCOHOL = "3000000000017"             # connu du moteur, mais pas substituable
NUTELLA_IMAGE = "https://images.openfoodfacts.org/images/products/301/762/042/2003/front_fr.633.400.jpg"

ROWS = {
    NUTELLA: {
        "code": NUTELLA, "name": "Nutella", "quantity": "400 g", "pnns_group_1": "Sugary snacks",
        "pnns_group_2": "Sweets", "energy_100g": 2252, "energy_kcal_100g": 539, "fat_100g": 30.9,
        "saturated_fat_100g": 10.6, "carbohydrates_100g": 57.5, "sugars_100g": 56.3, "fiber_100g": None,
        "proteins_100g": 6.3, "salt_100g": 0.107, "fruits_vegetables_legumes_100g": None,
        "nutriscore": 26, "nutriscore_grade": "e", "nova_group": 4, "environmental_score_grade": "d",
        "brands": "ferrero", "labels": "en:no-gluten",
        "generic_name": "Pâte à tartiner aux noisettes et au cacao",
        "ingredients_text": "Sucre, huile de palme, noisettes 13 %, cacao maigre 7,4 %",
        "image_url": NUTELLA_IMAGE, "image_small_url": NUTELLA_IMAGE.replace(".400.", ".200."),
        "image_nutrition_small_url": "data/images/nutella.jpg",     # chemin local : pas un lien affichable
    },
    "0" + UPC_PRODUCT: {
        "code": "0" + UPC_PRODUCT, "name": "Peanut butter", "pnns_group_1": "Fat and sauces",
        "nutriscore": 10, "nutriscore_grade": "d", "brands": None, "labels": None,
    },
    NO_SCORE: {"code": NO_SCORE, "name": "Eau de source", "pnns_group_1": "Beverages", "brands": "cristaline"},
}


# --- Base de test ------------------------------------------------------------------------------

def _names(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def make_engine(rows: dict[str, dict[str, Any]]) -> Engine:
    """Une base SQLite en mémoire, aux tables de ``nutriscope.db.models``, remplie avec ``rows``.

    Les requêtes du service y passent vraiment (SQL généré par l'ORM), sans PostgreSQL. ``StaticPool`` :
    une seule connexion partagée, sinon chaque connexion verrait sa propre base vide ; et
    ``check_same_thread=False`` parce que FastAPI exécute les routes ``def`` dans un autre fil.
    Un produit sans valeur nutritionnelle (ou sans score) n'a pas de ligne ``nutrition`` (ou ``score``).
    """
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    # La fonction SQL normalize_text de PostgreSQL (db/sql_objects.py), remplacée par sa jumelle Python
    event.listen(engine, "connect", lambda connection, _: connection.create_function(
        "normalize_text", 1, lambda value: normalize_text(value or ""), deterministic=True))
    Base.metadata.create_all(engine)
    nutrition_columns = [column.name for column in Nutrition.__table__.columns if column.name != "product_code"]
    score_columns = [column.name for column in Score.__table__.columns if column.name != "product_code"]
    brands: dict[str, Brand] = {}
    labels: dict[str, Label] = {}
    with Session(engine) as session:
        for row in rows.values():
            product = Product(code=row["code"], name=row.get("name"), quantity=row.get("quantity"),
                              generic_name=row.get("generic_name"), ingredients_text=row.get("ingredients_text"),
                              pnns_group_1=row["pnns_group_1"], pnns_group_2=row.get("pnns_group_2"),
                              **{column: row.get(column) for column in IMAGE_COLUMNS})
            if any(column in row for column in nutrition_columns):
                product.nutrition = Nutrition(**{column: row.get(column) for column in nutrition_columns})
            if any(column in row for column in score_columns):
                product.score = Score(**{column: row.get(column) for column in score_columns})
            product.brands = [brands.setdefault(name, Brand(name=name)) for name in _names(row.get("brands"))]
            product.labels = [labels.setdefault(name, Label(name=name)) for name in _names(row.get("labels"))]
            session.add(product)
        session.commit()
    return engine


def down_engine() -> Engine:
    """Un ``Engine`` dont chaque connexion échoue, comme un PostgreSQL arrêté (``OperationalError``)."""

    def refuse() -> sqlite3.Connection:
        raise sqlite3.OperationalError("connection refused (faux)")

    return create_engine("sqlite://", creator=refuse)


# --- Faux moteur de substitution -----------------------------------------------------------------

class FakeSubstitutionEngine:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []
        self.known = {NUTELLA}

    def suggest(self, code: str, n: int = 3) -> pd.DataFrame:
        self.calls.append((code, n))
        if code == ALCOHOL:
            raise NotSubstitutableError(f"{code}: no Nutri-Score substitution for Alcoholic beverages")
        if code not in self.known:
            raise ProductNotFoundError(code)
        rows = [
            {"rank": 1, "code": "3175681105393", "product_name": "Pâte à tartiner noisettes", "brands": "jardin bio",
             "nutriscore_grade": "c", "distance": 0.4213, "labels": "organic", "shared_labels": 0},
            {"rank": 2, "code": "3000000000024", "product_name": float("nan"), "brands": float("nan"),
             "nutriscore_grade": "d", "distance": 0.9, "labels": "", "shared_labels": 0},
        ]
        return pd.DataFrame(rows[:n], columns=list(OUTPUT_COLUMNS))


# --- Faux assistant ----------------------------------------------------------------------------

class FakePredictor:
    """Faux modèle de Nutri-Score : rend la prédiction prévue pour chaque code (``None`` : trop peu de données)."""

    def __init__(self, predictions: dict[str, Prediction | None] | None = None) -> None:
        self.predictions = predictions or {}
        self.calls: list[str] = []
        self.metadata = {"model": "fake"}

    def predict(self, row: dict[str, Any]) -> Prediction | None:
        self.calls.append(row["code"])
        return self.predictions.get(row["code"])


class FakeConfig:
    chat_model = "fake-model"


class FakeAssistant:
    """Imite ``Assistant.ask`` : ``outcome`` fixe l'issue (``"error: ..."`` simule un modèle arrêté)."""

    config = FakeConfig()

    def __init__(self, outcome: str = "answered") -> None:
        self.outcome = outcome
        self.calls: list[tuple[str, list]] = []
        self.images: list[bytes | None] = []

    def ask(self, question: str, history: list | None = None, image: bytes | None = None,
            **_: Any) -> AssistantAnswer:
        self.calls.append((question, history or []))
        self.images.append(image)
        scan = None if image is None else {
            "statut": "verifie", "produit": {"nom": "NUTELLA", "marque": None, "code_barres": "3017620422003"},
            "fiche_catalogue": {"code": "3017620422003", "nom": "Nutella"}, "alertes": []}
        return AssistantAnswer(question=question, text="Le Nutella est classé E.", outcome=self.outcome,
                               model="fake-model", input_tokens=120, output_tokens=12, latency_s=0.05, scan=scan,
                               tool_calls=[ToolTrace(name="chercher_produit", arguments="{}",
                                                     result={"statut": "ok", "produits": [{"code": "3017620422003"}]},
                                                     latency_s=0.01)])
