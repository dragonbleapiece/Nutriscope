"""
Pourquoi un module dédié ? Les pages Streamlit décrivent des écrans ; elles n'ont pas à savoir
qu'une fiche se lit par un ``GET`` sur ``/api/v1/products/{code}`` ni à décoder un 404. Ici, chaque
route utile de l'API devient une méthode Python qui :

1. ajoute l'adresse de base et le préfixe ``/api/v1`` (les sondes ``/health/*`` sont à la racine) ;
2. envoie la requête avec ``httpx`` (``trust_env=False`` : un proxy déclaré dans l'environnement
   ne doit pas intercepter une adresse locale) ;
3. traduit toute erreur (réseau, 4xx, 5xx) en une seule exception, ``APIError``, que les pages
   affichent avec ``st.error`` : **jamais de trace Python à l'écran**.

Si l'API change d'adresse ou de version, on modifie ce fichier et rien d'autre : aucune URL
n'est écrite ailleurs dans ``nutriscope_front``.

Exemples ::

    from api_client import APIClient, APIError

    api = APIClient()                                  # adresse : API_URL, sinon http://127.0.0.1:8000
    api.health()                                       # {"status": "ok", "version": ..., "database": True, ...}
    page = api.products(nutriscore="A", limit=5)
    print(page["total"], [p["nom"] for p in page["produits"]])
    api.score("3017620422003")["nutriscore"]           # 'E'
    api.substitutes("3017620422003", n=3)["substituts"]

    try:
        api.product("0000000000000")
    except APIError as error:
        print(error.status_code, error.code, error.detail)   # 404 not_found Produit … introuvable

    answer = api.ask("Le Nutella est-il bien noté ?", history=[])
    print(answer["reponse"])
"""

from __future__ import annotations

import os
from typing import Any

import httpx
import streamlit as st

DEFAULT_URL = "http://127.0.0.1:8000"
PREFIX = "/api/v1"
DEFAULT_TIMEOUT_S = 15       # suffisant pour la base et le moteur de substitution
LLM_TIMEOUT_S = 180          # modèle de langage local sur CPU : plusieurs dizaines de secondes sont normales

# Les noms des champs de l'API et leur libellé pour l'écran, utilisés dans les messages d'erreur de validation.
FIELD_LABELS = {
    "code": "code-barres", "limit": "taille de page", "offset": "décalage", "nutriscore": "Nutri-Score",
    "rayon": "rayon", "n": "nombre de substituts", "question": "question", "historique": "historique",
    "content": "contenu", "role": "rôle",
}


class APIError(Exception):
    """Une seule exception pour toutes les erreurs : les pages n'ont qu'un ``except`` à écrire.

    - ``status_code`` : le code HTTP (0 si l'API n'a pas répondu du tout) ;
    - ``detail`` : le message pour l'humain (celui de l'API quand elle en donne un) ;
    - ``code`` : le code machine de l'API (``not_found``, ``business_rule``, ``service_unavailable``),
      ``validation_error`` pour un 422 de Pydantic, ``unreachable`` pour une panne réseau.
    """

    def __init__(self, status_code: int, detail: str, code: str = "error") -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code

    def __str__(self) -> str:
        return self.detail

    @property
    def api_unreachable(self) -> bool:
        """Vrai quand le problème est la liaison avec l'API, pas la demande elle-même."""
        return self.status_code == 0


def api_url() -> str:
    """L'adresse de base de l'API, sans barre oblique finale (variable ``API_URL``, posée par compose)."""
    return os.environ.get("API_URL", DEFAULT_URL).rstrip("/")


def _to_api_error(response: httpx.Response) -> APIError:
    """Transforme une réponse 4xx/5xx en ``APIError`` lisible, quelle que soit sa forme."""
    try:
        body = response.json()
    except ValueError:
        body = {}
    detail = body.get("detail") if isinstance(body, dict) else None
    code = body.get("code") if isinstance(body, dict) else None

    if isinstance(detail, list):
        # 422 de validation : [{"loc": ["path", "code"], "msg": "...", ...}] (l'API traduit déjà « msg » en français)
        parts = []
        for error in detail:
            names = [FIELD_LABELS.get(name, str(name)) for name in error.get("loc", [])
                     if name not in ("body", "query", "path")]
            field = " › ".join(names)
            message = str(error.get("msg", ""))
            parts.append(f"{field} : {message}" if field else message)
        return APIError(response.status_code, "Données invalides — " + " ; ".join(parts), "validation_error")
    if detail:
        return APIError(response.status_code, str(detail), code or "error")
    return APIError(response.status_code, f"Erreur {response.status_code} renvoyée par l'API", code or "error")


class APIClient:
    """Une méthode Python par route utile de l'API. Voir les exemples en tête de module."""

    def __init__(self, base_url: str | None = None, timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
        self.base_url = (base_url or api_url()).rstrip("/")
        # Un seul client httpx réutilisé : il garde la connexion TCP ouverte entre deux appels.
        self._http = httpx.Client(base_url=self.base_url, timeout=timeout_s, trust_env=False)

    # --- Mécanique commune ---------------------------------------------------------------

    def _send(self, method: str, path: str, *, timeout_s: float | None = None, **options: Any) -> httpx.Response:
        """Envoie la requête ; une panne réseau devient ``APIError`` (code 0)."""
        try:
            return self._http.request(method, path, timeout=timeout_s or httpx.USE_CLIENT_DEFAULT, **options)
        except httpx.TimeoutException:
            raise APIError(0, f"L'API n'a pas répondu à temps ({self.base_url}).", "unreachable") from None
        except httpx.HTTPError as error:
            raise APIError(0, f"Impossible de joindre l'API sur {self.base_url} ({error.__class__.__name__}).",
                           "unreachable") from None

    def _request(self, method: str, path: str, *, timeout_s: float | None = None, **options: Any) -> Any:
        """Appelle une route de ``/api/v1`` et renvoie le JSON décodé. Toute erreur devient ``APIError``."""
        response = self._send(method, PREFIX + path, timeout_s=timeout_s, **options)
        if response.is_error:
            raise _to_api_error(response)
        return response.json() if response.content else None

    # --- Exploitation : /health/* (à la racine) ----------------------------------------------

    def health(self) -> dict[str, Any]:
        """``GET /health/ready`` → ``{"status", "version", "environment", "database", "substitution"}``.

        Un 503 (service dégradé) a le même corps : on le renvoie aussi, la page affiche ce qui manque.
        """
        response = self._send("GET", "/health/ready", timeout_s=5)
        if response.status_code not in (200, 503):
            raise _to_api_error(response)
        return response.json()

    def latency(self) -> list[dict[str, Any]]:
        """``GET /health/latency`` : médiane et p95 par route."""
        response = self._send("GET", "/health/latency")
        if response.is_error:
            raise _to_api_error(response)
        return response.json()

    # --- Produits : /products/* ----------------------------------------------------------------

    def products(self, *, limit: int = 20, offset: int = 0, nutriscore: str | None = None,
                 rayon: str | None = None, q: str | None = None) -> dict[str, Any]:
        """``GET /products`` → ``{"total", "limit", "offset", "produits"}``. ``q`` : texte cherché dans le nom ou la marque."""
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if q:
            params["q"] = q
        if nutriscore:
            params["nutriscore"] = nutriscore
        if rayon:
            params["rayon"] = rayon
        return self._request("GET", "/products", params=params)

    def product(self, code: str) -> dict[str, Any]:
        """``GET /products/{code}`` : la fiche produit."""
        return self._request("GET", f"/products/{code}")

    def score(self, code: str) -> dict[str, Any]:
        """``GET /products/{code}/score`` : le Nutri-Score expliqué."""
        return self._request("GET", f"/products/{code}/score")

    def substitutes(self, code: str, n: int = 3) -> dict[str, Any]:
        """``GET /products/{code}/substitutes`` → ``{"code", "substituts"}``."""
        return self._request("GET", f"/products/{code}/substitutes", params={"n": n})

    def scan(self, image: bytes, filename: str, mime_type: str, question: str | None = None) -> dict[str, Any]:
        """``POST /assistant/scan`` (multipart) : la photo d'un produit, et une question facultative.

        Même réponse que ``ask``, plus ``scan`` (statut de la lecture, code du produit retrouvé, alertes).
        """
        data = {"question": question} if question else {}
        return self._request("POST", "/assistant/scan", timeout_s=LLM_TIMEOUT_S,
                             files={"image": (filename, image, mime_type)}, data=data)

    # --- Signalements : POST /reports ----------------------------------------------------------------

    def report(self, code: str, kind: str, message: str | None = None) -> dict[str, Any]:
        """``POST /reports`` : ``kind`` vaut ``produit_manquant`` ou ``incoherence``."""
        return self._request("POST", "/reports", json={"code": code, "type": kind, "message": message or None})

    # --- Assistant : POST /assistant -------------------------------------------------------------

    def ask(self, question: str, history: list[dict[str, Any]]) -> dict[str, Any]:
        """``POST /assistant`` → ``{"reponse", "issue", "modele", "outils", "sources", "latence_s", ...}``.

        L'API est sans état : on renvoie l'historique à chaque question, réduit à ``{"role", "content"}``
        (les sources gardées pour l'affichage ne font pas partie du contrat).
        """
        messages = [{"role": message["role"], "content": message["content"]} for message in history]
        return self._request("POST", "/assistant", timeout_s=LLM_TIMEOUT_S,
                             json={"question": question, "historique": messages})


@st.cache_resource(show_spinner=False)
def _shared_client(class_id: int) -> APIClient:
    """Le client mis en cache, un par version du module (voir ``get_client``)."""
    return APIClient()


def get_client() -> APIClient:
    """Un ``APIClient`` partagé par toutes les sessions et toutes les exécutions.

    ``st.cache_resource`` est fait pour les objets qu'on ne veut créer qu'une fois (connexions,
    clients HTTP) : ils ne sont pas copiés, et ``httpx.Client`` supporte d'être utilisé par
    plusieurs fils d'exécution. Le client ne garde aucune donnée propre à un utilisateur.

    La clé ``id(APIClient)`` change quand Streamlit recharge ce module (modification d'un fichier
    du front) : sans elle, le cache rendrait un client de l'ancien module, qui lèverait l'ancienne
    classe ``APIError`` — que le ``except APIError`` des pages, lui, ne reconnaît plus.
    """
    return _shared_client(id(APIClient))
