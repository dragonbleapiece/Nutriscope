"""Routes produits : cas nominaux et cas d'erreur de chaque route (TP 23, point 4)."""

from __future__ import annotations

import pytest

from sqlalchemy import event

from api_fakes import ALCOHOL, NO_SCORE, NUTELLA, NUTELLA_IMAGE, ROWS, UNKNOWN, UPC_PRODUCT, FakePredictor, down_engine
from nutriscope.nutriscore_model import Prediction

BASE = "/api/v1/products"


# --- GET /products ---------------------------------------------------------------------------------

def test_products_list(client):
    response = client.get(BASE)
    assert response.status_code == 200
    body = response.json()
    assert (body["total"], body["limit"], body["offset"]) == (3, 20, 0)
    assert [product["code"] for product in body["produits"]] == sorted(ROWS)    # triés par code-barres
    nutella = next(product for product in body["produits"] if product["code"] == NUTELLA)
    assert nutella["nutriscore"] == "E" and nutella["nutriments"]["sucres"] == 56.3   # même fiche que /{code}


def test_products_list_is_paginated(client):
    body = client.get(BASE, params={"limit": 1, "offset": 1}).json()
    assert body["total"] == 3                                                  # toutes pages confondues
    assert [product["code"] for product in body["produits"]] == [sorted(ROWS)[1]]


def test_products_list_past_the_end_is_an_empty_page(client):
    body = client.get(BASE, params={"offset": 50}).json()
    assert body["total"] == 3 and body["produits"] == []


def test_products_list_filters(client):
    body = client.get(BASE, params={"nutriscore": "E"}).json()
    assert body["total"] == 1 and body["produits"][0]["code"] == NUTELLA
    body = client.get(BASE, params={"rayon": "Beverages"}).json()
    assert [product["code"] for product in body["produits"]] == [NO_SCORE]


@pytest.mark.parametrize("q, expected", [
    ("nutella", [NUTELLA]),           # nom, casse ignorée
    ("NUTEL", [NUTELLA]),
    ("nutélla", [NUTELLA]),           # accents ignorés des deux côtés
    ("EAU de SOURCE", [NO_SCORE]),
    ("cristaline", [NO_SCORE]),       # marque
    ("introuvable", []),
    ("50%", []),                      # % cherché tel quel, pas comme joker SQL
])
def test_products_search_by_name(client, q, expected):
    body = client.get(BASE, params={"q": q}).json()
    assert [product["code"] for product in body["produits"]] == expected
    assert body["total"] == len(expected)


def test_products_search_combines_with_filters(client):
    assert client.get(BASE, params={"q": "nutella", "nutriscore": "A"}).json()["total"] == 0


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"nutriscore": "F"}, {"q": "ab"}])
def test_products_list_invalid_parameters_are_422(client, params):
    assert client.get(BASE, params=params).status_code == 422


def test_products_list_database_down_is_503(app_factory):
    client = app_factory(engine=down_engine())
    assert client.get(BASE).status_code == 503


# --- GET /products/{code} --------------------------------------------------------------------------

def test_product_sheet(client):
    response = client.get(f"{BASE}/{NUTELLA}")
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == NUTELLA
    assert body["nom"] == "Nutella"
    assert body["marque"] == "ferrero"
    assert body["nutriscore"] == "E"
    assert body["score_nutriscore"] == 26
    assert body["nutriments"]["sucres"] == 56.3
    assert body["nutriments"]["fibres"] is None      # inconnu : null, jamais 0
    assert body["labels"] == ["sans gluten"]          # tag Open Food Facts rendu lisible
    assert body["denomination"] == "Pâte à tartiner aux noisettes et au cacao"
    assert body["ingredients"].startswith("Sucre, huile de palme")
    assert body["donnees_incompletes"] is True


def test_product_sheet_carries_the_photo_links(client):
    images = client.get(f"{BASE}/{NUTELLA}").json()["images"]
    assert images["produit"] == {"url": NUTELLA_IMAGE, "miniature": NUTELLA_IMAGE.replace(".400.", ".200.")}
    assert images["ingredients"] is None              # aucune photo
    assert images["nutrition"] is None                # chemin local écarté : seuls les liens http(s) passent


def test_catalog_rows_carry_the_photo_links(client):
    products = {product["code"]: product for product in client.get(BASE, params={"q": "nutella"}).json()["produits"]}
    assert products[NUTELLA]["images"]["produit"]["url"] == NUTELLA_IMAGE
    no_photo = client.get(f"{BASE}/{NO_SCORE}").json()
    assert no_photo["images"] == {"produit": None, "ingredients": None, "nutrition": None}


def test_upc_a_is_found_under_its_ean13_form(client):
    response = client.get(f"{BASE}/{UPC_PRODUCT}")
    assert response.status_code == 200
    assert response.json()["code"] == "0" + UPC_PRODUCT


def test_unknown_product_is_404(client):
    response = client.get(f"{BASE}/{UNKNOWN}")
    assert response.status_code == 404
    assert response.json() == {"detail": f"Produit {UNKNOWN} introuvable dans le catalogue", "code": "not_found"}


@pytest.mark.parametrize("code", ["abc", "123", "30176204220031", "301762042200a"])
def test_invalid_barcode_is_422_without_touching_the_database(app_factory, fake_db, code):
    connections = []
    event.listen(fake_db, "engine_connect", connections.append)
    client = app_factory(engine=fake_db)
    response = client.get(f"{BASE}/{code}")
    assert response.status_code == 422
    assert response.json()["detail"][0]["msg"] == "Format invalide"
    assert connections == []


def test_database_down_is_503(app_factory):
    client = app_factory(engine=down_engine())
    response = client.get(f"{BASE}/{NUTELLA}")
    assert response.status_code == 503
    assert response.json() == {"detail": "Base de données indisponible", "code": "service_unavailable"}


# --- GET /products/{code}/score --------------------------------------------------------------------

def test_score_is_explained(client):
    response = client.get(f"{BASE}/{NUTELLA}/score")
    assert response.status_code == 200
    body = response.json()
    assert body["nutriscore"] == "E"
    assert body["score_nutriscore"] == 26
    assert body["eco_score"] == "d"
    assert body["a_limiter"] == {"kcal": 539.0, "satures": 10.6, "sucres": 56.3, "sel": 0.107}
    assert body["a_favoriser"] == {"fibres": None, "proteines": 6.3, "fruits_legumes_pct": None}


# --- Nutri-Score estimé (NSP-5, NSP-7) ------------------------------------------------------------

def test_official_score_is_never_predicted(client, predictor):
    body = client.get(f"{BASE}/{NUTELLA}").json()
    assert (body["nutriscore"], body["nutriscore_source"], body["confiance"]) == ("E", "officiel", None)
    assert predictor.calls == []


@pytest.mark.parametrize("route", ["", "/score"])
def test_missing_score_is_predicted_with_its_confidence(client, predictor, route):
    predictor.predictions[NO_SCORE] = Prediction("B", 0.8312)
    body = client.get(f"{BASE}/{NO_SCORE}{route}").json()
    assert (body["nutriscore"], body["nutriscore_source"], body["confiance"]) == ("B", "predit", 0.831)
    assert body["score_nutriscore"] is None          # le modèle prédit une lettre, pas des points
    assert body["donnees_incompletes"] is True       # le score officiel manque toujours


@pytest.mark.parametrize("route", ["", "/score"])
def test_unsure_prediction_is_not_shown(client, predictor, route):
    predictor.predictions[NO_SCORE] = Prediction("C", 0.42)           # sous le seuil de 0,5
    body = client.get(f"{BASE}/{NO_SCORE}{route}").json()
    assert (body["nutriscore"], body["nutriscore_source"], body["confiance"]) == (None, "donnees_insuffisantes", 0.42)


def test_too_few_nutrients_gives_no_estimate(client):
    body = client.get(f"{BASE}/{NO_SCORE}").json()                    # le faux modèle rend None
    assert (body["nutriscore"], body["nutriscore_source"], body["confiance"]) == (None, "donnees_insuffisantes", None)


def test_without_model_the_score_is_unavailable(app_factory):
    client = app_factory(predictor=None)
    body = client.get(f"{BASE}/{NO_SCORE}").json()
    assert (body["nutriscore"], body["nutriscore_source"]) == (None, "indisponible")
    assert client.get(f"{BASE}/{NUTELLA}").json()["nutriscore_source"] == "officiel"


def test_catalog_pages_carry_the_estimate(client, predictor):
    predictor.predictions[NO_SCORE] = Prediction("A", 0.9)
    products = {product["code"]: product for product in client.get(BASE).json()["produits"]}
    assert (products[NO_SCORE]["nutriscore"], products[NO_SCORE]["nutriscore_source"]) == ("A", "predit")
    assert products[NUTELLA]["nutriscore_source"] == "officiel"


def test_confidence_threshold_comes_from_the_settings(settings, fake_db):
    from fastapi.testclient import TestClient

    from nutriscope_api.main import create_app
    strict = settings.model_copy(update={"prediction_min_confidence": 0.9})
    predictor = FakePredictor({NO_SCORE: Prediction("B", 0.8)})
    app = create_app(strict, substitution_factory=lambda _: None, predictor_factory=lambda _: predictor)
    with TestClient(app) as client:
        app.state.engine = fake_db
        assert client.get(f"{BASE}/{NO_SCORE}").json()["nutriscore_source"] == "donnees_insuffisantes"


def test_product_without_score_is_200_with_null(client):
    response = client.get(f"{BASE}/{NO_SCORE}/score")
    assert response.status_code == 200
    body = response.json()
    assert body["nutriscore"] is None
    assert body["score_nutriscore"] is None
    assert body["donnees_incompletes"] is True


def test_score_of_unknown_product_is_404(client):
    assert client.get(f"{BASE}/{UNKNOWN}/score").status_code == 404


def test_score_with_invalid_barcode_is_422(client):
    assert client.get(f"{BASE}/abc/score").status_code == 422


# --- GET /products/{code}/substitutes ---------------------------------------------------------------

def test_substitutes(client, substitution_engine):
    response = client.get(f"{BASE}/{NUTELLA}/substitutes", params={"n": 2})
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == NUTELLA
    first, second = body["substituts"]
    assert first == {"rang": 1, "code": "3175681105393", "nom": "Pâte à tartiner noisettes", "marque": "jardin bio",
                     "nutriscore": "C", "distance": 0.421, "labels": ["organic"], "labels_partages": 0}
    assert second["nom"] is None and second["marque"] is None and second["labels"] == []   # NaN → null
    assert substitution_engine.calls == [(NUTELLA, 2)]


def test_substitutes_try_the_12_digit_form_of_an_ean13(client, substitution_engine):
    # La base dit « 0012345678905 », le CSV du moteur « 012345678905 » : les deux formes sont essayées
    substitution_engine.known.add(UPC_PRODUCT)
    response = client.get(f"{BASE}/0{UPC_PRODUCT}/substitutes")
    assert response.status_code == 200
    assert substitution_engine.calls == [("0" + UPC_PRODUCT, 3), (UPC_PRODUCT, 3)]


def test_substitutes_default_n_is_3(client, substitution_engine):
    client.get(f"{BASE}/{NUTELLA}/substitutes")
    assert substitution_engine.calls == [(NUTELLA, 3)]


def test_substitutes_of_unknown_product_is_404(client):
    response = client.get(f"{BASE}/{UNKNOWN}/substitutes")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_not_substitutable_product_is_422(client):
    response = client.get(f"{BASE}/{ALCOHOL}/substitutes")
    assert response.status_code == 422
    assert response.json()["code"] == "business_rule"


@pytest.mark.parametrize("n, expected", [(0, 422), (6, 422)])
def test_substitutes_n_is_bounded(client, n, expected):
    response = client.get(f"{BASE}/{NUTELLA}/substitutes", params={"n": n})
    assert response.status_code == expected


def test_substitutes_without_engine_is_503(app_factory):
    client = app_factory(substitution=None)
    response = client.get(f"{BASE}/{NUTELLA}/substitutes")
    assert response.status_code == 503
    assert response.json()["code"] == "service_unavailable"
