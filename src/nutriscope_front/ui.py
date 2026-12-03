"""Petites aides d'affichage partagées par les pages : libellés, formats, erreurs.

Rien d'ici ne parle à l'API (c'est ``api_client.py``) ; les boutons « Voir la fiche » passent par ``state.py``.
Le but est d'écrire une fois ce que toutes les pages répètent : une lettre de Nutri-Score en
couleur, une valeur inconnue affichée « — », une ``APIError`` montrée toujours de la même façon.
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

import state
from api_client import APIError

# Les lettres du Nutri-Score et leur pastille pour l'écran.
GRADE_BADGES = {"A": "🟢 A", "B": "🔵 B", "C": "🟡 C", "D": "🟠 D", "E": "🔴 E"}
GRADES = list(GRADE_BADGES)

# Les nutriments renvoyés par l'API et leur libellé (pour 100 g).
NUTRIENT_LABELS = {
    "kcal": "Énergie (kcal)", "lipides": "Matières grasses (g)", "satures": "dont saturées (g)",
    "sucres": "Sucres (g)", "sel": "Sel (g)", "fibres": "Fibres (g)", "proteines": "Protéines (g)",
    "fruits_legumes_pct": "Fruits et légumes (%)",
}


def grade_badge(grade: str | None) -> str:
    """« E » → « 🔴 E » ; ``None`` → « non calculé »."""
    return GRADE_BADGES.get(grade or "", "non calculé")


def show_error(error: APIError, context: str = "") -> None:
    """Toujours la même présentation, et un conseil quand l'API est injoignable. Jamais de trace Python."""
    prefix = f"{context} : " if context else ""
    if error.api_unreachable:
        st.error(f"{prefix}{error.detail}", icon="🔌")
        st.caption("Vérifiez que l'API est lancée (`uvicorn nutriscope_api.main:app --app-dir src`) "
                   "et l'adresse `API_URL`.")
    elif error.code == "not_found":
        st.warning(f"{prefix}{error.detail}", icon="🔎")
    else:
        st.error(f"{prefix}{error.detail}", icon="⚠️")


def products_table(products: list[dict[str, Any]]) -> pd.DataFrame:
    """Les produits de l'API en DataFrame prêt pour ``st.dataframe`` (colonnes choisies et ordonnées)."""
    columns = ["code", "nom", "marque", "nutriscore", "nova", "rayon", "quantite"]
    if not products:
        return pd.DataFrame(columns=columns)
    table = pd.DataFrame(products)[columns].copy()
    table["nutriscore"] = table["nutriscore"].map(grade_badge)
    return table


PRODUCT_COLUMNS = {
    "code": st.column_config.TextColumn("Code-barres", width="small"),
    "nom": st.column_config.TextColumn("Produit", width="large"),
    "marque": st.column_config.TextColumn("Marque", width="medium"),
    "nutriscore": st.column_config.TextColumn("Nutri-Score", width="small"),
    "nova": st.column_config.NumberColumn("NOVA", width="small"),
    "rayon": st.column_config.TextColumn("Rayon", width="medium"),
    "quantite": st.column_config.TextColumn("Quantité", width="small"),
}


def nutrients_table(values: dict[str, float | None]) -> pd.DataFrame:
    """``{"sucres": 56.3, "fibres": None}`` → tableau « Nutriment / Pour 100 g » (inconnu : « — »)."""
    rows = [{"Nutriment": NUTRIENT_LABELS.get(name, name), "Pour 100 g": "—" if value is None else f"{value:g}"}
            for name, value in values.items()]
    return pd.DataFrame(rows, columns=["Nutriment", "Pour 100 g"])


def product_card(product: dict[str, Any]) -> None:
    """La fiche d'un produit (``ProductDTO``)."""
    st.subheader(product["nom"] or f"Produit {product['code']}")
    grade_column, nova_column, rayon_column = st.columns(3)
    grade_column.metric("Nutri-Score", grade_badge(product["nutriscore"]),
                        help="Points : plus c'est bas, mieux c'est")
    nova_column.metric("NOVA", product["nova"] or "—", help="1 à 4 : degré de transformation")
    rayon_column.metric("Rayon", product["rayon"] or "—")
    details = [f"Code {product['code']}"]
    if product.get("marque"):
        details.append(f"marque : {product['marque']}")
    if product.get("quantite"):
        details.append(product["quantite"])
    st.caption(" · ".join(details))
    if product.get("labels"):
        st.write("Labels : " + ", ".join(product["labels"]))
    if product.get("donnees_incompletes"):
        st.info("Données incomplètes : le Nutri-Score ou un nutriment manque pour ce produit.")
    if product.get("ingredients"):
        with st.expander("Ingrédients"):
            st.write(product["ingredients"])


def open_product(code: str) -> None:
    """Rappel d'un bouton « Voir la fiche » : exécuté avant la page, qui affiche alors la fiche de ``code``."""
    state.select_product(code)


def product_row(product: dict[str, Any], key_prefix: str) -> None:
    """Une ligne de résultat : nom, marque, Nutri-Score et un bouton qui ouvre la fiche."""
    text_column, button_column = st.columns([5, 1], vertical_alignment="center")
    brand = f" — {product['marque']}" if product.get("marque") else ""
    quantity = f" · {product['quantite']}" if product.get("quantite") else ""
    text_column.markdown(f"**{product['nom'] or product['code']}**{brand} · {grade_badge(product['nutriscore'])}"
                         f"{quantity}")
    button_column.button("Voir la fiche", key=f"{key_prefix}_{product['code']}", on_click=open_product,
                         args=(product["code"],), width="stretch")


# Critères de tri des alternatives : libellé → clé de tri (l'API les renvoie déjà classées : ``rang``)
SUBSTITUTE_ORDERS = {
    "Recommandation": lambda substitute: substitute["rang"],
    "Nutri-Score": lambda substitute: (substitute["nutriscore"] or "Z", substitute["rang"]),
    "Proximité avec le produit": lambda substitute: substitute["distance"],
}


def sort_substitutes(substitutes: list[dict[str, Any]], order: str) -> list[dict[str, Any]]:
    return sorted(substitutes, key=SUBSTITUTE_ORDERS[order])


def substitute_row(substitute: dict[str, Any]) -> None:
    """Une alternative : nom, marque, Nutri-Score, labels partagés, et un bouton qui ouvre sa fiche."""
    text_column, button_column = st.columns([5, 1], vertical_alignment="center")
    brand = f" — {substitute['marque']}" if substitute.get("marque") else ""
    shared = f" · {substitute['labels_partages']} label(s) en commun" if substitute.get("labels_partages") else ""
    text_column.markdown(f"**{substitute['nom'] or substitute['code']}**{brand} · "
                         f"{grade_badge(substitute['nutriscore'])}{shared}")
    button_column.button("Voir la fiche", key=f"substitute_{substitute['code']}", on_click=open_product,
                         args=(substitute["code"],), width="stretch")
