"""Les dépendances : ce que les routes **déclarent** avoir besoin, et que FastAPI leur fournit.

Une dépendance est une fonction que FastAPI appelle avant la route et dont il injecte le
résultat en argument. Elle rend les routes **testables** : dans les tests, on remplace une
dépendance par une autre (``app.dependency_overrides``) sans toucher aux routes.

Tout ce qui a été construit au démarrage (``main.py``) est dans ``request.app.state`` : les
réglages, l'``Engine``, le moteur de substitution, le fournisseur de l'assistant.

Les alias ``Annotated[...]`` en bas du fichier s'utilisent comme des annotations de type :
``def route(session: SessionDep)``.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from nutriscope.nutriscore_model import NutriscorePredictor
from nutriscope.substitution import SubstitutionEngine
from nutriscope_api.core.config import Settings


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_engine(request: Request) -> Engine:
    """L'``Engine`` (réservoir de connexions). Les services empruntent une connexion **au moment de la requête SQL**.

    Pourquoi pas une connexion ouverte ici, dans la dépendance ? Parce que FastAPI résout les dépendances même
    quand un paramètre est invalide : une base arrêtée transformerait alors le 422 d'un code-barres mal formé
    en 503, et chaque requête invalide emprunterait une connexion pour rien.
    """
    return request.app.state.engine


def get_session(engine: Annotated[Engine, Depends(get_engine)]) -> Iterator[Session]:
    """Une ``Session`` ORM par requête HTTP, fermée (connexion rendue au réservoir) après la réponse.

    Créer la session n'ouvre **aucune** connexion : elle n'en emprunte une qu'à sa première requête SQL.
    Un code-barres mal formé reçoit donc toujours son 422 sans toucher à la base (cf. ``get_engine``).
    Les routes de lecture ne valident rien (``commit``) : la fermeture annule la transaction. Seul le service
    des signalements (``services/reports.py``) écrit, et valide lui-même.
    """
    with Session(engine) as session:
        yield session


def get_substitution_engine(request: Request) -> SubstitutionEngine | None:
    """Le moteur ajusté au démarrage, ou ``None`` si la base était injoignable au démarrage (le service répondra 503)."""
    return request.app.state.substitution_engine


def get_predictor(request: Request) -> NutriscorePredictor | None:
    """Le modèle de Nutri-Score chargé au démarrage, ou ``None`` s'il manquait (aucune estimation, pas d'erreur)."""
    return request.app.state.nutriscore_predictor


def get_assistant(request: Request) -> Any:
    """L'assistant, construit à la première question (``services.assistant.AssistantProvider``)."""
    return request.app.state.assistant_provider.get()


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
EngineDep = Annotated[Engine, Depends(get_engine)]
SessionDep = Annotated[Session, Depends(get_session)]
SubstitutionDep = Annotated[SubstitutionEngine | None, Depends(get_substitution_engine)]
AssistantDep = Annotated[Any, Depends(get_assistant)]
PredictorDep = Annotated[NutriscorePredictor | None, Depends(get_predictor)]
