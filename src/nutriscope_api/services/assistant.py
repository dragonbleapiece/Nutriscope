"""Service de l'assistant : ``nutriscope.assistant.Assistant`` (v1 gelée au TP 22), branché sur l'API.

L'assistant tourne **dans le processus de l'API** : pas de second service à appeler. Il appelle
lui-même ses dépendances réseau (modèle de langage, index Chroma), configurées par ses propres
variables d'environnement (``LLM_PROVIDER``, ``LLAMACPP_HOST``, ``CHROMA_HOST``…). Les valeurs des
produits viennent de la base de l'API (même ``Engine``, ADR 0009) : le RAG ne rend que des codes.

Il est construit **à la première question** (``AssistantProvider``), pas au démarrage : l'API
démarre et sert les fiches même si Chroma ou le modèle sont arrêtés ; seule ``POST /assistant``
répond alors 503.

``Assistant.ask`` ne lève jamais d'exception : une panne du modèle revient avec
``outcome="error: ..."``, que ce service traduit en ``ServiceUnavailableError`` (503).

Chaque question alimente les métriques Prometheus ``llm_*`` (``core/metrics.py``), lues par les
alertes et le tableau de bord Grafana.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from nutriscope_api.core import metrics
from nutriscope_api.core.errors import ServiceUnavailableError

log = logging.getLogger("nutriscope_api")

ERROR_OUTCOME_PREFIX = "error"


class AssistantProvider:
    """Construit l'assistant une seule fois, à la première demande, même si plusieurs requêtes arrivent ensemble."""

    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory
        self._assistant: Any = None
        self._lock = threading.Lock()

    def get(self) -> Any:
        if self._assistant is None:
            with self._lock:
                if self._assistant is None:  # une autre requête l'a peut-être construit pendant l'attente
                    try:
                        self._assistant = self._factory()
                    except Exception as error:  # Chroma injoignable, configuration du modèle invalide…
                        log.exception("Construction de l'assistant impossible")
                        raise ServiceUnavailableError(f"Assistant indisponible : {error}") from None
        return self._assistant


def model_name(assistant: Any) -> str:
    config = getattr(assistant, "config", None)
    return getattr(config, "chat_model", None) or "unknown"


def scan_summary(scan: dict[str, Any] | None) -> dict[str, Any] | None:
    """Le résultat du scanner réduit à ce qu'en affiche le front (champs de ``ScanDTO``)."""
    if scan is None:
        return None
    sheet = scan.get("fiche_catalogue") or {}
    read = scan.get("produit") or {}
    return {"statut": scan.get("statut", "illisible"), "code": sheet.get("code"),
            "nom": sheet.get("nom") or read.get("nom"), "code_lu": read.get("code_barres"),
            "alertes": list(scan.get("alertes") or [])}


def ask(assistant: Any, question: str, history: list[dict[str, str]], image: bytes | None = None) -> dict[str, Any]:
    """Pose la question (avec l'historique, et la photo s'il y en a une) et renvoie les champs de ``AssistantResponseDTO``."""
    model = model_name(assistant)
    with metrics.LLM_IN_PROGRESS.labels(model).track_inprogress():
        answer = (assistant.ask(question, history=history) if image is None
                  else assistant.ask(question, image=image, history=history))

    model = answer.model or model
    failed = answer.outcome.startswith(ERROR_OUTCOME_PREFIX)
    # Le label « outcome » reste une petite liste fermée : le détail de l'erreur irait créer une série par message
    metrics.LLM_REQUESTS.labels(model, ERROR_OUTCOME_PREFIX if failed else answer.outcome).inc()
    metrics.LLM_LATENCY.labels(model).observe(answer.latency_s)
    metrics.LLM_TOKENS.labels(model).inc(answer.output_tokens)

    if failed:
        log.error("Assistant en échec", extra={"extra_fields": {"outcome": answer.outcome, "model": model}})
        raise ServiceUnavailableError("Assistant indisponible : le modèle de langage ne répond pas")
    return {
        "reponse": answer.text,
        "issue": answer.outcome,
        "modele": answer.model,
        "outils": [{"nom": trace.name, "latence_s": round(trace.latency_s, 3)} for trace in answer.tool_calls],
        "sources": answer.sources(),
        "scan": scan_summary(answer.scan),
        "tokens_entree": answer.input_tokens,
        "tokens_sortie": answer.output_tokens,
        "latence_s": round(answer.latency_s, 3),
    }
