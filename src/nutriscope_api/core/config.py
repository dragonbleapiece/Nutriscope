"""Configuration de l'API : tout ce qui change d'un environnement à l'autre.

Le code ne contient aucune valeur propre à un environnement (adresse de la base, mot de passe,
origines autorisées). Ces valeurs viennent des variables d'environnement ou du fichier ``.env``
à la racine du dépôt (modèle : ``.env.example``). ``pydantic-settings`` les lit, les convertit
et les valide **au démarrage** : ``POSTGRES_PORT=abc`` arrête l'API tout de suite, avec un
message clair, plutôt qu'au premier appel d'un utilisateur.

Les variables de la base sont **les mêmes que celles du pipeline** (``nutriscope.options``) :
``POSTGRES_HOST``, ``POSTGRES_PORT``, ``POSTGRES_USER``, ``POSTGRES_PASSWORD`` (ou le fichier
``POSTGRES_PASSWORD_FILE``, sinon ``secrets/db_password.txt``) et ``NUTRISCOPE_DB``. Les réglages
propres à l'API portent le préfixe ``NUTRISCOPE_API_`` (``NUTRISCOPE_API_ENVIRONMENT=prod``).

Le modèle de langage de l'assistant n'est pas réglé ici : l'assistant lit lui-même sa
configuration (``LLM_PROVIDER``, ``LLAMACPP_HOST``…, voir ``nutriscope.assistant.config``).

Pour les tests, on construit un ``Settings(...)`` à la main et on le passe à ``create_app``
(voir ``tests/api/conftest.py``) : aucune variable d'environnement à manipuler.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

from nutriscope.nutriscore_model import MODEL_DIR
from nutriscope.options import DEFAULT_DB_PASSWORD_FILE, ENV_FILE


class Settings(BaseSettings):
    """Les réglages de l'API. Un champ sans alias se règle avec ``NUTRISCOPE_API_<NOM EN MAJUSCULES>``."""

    # env_file : le .env de la racine, quel que soit le dossier de lancement ; extra="ignore" : le .env contient
    # aussi les réglages des autres services (llm, chroma…), qui ne sont pas des erreurs.
    # validate_by_name : les tests écrivent Settings(db_host=...) plutôt que Settings(POSTGRES_HOST=...).
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", env_prefix="NUTRISCOPE_API_",
                                      extra="ignore", validate_by_name=True, validate_by_alias=True)

    # --- Général ------------------------------------------------------------------------
    environment: Literal["dev", "test", "prod"] = "dev"
    log_level: str = Field(default="INFO", validation_alias=AliasChoices("NUTRISCOPE_API_LOG_LEVEL", "LOG_LEVEL"))

    # --- Base PostgreSQL du catalogue (mêmes variables que le pipeline) --------------------
    db_host: str = Field(default="localhost", validation_alias="POSTGRES_HOST")
    db_port: int = Field(default=5432, ge=1, le=65535, validation_alias="POSTGRES_PORT")
    db_name: str = Field(default="nutriscope", validation_alias="NUTRISCOPE_DB")
    db_user: str = Field(default="postgres", validation_alias="POSTGRES_USER")
    db_password: SecretStr = Field(default=SecretStr(""), validation_alias="POSTGRES_PASSWORD")
    """Masqué dans les logs et les ``repr`` ; vide : lu dans ``db_password_file``."""
    db_password_file: Path = Field(default=DEFAULT_DB_PASSWORD_FILE, validation_alias="POSTGRES_PASSWORD_FILE")
    db_connect_timeout_s: int = Field(default=5, ge=1, description="Au-delà, la base est déclarée indisponible (503).")

    # --- Briques métier ---------------------------------------------------------------------
    substitutes_max: int = Field(default=10, ge=1, le=50, description="Nombre maximal de substituts par appel.")
    nutriscore_model_dir: Path = Field(default=MODEL_DIR,
                                       description="Dossier du modèle de Nutri-Score (model.joblib, metadata.json).")
    scan_max_bytes: int = Field(default=8_000_000, ge=1, description="Taille maximale d'une photo envoyée au scanner.")
    prediction_min_confidence: float = Field(
        default=0.5, ge=0, le=1,
        description="En dessous, le Nutri-Score estimé n'est pas affiché : « données insuffisantes » (NSP-7).")

    # --- Front ---------------------------------------------------------------------------
    allowed_origins: list[str] = ["http://localhost:8501", "http://127.0.0.1:8501"]
    """Origines autorisées par CORS : l'appli Streamlit du TP 24. Jamais ``["*"]`` en production."""

    def resolved_db_password(self) -> str:
        """Le mot de passe : ``POSTGRES_PASSWORD``, sinon le contenu du fichier de secret (Docker ou local)."""
        password = self.db_password.get_secret_value()
        if not password and self.db_password_file.is_file():
            password = self.db_password_file.read_text(encoding="utf-8").strip()
        return password

    @property
    def database_url(self) -> URL:
        """L'URL SQLAlchemy (pilote psycopg 3). ``URL.create`` échappe les caractères spéciaux du mot de passe."""
        return URL.create("postgresql+psycopg", username=self.db_user, password=self.resolved_db_password(),
                          host=self.db_host, port=self.db_port, database=self.db_name)


@lru_cache
def get_settings() -> Settings:
    """Les réglages, lus une seule fois pour tout le processus (le premier appel lit le ``.env``)."""
    return Settings()
