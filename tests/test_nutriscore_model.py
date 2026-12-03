"""Le modèle de Nutri-Score servi (``nutriscope.nutriscore_model``) : features, garde-fou, sauvegarde."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from nutriscope.classification import FEATURES
from nutriscope.nutriscore_model import (MODEL_DIR, MODEL_FILE, NutriscorePredictor, Prediction, features_from_row,
                                         has_enough_data, save)

# Une ligne de la base (``Product.to_row``) : noms de colonnes de PostgreSQL, pas ceux du CSV
NUTELLA_ROW = {
    "code": "3017620422003", "pnns_group_1": "Sugary snacks", "pnns_group_2": "Sweets",
    "energy_kcal_100g": 539, "fat_100g": 30.9, "saturated_fat_100g": 10.6, "carbohydrates_100g": 57.5,
    "sugars_100g": 56.3, "proteins_100g": 6.3, "salt_100g": 0.107, "fiber_100g": None,
    "fruits_vegetables_legumes_100g": None, "nova_group": 4,
}


class ConstantModel:
    """Rend toujours les mêmes probabilités (a, b, c, d, e)."""

    def __init__(self, probabilities):
        self.probabilities = probabilities
        self.seen: list[pd.DataFrame] = []

    def predict_proba(self, X):
        self.seen.append(X)
        return np.array([self.probabilities])


def test_features_follow_the_model_columns():
    X = features_from_row(NUTELLA_ROW)
    assert list(X.columns) == list(FEATURES)
    assert X.loc[0, "pnns_groups_1"] == "Sugary snacks"
    assert X.loc[0, "saturated-fat_100g"] == 10.6               # renommée depuis saturated_fat_100g
    assert np.isnan(X.loc[0, "fiber_100g"])                      # inconnu : manquant, jamais 0
    assert np.isnan(X.loc[0, "additives_n"])                     # absente de la base


@pytest.mark.parametrize("known, expected", [(7, True), (4, True), (3, False), (0, False)])
def test_at_least_four_key_nutrients_are_needed(known, expected):
    keys = ["energy_kcal_100g", "fat_100g", "saturated_fat_100g", "carbohydrates_100g", "sugars_100g",
            "proteins_100g", "salt_100g"]
    row = {"pnns_group_1": "Beverages", **{column: 1.0 for column in keys[:known]}}
    assert has_enough_data(row) is expected


def test_prediction_is_the_most_likely_grade_and_its_probability():
    model = ConstantModel([0.05, 0.1, 0.7, 0.1, 0.05])
    assert NutriscorePredictor(model).predict(NUTELLA_ROW) == Prediction("C", 0.7)


def test_no_prediction_without_enough_data():
    model = ConstantModel([1, 0, 0, 0, 0])
    assert NutriscorePredictor(model).predict({"pnns_group_1": "Beverages", "energy_kcal_100g": 40}) is None
    assert model.seen == []                                      # le modèle n'est même pas appelé


def test_save_then_load(tmp_path):
    save(ConstantModel([0, 1, 0, 0, 0]), {"model": "test"}, tmp_path)
    predictor = NutriscorePredictor.load(tmp_path)
    assert predictor.metadata == {"model": "test"}
    assert predictor.predict(NUTELLA_ROW).grade == "B"


def test_missing_model_is_an_explicit_error(tmp_path):
    with pytest.raises(FileNotFoundError, match="nutriscope.nutriscore_model"):
        NutriscorePredictor.load(tmp_path)


@pytest.mark.skipif(not (MODEL_DIR / MODEL_FILE).is_file(), reason="modèle non entraîné")
def test_saved_model_recognises_an_obvious_e():
    predictor = NutriscorePredictor.load()
    prediction = predictor.predict(NUTELLA_ROW)
    assert prediction.grade == "E" and prediction.confidence > 0.9
    assert predictor.metadata["metrics_test"]["f1_macro_test"] > 0.85
