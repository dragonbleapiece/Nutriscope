"""Route de l'assistant conversationnel.

L'API est sans état : le client envoie la question **et** l'historique de la conversation.
La réponse prend plusieurs secondes (modèle de langage local) : c'est la route lente de l'API,
à surveiller (``llm_request_duration_seconds`` dans Grafana, ``GET /health/latency``).

Exemple ::

    curl -X POST http://127.0.0.1:8000/api/v1/assistant -H "Content-Type: application/json" \\
         -d '{"question": "Le Nutella est-il bien noté ?", "historique": []}'
    curl -X POST http://127.0.0.1:8000/api/v1/assistant/scan -F "image=@etiquette.jpg" -F "question=Est-il bien noté ?"
"""

from __future__ import annotations

from fastapi import APIRouter, File, Form, UploadFile

from nutriscope_api.api.deps import AssistantDep, SettingsDep
from nutriscope_api.core.errors import BusinessRuleError
from nutriscope_api.schemas.assistant import MAX_QUESTION_LENGTH, AssistantRequestDTO, AssistantResponseDTO
from nutriscope_api.schemas.common import error_responses
from nutriscope_api.services import assistant as assistant_service

router = APIRouter(prefix="/assistant", tags=["assistant"])


@router.post("", response_model=AssistantResponseDTO, summary="Poser une question à l'assistant",
             responses=error_responses(422, 503))
def ask(request: AssistantRequestDTO, assistant: AssistantDep) -> AssistantResponseDTO:
    """L'assistant répond à partir du catalogue et des documents de référence (outils : recherche de produit,
    substituts, documents). Il refuse les questions médicales et les sujets hors alimentation.

    ``issue`` dit comment la réponse a été obtenue : ``answered``, ``clarification`` (plusieurs produits
    possibles, l'assistant demande de préciser), ``refused_medical``, ``reviewed`` ou ``fallback``.
    503 : modèle de langage ou index injoignable. Compter plusieurs secondes par réponse.
    """
    history = [message.model_dump() for message in request.historique]
    return AssistantResponseDTO(**assistant_service.ask(assistant, request.question, history))


IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp")
DEFAULT_SCAN_QUESTION = "Quel est ce produit ? Est-il bien noté ? Propose-moi mieux si possible."


@router.post("/scan", response_model=AssistantResponseDTO, summary="Envoyer la photo d'un produit à l'assistant",
             responses=error_responses(422, 503))
def scan(assistant: AssistantDep, settings: SettingsDep,
         image: UploadFile = File(description="Photo du code-barres ou de l'étiquette (JPEG, PNG ou WebP)"),
         question: str = Form(default=DEFAULT_SCAN_QUESTION, min_length=1, max_length=MAX_QUESTION_LENGTH)
         ) -> AssistantResponseDTO:
    """Le « scan » de NutriScope (NSP-1) : le scanner lit la photo (chiffres du code-barres, nom, tableau
    nutritionnel), vérifie la clé de contrôle du code-barres et cherche le produit dans le catalogue ; puis
    l'assistant répond à la question à partir de ce résultat. ``scan`` dit ce qui a été lu et retrouvé.

    422 : fichier qui n'est pas une image acceptée, ou trop lourd. Compter plusieurs secondes de plus qu'une
    question seule (une lecture par le modèle de vision).
    """
    if image.content_type not in IMAGE_TYPES:
        raise BusinessRuleError(f"Format d'image non accepté ({image.content_type}) : JPEG, PNG ou WebP")
    content = image.file.read(settings.scan_max_bytes + 1)
    if len(content) > settings.scan_max_bytes:
        raise BusinessRuleError(f"Image trop lourde : {settings.scan_max_bytes // 1_000_000} Mo au plus")
    if not content:
        raise BusinessRuleError("Image vide")
    return AssistantResponseDTO(**assistant_service.ask(assistant, question, [], image=content))
