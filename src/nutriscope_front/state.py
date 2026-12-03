"""L'état de la session Streamlit, en un seul endroit.

Streamlit **réexécute tout le script** à chaque interaction (clic, saisie, changement de page).
Les variables Python ordinaires sont donc perdues d'un clic à l'autre ; ce qui doit survivre
(l'historique du chat, un message à afficher après un ``st.rerun()``) vit dans ``st.session_state``,
un dictionnaire propre à chaque onglet de navigateur et conservé tant que l'onglet est ouvert.

Pourquoi centraliser les clés ici plutôt que d'écrire ``st.session_state["nutriscope_chat"]`` dans
chaque page ? Parce qu'une faute de frappe dans une chaîne ne provoque aucune erreur : la
page lit simplement une valeur absente. Avec des constantes, l'éditeur et l'interpréteur nous
protègent. Ce module ne fait **aucun appel HTTP** : il ne connaît que la session.
"""

from __future__ import annotations

from typing import Any

import streamlit as st

# --- Les clés de st.session_state ------------------------------------------------------
# Préfixées par « nutriscope_ » pour ne pas entrer en collision avec les clés que Streamlit crée
# lui-même pour les widgets (``key="..."``).
CHAT_KEY = "nutriscope_chat"         # list[dict] : l'historique de l'assistant ({role, content})
FLASH_KEY = "nutriscope_flash"       # tuple(niveau, texte) : un message à afficher après un st.rerun()
PRODUCT_KEY = "nutriscope_code"      # str : le code-barres du produit affiché sur la page Produit
SEARCH_KEY = "nutriscope_search"     # str : le texte de la dernière recherche par nom
PENDING_QUESTION_KEY = "nutriscope_pending_question"   # str : question à poser en arrivant sur l'assistant


# --- Message « flash » : survivre à un st.rerun() ----------------------------------------------
# Un ``st.success`` écrit avant ``st.rerun()`` disparaît avec le reste de la page ; on le range
# donc dans la session et on l'affiche au début de l'exécution suivante.


def flash(text: str, level: str = "success") -> None:
    st.session_state[FLASH_KEY] = (level, text)


def show_flash() -> None:
    """À appeler en haut de chaque page : affiche puis efface le message en attente."""
    message = st.session_state.pop(FLASH_KEY, None)
    if message is None:
        return
    level, text = message
    if level == "success":
        st.success(text)
    elif level == "warning":
        st.warning(text)
    elif level == "error":
        st.error(text)
    else:
        st.info(text)


# --- Historique du chat ----------------------------------------------------------------------


def chat_history() -> list[dict[str, Any]]:
    """La liste des messages de l'assistant, créée vide au premier accès."""
    return st.session_state.setdefault(CHAT_KEY, [])


def clear_chat() -> None:
    st.session_state[CHAT_KEY] = []


# --- Produit affiché et recherche par nom ----------------------------------------------------------


def selected_product() -> str | None:
    return st.session_state.get(PRODUCT_KEY)


def select_product(code: str | None) -> None:
    """Affiche la fiche de ``code`` ; une recherche par nom en cours est refermée."""
    st.session_state[PRODUCT_KEY] = code
    st.session_state[SEARCH_KEY] = None


def current_search() -> str | None:
    return st.session_state.get(SEARCH_KEY)


def start_search(text: str) -> None:
    """Affiche les résultats de la recherche ``text`` à la place de la fiche."""
    st.session_state[SEARCH_KEY] = text
    st.session_state[PRODUCT_KEY] = None


# --- Question préparée depuis une fiche (NSP-4) ------------------------------------------------------


def prepare_question(text: str) -> None:
    """La page Assistant posera ``text`` à sa prochaine exécution, comme si l'utilisateur l'avait tapée."""
    st.session_state[PENDING_QUESTION_KEY] = text


def pop_pending_question() -> str | None:
    """La question préparée, une seule fois (elle est effacée en la lisant)."""
    return st.session_state.pop(PENDING_QUESTION_KEY, None)
