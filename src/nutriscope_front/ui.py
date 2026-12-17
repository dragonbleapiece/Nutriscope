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


def number(value: float) -> str:
    """Nombre à la française : 0.2 → « 0,2 »."""
    return f"{value:g}".replace(".", ",")


def percent(fraction: float) -> str:
    """0.831 → « 83 % »."""
    return f"{round(100 * fraction)} %"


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


def sources_block(sources: list[dict[str, Any]]) -> None:
    """Les sources d'une réponse de l'assistant (NSP-16), repliées sous la réponse ; aucune : on le dit."""
    if not sources:
        st.caption("Réponse sans source documentaire.")
        return
    with st.expander(f"Sources ({len(sources)})"):
        for source in sources:
            title = source.get("titre") or "Document"
            title = f"[{title}]({source['url']})" if source.get("url") else title
            details = [part for part in (source.get("editeur"),
                                         f"page {source['page']}" if source.get("page") else None,
                                         f"mis à jour le {source['mis_a_jour']}" if source.get("mis_a_jour") else None)
                       if part]
            st.markdown(f"- {title}" + (f" — {', '.join(details)}" if details else ""))


SCAN_STATUSES = {
    "verifie": ("success", "Produit reconnu dans le catalogue"),
    "non_verifie": ("warning", "Étiquette lue, mais produit introuvable dans le catalogue : les valeurs viennent "
                               "de la photo et n'ont pas été vérifiées"),
    "illisible": ("warning", "Photo illisible : rapprochez-vous du code-barres, avec un bon éclairage, et réessayez"),
}


def scan_block(scan: dict[str, Any] | None) -> None:
    """Ce que le scanner a lu sur la photo (NSP-1) : statut, produit retrouvé, alertes de lecture."""
    if not scan:
        return
    level, text = SCAN_STATUSES.get(scan.get("statut"), SCAN_STATUSES["illisible"])
    name = f" : **{scan['nom']}** (code {scan['code']})" if scan.get("code") else ""
    (st.success if level == "success" else st.warning)(f"📷 {text}{name}.")
    for alert in scan.get("alertes") or []:
        st.caption(f"⚠️ {alert}")


def nutrients_table(values: dict[str, float | None]) -> pd.DataFrame:
    """``{"sucres": 56.3, "fibres": None}`` → tableau « Nutriment / Pour 100 g » (inconnu : « — »)."""
    rows = [{"Nutriment": NUTRIENT_LABELS.get(name, name), "Pour 100 g": "—" if value is None else f"{value:g}"}
            for name, value in values.items()]
    return pd.DataFrame(rows, columns=["Nutriment", "Pour 100 g"])


# Origine de la lettre (``nutriscore_source`` de l'API) : libellé de la métrique et phrase sous la fiche
SOURCE_LABELS = {"officiel": "Nutri-Score", "predit": "Nutri-Score estimé"}
INSUFFICIENT_DATA = "Données insuffisantes pour estimer le score"


def score_origin(product: dict[str, Any]) -> tuple[str, str]:
    """``(niveau, phrase)`` qui dit d'où vient la lettre et quelle confiance lui accorder (NSP-5, NSP-7).

    L'indice de confiance est **toujours** affiché : « officiel » pour un score d'Open Food Facts,
    un pourcentage pour une estimation.
    """
    source, confidence = product.get("nutriscore_source"), product.get("confiance")
    if source == "officiel":
        return "info", "Indice de confiance : score officiel, calculé par Open Food Facts à partir de l'étiquette."
    if source == "predit":
        return "info", (f"Indice de confiance : {percent(confidence)}. L'étiquette ne donne pas le Nutri-Score : "
                        "cette lettre est **estimée** par notre modèle à partir des valeurs nutritionnelles.")
    if source == "donnees_insuffisantes":
        detail = (f" (confiance du modèle : {percent(confidence)}, trop faible pour afficher une lettre)"
                  if confidence is not None else " : il manque trop de valeurs nutritionnelles sur la fiche")
        return "warning", f"{INSUFFICIENT_DATA}{detail}."
    return "warning", "Nutri-Score non disponible pour ce produit pour le moment."


# Photos Open Food Facts (``images`` de l'API) : largeurs d'affichage, en pixels
PHOTO_WIDTH_PX = 220
THUMBNAIL_WIDTH_PX = 56
PHOTO_CREDIT = "Photo : contributeurs Open Food Facts, licence CC BY-SA."


def image_link(product: dict[str, Any], kind: str, small: bool = False) -> str | None:
    """Le lien d'une photo du produit (``produit``, ``ingredients`` ou ``nutrition``), ou ``None``.

    ``small`` : la miniature d'abord (listes), sinon la pleine taille d'abord (fiche) ; l'autre en secours.
    """
    image = (product.get("images") or {}).get(kind) or {}
    order = ("miniature", "url") if small else ("url", "miniature")
    return next((image[key] for key in order if image.get(key)), None)


def product_photos(product: dict[str, Any]) -> None:
    """Les photos de l'étiquette (ingrédients, tableau nutritionnel), repliées : elles sont grandes."""
    photos = {label: link for label, link in (("Ingrédients", image_link(product, "ingredients")),
                                              ("Tableau nutritionnel", image_link(product, "nutrition"))) if link}
    if not photos:
        return
    with st.expander("📷 Photos de l'étiquette"):
        for column, (label, link) in zip(st.columns(len(photos)), photos.items()):
            column.image(link, caption=label, width="stretch")
        st.caption(PHOTO_CREDIT)


def product_card(product: dict[str, Any]) -> None:
    """La fiche d'un produit (``ProductDTO``) : la photo à gauche quand il y en a une."""
    photo = image_link(product, "produit")
    if photo:
        photo_column, card_column = st.columns([1, 3])
        photo_column.image(photo, width=PHOTO_WIDTH_PX)
        photo_column.caption(PHOTO_CREDIT)
        with card_column:
            product_details(product)
    else:
        product_details(product)
    product_photos(product)


def product_details(product: dict[str, Any]) -> None:
    """Nom, Nutri-Score, NOVA, rayon, labels, origine de la lettre et ingrédients."""
    st.subheader(product["nom"] or f"Produit {product['code']}")
    grade_column, nova_column, rayon_column = st.columns(3)
    grade_column.metric(SOURCE_LABELS.get(product.get("nutriscore_source"), "Nutri-Score"),
                        grade_badge(product["nutriscore"]), help="De A (meilleur) à E")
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
    level, origin = score_origin(product)
    (st.warning if level == "warning" else st.caption)(origin)
    if product.get("donnees_incompletes") and product.get("nutriscore_source") == "officiel":
        st.caption("Certaines valeurs nutritionnelles manquent sur la fiche (affichées « — »).")
    if product.get("ingredients"):
        with st.expander("Ingrédients"):
            st.write(product["ingredients"])


def open_product(code: str) -> None:
    """Rappel d'un bouton « Voir la fiche » : exécuté avant la page, qui affiche alors la fiche de ``code``."""
    state.select_product(code)


def product_row(product: dict[str, Any], key_prefix: str) -> None:
    """Une ligne de résultat : miniature, nom, marque, Nutri-Score et un bouton qui ouvre la fiche."""
    photo_column, text_column, button_column = st.columns([0.6, 5, 1], vertical_alignment="center")
    thumbnail = image_link(product, "produit", small=True)
    if thumbnail:
        photo_column.image(thumbnail, width=THUMBNAIL_WIDTH_PX)
    else:
        photo_column.markdown("📦")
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


# --- Points forts et points à surveiller (NSP-5) ------------------------------------------------------------
# Seuils pour 100 g. « À surveiller » : seuils « élevé » des repères nutritionnels de la Food Standards Agency
# (étiquetage tricolore britannique) ; « points forts » : allégations nutritionnelles européennes (règlement
# CE 1924/2006 : « source de fibres » dès 3 g, « source de protéines » dès 12 % de l'énergie) et seuil à partir
# duquel le Nutri-Score compte les fruits et légumes (40 %). Le ton reste informatif : on décrit le produit,
# on ne juge pas la personne qui l'achète.
HIGH_THRESHOLDS = {"sucres": (22.5, "sucres"), "satures": (5.0, "graisses saturées"), "sel": (1.5, "sel")}
LOW_THRESHOLDS = {"sucres": (5.0, "sucres"), "satures": (1.5, "graisses saturées"), "sel": (0.3, "sel")}
FIBER_SOURCE_G = 3.0
PROTEIN_ENERGY_SHARE = 0.12
FRUITS_VEGETABLES_PCT = 40.0


def nutrition_highlights(score: dict[str, Any]) -> tuple[list[str], list[str]]:
    """``(points forts, points à surveiller)`` en phrases simples, à partir du ``ScoreDTO``. Valeur inconnue : rien."""
    limit, favor = score.get("a_limiter", {}), score.get("a_favoriser", {})
    strengths, watch = [], []
    for key, (threshold, label) in HIGH_THRESHOLDS.items():
        value = limit.get(key)
        if value is not None and value > threshold:
            watch.append(f"Riche en {label} ({number(value)} g pour 100 g) : plutôt à garder pour de temps en temps.")
    for key, (threshold, label) in LOW_THRESHOLDS.items():
        value = limit.get(key)
        if value is not None and value <= threshold:
            strengths.append(f"Peu de {label} ({number(value)} g pour 100 g).")
    fibres = favor.get("fibres")
    if fibres is not None and fibres >= FIBER_SOURCE_G:
        strengths.append(f"Source de fibres ({number(fibres)} g pour 100 g).")
    proteins, kcal = favor.get("proteines"), limit.get("kcal")
    if proteins is not None and kcal and 4 * proteins / kcal >= PROTEIN_ENERGY_SHARE:
        strengths.append(f"Source de protéines ({number(proteins)} g pour 100 g).")
    fruits = favor.get("fruits_legumes_pct")
    if fruits is not None and fruits >= FRUITS_VEGETABLES_PCT:
        strengths.append(f"Riche en fruits, légumes ou légumineuses ({number(fruits)} %).")
    return strengths, watch


def highlights_section(score: dict[str, Any]) -> None:
    strengths, watch = nutrition_highlights(score)
    if not strengths and not watch:
        return
    strength_column, watch_column = st.columns(2)
    with strength_column:
        st.markdown("**👍 Points forts**")
        for sentence in strengths or ["Rien de particulier à signaler."]:
            st.markdown(f"- {sentence}")
    with watch_column:
        st.markdown("**👀 Points à surveiller**")
        for sentence in watch or ["Rien de particulier à signaler."]:
            st.markdown(f"- {sentence}")


# --- Signalement (NSP-7) ----------------------------------------------------------------------------------

REPORT_LABELS = {"produit_manquant": "Signaler ce produit manquant", "incoherence": "Signaler une incohérence"}
