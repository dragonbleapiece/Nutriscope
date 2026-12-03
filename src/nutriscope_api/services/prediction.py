"""Service du Nutri-Score estimé (NSP-5, NSP-7) : compléter une fiche sans Nutri-Score officiel.

Le modèle (``nutriscope.nutriscore_model``) est chargé **une fois**, au démarrage (``main.py``). S'il
manque, l'API démarre quand même : les produits sans Nutri-Score sont alors marqués ``indisponible``.

Règle d'affichage, appliquée ici et nulle part ailleurs (le front et l'assistant n'ont qu'à lire
``nutriscore_source``) :

| Situation                                          | ``nutriscore`` | ``nutriscore_source``    | ``confiance`` |
| -------------------------------------------------- | -------------- | ------------------------ | ------------- |
| Nutri-Score officiel (Open Food Facts)             | la lettre      | ``officiel``             | ``null``      |
| Estimé, confiance ≥ ``prediction_min_confidence``  | la lettre      | ``predit``               | la confiance  |
| Estimé, confiance sous le seuil                    | ``null``       | ``donnees_insuffisantes``| la confiance  |
| Moins de 4 nutriments clés : pas d'estimation      | ``null``       | ``donnees_insuffisantes``| ``null``      |
| Modèle non chargé                                  | ``null``       | ``indisponible``         | ``null``      |

Une prédiction peu sûre n'est jamais montrée : mieux vaut « données insuffisantes » qu'une lettre
trompeuse (critère d'acceptation de NSP-7, seuil de 50 % par défaut).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from nutriscope.nutriscore_model import NutriscorePredictor

log = logging.getLogger("nutriscope_api")


def load_predictor(folder: Path) -> NutriscorePredictor | None:
    """Le modèle du dossier ``folder``, ou ``None`` (avec un avertissement) s'il est absent ou illisible."""
    try:
        predictor = NutriscorePredictor.load(folder)
    except Exception as error:  # noqa: BLE001  (fichier absent, version incompatible… : l'API doit démarrer)
        log.warning("Modèle de Nutri-Score non chargé : aucune estimation", extra={"extra_fields": {
            "folder": str(folder), "error": str(error)}})
        return None
    log.info("Modèle de Nutri-Score chargé", extra={"extra_fields": {
        "model": predictor.metadata.get("model"), "metrics_test": predictor.metadata.get("metrics_test")}})
    return predictor


def estimate(row: dict[str, Any], predictor: NutriscorePredictor | None,
             min_confidence: float) -> dict[str, Any]:
    """Les champs ``nutriscore``, ``nutriscore_source`` et ``confiance`` d'un produit **sans** Nutri-Score officiel."""
    if predictor is None:
        return {"nutriscore": None, "nutriscore_source": "indisponible", "confiance": None}
    prediction = predictor.predict(row)
    if prediction is None:
        return {"nutriscore": None, "nutriscore_source": "donnees_insuffisantes", "confiance": None}
    confidence = round(prediction.confidence, 3)
    if prediction.confidence < min_confidence:
        return {"nutriscore": None, "nutriscore_source": "donnees_insuffisantes", "confiance": confidence}
    return {"nutriscore": prediction.grade, "nutriscore_source": "predit", "confiance": confidence}


def with_estimate(fiche: dict[str, Any], row: dict[str, Any], predictor: NutriscorePredictor | None,
                  min_confidence: float) -> dict[str, Any]:
    """La fiche complétée par ``nutriscore_source`` et ``confiance`` ; sa lettre est estimée si l'officielle manque."""
    if fiche["nutriscore"] is not None:
        return {**fiche, "nutriscore_source": "officiel", "confiance": None}
    return {**fiche, **estimate(row, predictor, min_confidence)}
