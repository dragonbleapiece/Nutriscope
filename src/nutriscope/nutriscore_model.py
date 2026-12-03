"""
Le modèle de Nutri-Score **servi** par l'API (NSP-5) : il estime la lettre des produits qui n'en ont pas.

Modèle retenu par l'ADR-001 (``docs/decisions/ADR-001-modele-nutriscore.md``) : XGBoost avec ses
paramètres par défaut, derrière la préparation commune de ``nutriscope.classification`` (mêmes
features, mêmes features dérivées, même imputation). Il est ajusté sur le train figé du TP 13 et
mesuré une fois sur le test ; ses métriques sont écrites dans ``metadata.json`` à côté du modèle.

Le modèle est exporté par le notebook ``notebooks/ml_nutriscore.ipynb`` (section « Export du modèle
retenu »), qui sauvegarde le XGBoost qu'il vient d'évaluer. Pour le réentraîner sans Jupyter (même
procédure, même résultat : graine et split figés), depuis la racine du dépôt (≈ 10 s) ::

    python -m nutriscope.nutriscore_model            # écrit models/nutriscore/model.joblib et metadata.json

Prédiction, à partir d'une ligne de la base (``Product.to_row()``) ::

    predictor = NutriscorePredictor.load()
    predictor.predict(row)          # Prediction(grade='C', confidence=0.87), ou None si trop peu de données

**Indice de confiance** : la probabilité que le modèle donne à la lettre prédite (la plus forte des
cinq). Ce n'est pas une garantie d'exactitude, mais elle est d'autant plus basse que le produit
ressemble à plusieurs lettres à la fois (le grade b, « pris en étau » entre a et c, en est l'exemple
type dans le notebook du TP 14). C'est l'API qui décide quoi en faire (seuil ``prediction_min_confidence``).

**Trop peu de données** : sans au moins 4 des 7 nutriments clés (la règle de complétude du
nettoyage, ``KEY_NUTRIENTS_MIN_COMPLETENESS``), le modèle ne prédit rien : il imputerait la
médiane du train et rendrait une lettre « moyenne » sans rapport avec le produit.

Données : © Open Food Facts contributors — ODbL.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

from .classification import CATEGORICAL, FEATURES, GRADES, decode_grades, load_dataset, make_model, split_frame, test_scores
from .db.models import NUTRITION_COLUMNS, PRODUCT_COLUMNS, SCORE_COLUMNS
from .options import RANDOM_SEED, ROOT_PATH
from .schema import KEY_NUTRIENTS, KEY_NUTRIENTS_MIN_COMPLETENESS

log = logging.getLogger(__name__)

MODEL_DIR = ROOT_PATH / "models" / "nutriscore"
MODEL_FILE = "model.joblib"
METADATA_FILE = "metadata.json"
MODEL_NAME = "XGBoost (paramètres par défaut, ADR-001)"

# Colonne de la base (``Product.to_row``) -> feature du modèle : l'inverse des correspondances du
# chargement (``db/models.py``), restreint aux features. ``additives_n`` n'est pas en base : elle reste
# manquante, comme pour 41 % des produits du train (l'imputation ajoute un indicateur de manquant, que
# le modèle a donc appris à lire).
ROW_TO_FEATURE = {db: off for mapping in (PRODUCT_COLUMNS, NUTRITION_COLUMNS, SCORE_COLUMNS)
                  for off, db in mapping.items() if off in FEATURES}
MIN_KEY_NUTRIENTS = math.ceil(KEY_NUTRIENTS_MIN_COMPLETENESS * len(KEY_NUTRIENTS))   # 4 sur 7


@dataclass(frozen=True)
class Prediction:
    grade: str              # « A » à « E », comme la fiche produit
    confidence: float       # probabilité de la lettre prédite, entre 0 et 1


# ============================================================================
# ENTRAÎNEMENT
# ============================================================================

def train(df: pd.DataFrame | None = None) -> tuple[Any, dict[str, Any]]:
    """Ajuste le modèle retenu sur le train figé et le mesure une fois sur le test.

    Même procédure que le notebook ``ml_nutriscore.ipynb`` (qui exporte le modèle qu'il a ajusté) :
    cette fonction sert à le réentraîner sans Jupyter. Renvoie ``(modèle, métadonnées)`` ; rien
    n'est écrit sur le disque (voir ``save``).
    """
    from xgboost import XGBClassifier

    df = load_dataset() if df is None else df
    X_train, X_test, y_train, y_test = split_frame(df)
    model = make_model(XGBClassifier(random_state=RANDOM_SEED))
    model.fit(X_train, y_train)
    return model, build_metadata(model, X_train, X_test, y_test)


def build_metadata(model: Any, X_train: pd.DataFrame, X_test: pd.DataFrame, y_test) -> dict[str, Any]:
    """Les métadonnées écrites à côté du modèle : nom, date, features, effectifs, métriques du test, versions."""
    import sklearn
    import xgboost

    scores = test_scores(model, X_test, y_test)
    return {
        "model": MODEL_NAME,
        "trained_at": datetime.now().isoformat(timespec="seconds"),
        "features": list(FEATURES),
        "grades": [grade.upper() for grade in GRADES],
        "n_train": len(X_train),
        "n_test": len(X_test),
        "metrics_test": {name: round(float(value), 4) for name, value in scores.items()},
        "min_key_nutrients": MIN_KEY_NUTRIENTS,
        "versions": {"scikit-learn": sklearn.__version__, "xgboost": xgboost.__version__},
    }


def save(model: Any, metadata: dict[str, Any], folder: Path = MODEL_DIR) -> Path:
    """Écrit ``model.joblib`` et ``metadata.json`` dans ``folder`` ; renvoie le chemin du modèle."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / MODEL_FILE
    joblib.dump(model, path)
    (folder / METADATA_FILE).write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


# ============================================================================
# PRÉDICTION
# ============================================================================

def features_from_row(row: dict[str, Any]) -> pd.DataFrame:
    """Une ligne de la base -> le DataFrame d'une ligne attendu par le modèle (colonnes ``FEATURES``)."""
    values: dict[str, Any] = {feature: np.nan for feature in FEATURES}
    for column, feature in ROW_TO_FEATURE.items():
        value = row.get(column)
        if value is not None:
            values[feature] = value
    frame = pd.DataFrame([values], columns=list(FEATURES))
    numeric = [feature for feature in FEATURES if feature not in CATEGORICAL]
    frame[numeric] = frame[numeric].astype(float)
    return frame


def has_enough_data(row: dict[str, Any]) -> bool:
    """Au moins ``MIN_KEY_NUTRIENTS`` nutriments clés renseignés (sinon le modèle prédirait la médiane)."""
    key_columns = [column for column, feature in ROW_TO_FEATURE.items() if feature in KEY_NUTRIENTS]
    return sum(row.get(column) is not None for column in key_columns) >= MIN_KEY_NUTRIENTS


class NutriscorePredictor:
    """Le modèle chargé une fois (au démarrage de l'API) et ses métadonnées."""

    def __init__(self, model: Any, metadata: dict[str, Any] | None = None) -> None:
        self.model = model
        self.metadata = metadata or {}

    @classmethod
    def load(cls, folder: Path = MODEL_DIR) -> NutriscorePredictor:
        """Charge ``model.joblib`` (et ``metadata.json`` s'il existe). ``FileNotFoundError`` si le modèle manque."""
        path = Path(folder) / MODEL_FILE
        if not path.is_file():
            raise FileNotFoundError(f"{path} not found: run `python -m nutriscope.nutriscore_model`")
        metadata_path = Path(folder) / METADATA_FILE
        metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.is_file() else {}
        return cls(joblib.load(path), metadata)

    def predict(self, row: dict[str, Any]) -> Prediction | None:
        """La lettre estimée et sa confiance, ou ``None`` si la fiche a trop peu de nutriments."""
        if not has_enough_data(row):
            return None
        probabilities = np.asarray(self.model.predict_proba(features_from_row(row)))[0]
        best = int(np.argmax(probabilities))
        return Prediction(grade=str(decode_grades([best])[0]).upper(), confidence=float(probabilities[best]))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    model, metadata = train()
    path = save(model, metadata)
    metrics = metadata["metrics_test"]
    log.info("Modèle écrit dans %s (%.1f Mo) — F1 macro test %.3f, exactitude %.3f",
             path, path.stat().st_size / 1e6, metrics["f1_macro_test"], metrics["accuracy_test"])


if __name__ == "__main__":
    main()
