"""Le point d'entrée de l'API : la fabrique d'application.

``create_app(settings)`` construit une application FastAPI complète :
1. le **cycle de vie** (``lifespan``) : ce qui se fait une fois au démarrage (``Engine`` de la base,
   moteur de substitution, fournisseur de l'assistant) et une fois à l'arrêt ;
2. les **middlewares** : CORS pour l'appli du TP 24, mesure de chaque requête (en-tête ``X-Duration-ms``,
   métriques Prometheus, log JSON) ;
3. les **gestionnaires d'erreurs** (``core/errors.py``) ;
4. les **routes** : santé et ``/metrics`` à la racine, ressources sous ``/api/v1``.

Pourquoi une fabrique plutôt qu'un ``app = FastAPI()`` global ? Pour les tests : chacun construit
son application avec ses propres réglages et ses faux objets, sans toucher aux variables
d'environnement. La variable ``app`` en bas du fichier est celle que lance uvicorn.

Lancement (depuis la racine du dépôt, venv activé) ::

    uvicorn nutriscope_api.main:app --app-dir src --reload
    # puis http://127.0.0.1:8000/docs
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from nutriscope_api import __version__
from nutriscope_api.api import health
from nutriscope_api.api.v1.router import v1_router
from nutriscope_api.core import metrics
from nutriscope_api.core.config import Settings, get_settings
from nutriscope_api.core.errors import register_error_handlers
from nutriscope_api.core.logging import setup_logging
from nutriscope_api.db.base import create_db_engine
from nutriscope_api.services.assistant import AssistantProvider
from nutriscope_api.services.prediction import load_predictor
from nutriscope_api.services.substitution import build_engine

DESCRIPTION = """API de **NutriScope** : comprendre le Nutri-Score d'un produit alimentaire et trouver mieux.

- **Produits** : fiche, Nutri-Score expliqué et substituts mieux notés, à partir d'un code-barres
  (EAN-8, UPC-A ou EAN-13). Données : catalogue PostgreSQL issu d'Open Food Facts (© Open Food Facts
  contributors, licence ODbL).
- **Assistant** : questions en langage naturel, répondues par un modèle de langage local qui s'appuie sur
  le catalogue et des documents de référence. Il refuse les questions médicales.

Toutes les erreurs métier ont la forme `{"detail": "...", "code": "..."}` (`not_found`, `business_rule`,
`service_unavailable`). Les erreurs de validation (422) gardent la forme FastAPI, messages en français.

Supervision : `/health/live`, `/health/ready`, `/health/latency` et `/metrics` (Prometheus).
"""

TAGS = [
    {"name": "products", "description": "Fiche, Nutri-Score expliqué et substituts d'un produit."},
    {"name": "assistant", "description": "L'assistant conversationnel (réponses en plusieurs secondes)."},
    {"name": "reports", "description": "Signalements des utilisateurs : produit manquant ou fiche incohérente."},
    {"name": "health", "description": "Santé de l'API et temps de réponse par route."},
]

MEASUREMENTS_KEPT = 5000


def route_template(request: Request) -> str:
    """Le gabarit de la route (``/api/v1/products/{code}``), ou ``unmatched`` si aucune route ne correspond.

    Reconstruit depuis l'URL et les paramètres de chemin : ``scope["route"].path`` ne contient pas les préfixes
    des routeurs imbriqués dans les versions récentes de FastAPI.
    """
    if request.scope.get("route") is None:
        return "unmatched"
    names = {str(value): name for name, value in request.path_params.items()}
    segments = request.url.path.split("/")
    return "/".join(f"{{{names[segment]}}}" if segment in names else segment for segment in segments)


def create_app(settings: Settings | None = None, *,
               substitution_factory: Callable[[Settings], Any] | None = None,
               assistant_factory: Callable[[Any], Any] | None = None,
               predictor_factory: Callable[[Settings], Any] | None = None) -> FastAPI:
    """Construit l'application.

    ``substitution_factory(settings)``, ``assistant_factory(substitution_engine)`` et ``predictor_factory(settings)``
    ne servent qu'aux tests, qui évitent ainsi d'ajuster le vrai moteur ou de charger les vrais modèles.
    """
    settings = settings or get_settings()
    log = setup_logging(settings.log_level)

    def default_assistant(substitution_engine: Any) -> Any:
        from nutriscope.assistant.agent import Assistant  # import tardif : langchain ne charge qu'à la 1re question

        from nutriscope.hybrid import HybridCatalog

        # Même base que les routes produits : les fiches de l'assistant et de l'API ont les mêmes valeurs
        catalog = HybridCatalog.from_env(engine=app.state.engine)
        # Scanner d'étiquettes branché (NSP-1) : une photo envoyée à POST /assistant/scan est lue par le modèle
        # de vision, son code-barres vérifié (clé de contrôle) puis cherché dans le catalogue
        return Assistant.from_env(catalog=catalog, with_scanner=True, substitution_engine=substitution_engine)

    make_assistant = assistant_factory or default_assistant

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        # --- Démarrage : ce qui coûte cher, une seule fois ------------------------------------
        application.state.settings = settings
        application.state.engine = create_db_engine(settings.database_url,
                                                    connect_timeout_s=settings.db_connect_timeout_s)
        started = time.perf_counter()
        # Ajusté sur le catalogue PostgreSQL (≈ 90 s sur la base complète, cf. services/substitution.py)
        application.state.substitution_engine = (substitution_factory(settings) if substitution_factory
                                                 else build_engine(application.state.engine))
        substitution_s = time.perf_counter() - started
        # Modèle de Nutri-Score (≈ 2 Mo, chargé en moins d'une seconde) ; absent : pas d'estimation, l'API sert quand même
        application.state.nutriscore_predictor = (predictor_factory(settings) if predictor_factory
                                                  else load_predictor(settings.nutriscore_model_dir))
        engine = application.state.substitution_engine
        application.state.assistant_provider = AssistantProvider(lambda: make_assistant(engine))
        application.state.measurements = deque(maxlen=MEASUREMENTS_KEPT)
        log.info("API NutriScope démarrée", extra={"extra_fields": {
            "version": __version__, "environment": settings.environment, "database": settings.db_name,
            "db_host": settings.db_host, "substitution_loaded": engine is not None,
            "substitution_fit_s": round(substitution_s, 2),
            "prediction_loaded": application.state.nutriscore_predictor is not None}})
        yield
        # --- Arrêt -----------------------------------------------------------------------------
        application.state.engine.dispose()
        log.info("API NutriScope arrêtée")

    app = FastAPI(
        title="API NutriScope",
        version=__version__,
        summary="Fiches produit, Nutri-Score expliqué, substituts et assistant",
        description=DESCRIPTION,
        openapi_tags=TAGS,
        lifespan=lifespan,
        contact={"name": "Équipe NutriScope"},
        license_info={"name": "Données : ODbL (Open Food Facts)", "url": "https://opendatacommons.org/licenses/odbl/"},
    )

    app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins,
                       allow_methods=["GET", "POST"], allow_headers=["*"])

    @app.middleware("http")
    async def observe(request: Request, call_next):
        """Chaque requête : durée en en-tête, mesure pour ``/health/latency``, métriques Prometheus, log JSON."""
        start = time.perf_counter()
        status = 500  # si la route plante sans réponse, c'est un 500
        response = None
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            duration = time.perf_counter() - start
            # Le gabarit « /api/v1/products/{code} » plutôt que l'URL : une série par route, pas par produit
            path = route_template(request)
            if response is not None:
                response.headers["X-Duration-ms"] = f"{duration * 1000:.1f}"
            if path not in metrics.UNOBSERVED_PATHS:
                metrics.HTTP_REQUESTS.labels(request.method, path, str(status)).inc()
                metrics.HTTP_LATENCY.labels(request.method, path).observe(duration)
                request.app.state.measurements.append({"method": request.method, "route": path,
                                                       "status": status, "duration_ms": duration * 1000})
                log.info("request", extra={"extra_fields": {"method": request.method, "path": path,
                                                            "status": status, "duration_ms": round(duration * 1000)}})

    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(v1_router)

    @app.get("/metrics", include_in_schema=False)
    def prometheus_metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse(url="/docs")

    return app


app = create_app()
