"""DTO de l'assistant. L'API est **sans état** : le client renvoie l'historique à chaque question."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

MAX_QUESTION_LENGTH = 1000
MAX_HISTORY = 20


class MessageDTO(BaseModel):
    """Un tour de conversation précédent, au format partagé par les API de LLM."""

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class AssistantRequestDTO(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH,
                          examples=["Le Nutella est-il bien noté ? Propose-moi mieux."])
    historique: list[MessageDTO] = Field(
        default_factory=list, max_length=MAX_HISTORY,
        description="Les tours précédents, du plus ancien au plus récent (vide pour une nouvelle conversation)")


class ToolCallDTO(BaseModel):
    nom: str = Field(examples=["chercher_produit"])
    latence_s: float


class SourceDTO(BaseModel):
    """Un document ou une base sur lesquels s'appuie la réponse."""

    titre: str | None = Field(examples=["Le Nutri-Score : questions-réponses"])
    editeur: str | None = Field(examples=["Santé publique France"])
    url: str | None = Field(default=None, examples=["https://www.santepubliquefrance.fr"])
    page: int | None = Field(default=None, examples=[3])
    mis_a_jour: str | None = Field(default=None, description="Date de mise à jour du document", examples=["2024-01-01"])


class AssistantResponseDTO(BaseModel):
    reponse: str = Field(examples=["Le Nutella est classé E (26 points)…"])
    issue: str = Field(description="answered, clarification, refused_medical, reviewed ou fallback",
                       examples=["answered"])
    modele: str | None = Field(examples=["qwen3-vl-4b-instruct"])
    outils: list[ToolCallDTO] = Field(default_factory=list, description="Les outils appelés pour répondre")
    sources: list[SourceDTO] = Field(
        default_factory=list,
        description="Documents de référence et base de données utilisés (vide : réponse sans source, "
                    "par exemple un refus ou une demande de précision)")
    tokens_entree: int
    tokens_sortie: int
    latence_s: float
