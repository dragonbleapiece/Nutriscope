"""
Le front NutriScope : une application Streamlit qui ne parle **qu'à l'API** (``api_client.py``),
jamais à la base.

Trois pages, déclarées avec ``st.navigation`` à partir de fonctions de ce fichier :
- **Produit** : un code-barres → la fiche, le Nutri-Score expliqué et des alternatives mieux notées ;
  un nom → la liste des produits trouvés, puis la fiche de celui qu'on choisit ;
- **Catalogue** : la liste paginée, filtrable par nom ou marque, lettre du Nutri-Score et rayon ;
- **Assistant** : questions en langage naturel (l'historique est renvoyé à l'API à chaque question) ; une photo
  se joint dans la zone de saisie, comme dans les messageries.

Ce que fait ce script à chaque exécution (donc à chaque clic, n'importe où dans l'application) :
1. affiche dans la barre latérale l'état de l'API (``GET /health/ready``) ;
2. lance la page courante.

Lancement (depuis ``src/nutriscope_front``, pour que ``.streamlit/config.toml`` soit lu) ::

    API_URL=http://127.0.0.1:8000 streamlit run app.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import streamlit as st

# Pour que ``api_client``, ``state`` et ``ui`` soient importables quel que soit le dossier de lancement.
# ``streamlit run`` l'y met déjà ; on le fait aussi pour ``AppTest`` et pour les lancements inhabituels.
APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

# Ces imports viennent après la mise à jour de sys.path, volontairement (« noqa: E402 » pour ruff).
import state  # noqa: E402
import ui  # noqa: E402
from api_client import APIError, get_client  # noqa: E402

st.set_page_config(page_title="NutriScope", page_icon="🍽️", layout="wide", initial_sidebar_state="expanded")

PAGE_SIZE = 20
SEARCH_LIMIT = 10
MIN_SEARCH_LENGTH = 3     # comme l'API (index trigramme)
# La note de cadrage fixe 1 à 3 alternatives : au-delà, l'utilisatrice en rayon ne les lit plus.
SUBSTITUTES_SHOWN = 3
EXAMPLE_CODE = "3017620422003"
BARCODE = re.compile(r"^(\d{8}|\d{12}|\d{13})$")
# Messages d'historique renvoyés à l'API (3 échanges) : le contexte du modèle est petit, et le prompt
# système et les outils en prennent déjà ~3 300 tokens.
HISTORY_SENT = 6
# La photo jointe à un message (NSP-1) : formats lus par l'API et taille maximale
PHOTO_TYPES = ["jpg", "jpeg", "png", "webp"]
PHOTO_MAX_MB = 8          # comme l'API (``scan_max_bytes``)
PHOTO_PREVIEW_PX = 220
SCAN_DEFAULT_QUESTION = "Quel est ce produit ?"


@st.cache_data(ttl=30, show_spinner=False)
def api_status() -> dict:
    """``GET /health/ready`` mis en cache 30 s : le bandeau est redessiné à chaque clic, inutile d'interroger l'API autant.

    On renvoie un dictionnaire plutôt que de lever une exception, pour que la panne elle-même soit
    mise en cache : sans cela, une API absente serait réinterrogée (et attendue) à chaque exécution.
    """
    try:
        return {"ok": True, "health": get_client().health()}
    except APIError as error:
        return {"ok": False, "error": error.detail}


def sidebar_status() -> None:
    """La barre latérale : état des services. Commune à toutes les pages."""
    with st.sidebar:
        st.title("🍽️ NutriScope")
        status = api_status()
        if not status["ok"]:
            st.error(f"API injoignable : {status['error']}", icon="🔌")
            if st.button("Réessayer", key="retry_api_button", width="stretch"):
                api_status.clear()  # vide le cache : la prochaine exécution réinterroge l'API
                st.rerun()
        else:
            health = status["health"]
            icon = "✅" if health["status"] == "ok" else "⚠️"
            st.caption(f"{icon} API {health['version']} ({health['environment']})")
            st.caption(f"🗄️ Base : {'ok' if health['database'] else 'injoignable'}")
            st.caption(f"🔁 Substituts : {'prêts' if health['substitution'] else 'indisponibles'}")
        st.divider()
        st.caption("Données : © Open Food Facts contributors, licence ODbL.")


# --- Page « Produit » ------------------------------------------------------------------------------


def product_page() -> None:
    """Un code-barres ouvre directement la fiche ; un nom affiche d'abord la liste des produits trouvés."""
    state.show_flash()
    st.header("🔎 Analyser un produit")
    with st.form("search_form"):
        query = st.text_input("Code-barres ou nom du produit", value=EXAMPLE_CODE, max_chars=100,
                              help="EAN-8, UPC-A ou EAN-13 ; sinon le texte est cherché dans le nom et la marque").strip()
        submitted = st.form_submit_button("Analyser")
    if submitted:
        if BARCODE.match(query):
            state.select_product(query)
        elif len(query) < MIN_SEARCH_LENGTH:
            st.warning(f"Saisissez un code-barres ou au moins {MIN_SEARCH_LENGTH} caractères du nom.")
            return
        else:
            state.start_search(query)

    if state.current_search():
        search_results(state.current_search())
    elif state.selected_product():
        product_sheet(state.selected_product())


def product_question(product: dict) -> str:
    """La question posée à l'assistant depuis la fiche (NSP-4). Le code-barres lève toute ambiguïté :
    l'outil ``chercher_produit`` le préfère au nom."""
    name = product["nom"] or "ce produit"
    return (f"Que penser de « {name} » (code-barres {product['code']}) ? "
            "Explique-moi simplement ses qualités nutritionnelles et ce qu'il faut surveiller.")


def search_results(text: str) -> None:
    """Les produits dont le nom ou la marque contient ``text`` ; un clic ouvre la fiche (NSP-2)."""
    try:
        page = get_client().products(q=text, limit=SEARCH_LIMIT)
    except APIError as error:
        ui.show_error(error, "Recherche")
        return
    if not page["total"]:
        st.info(f"Aucun produit ne correspond à « {text} ».")
        return
    shown = len(page["produits"])
    st.caption(f"{page['total']} produit(s) pour « {text} »"
               + (f" — les {shown} premiers : précisez la recherche" if page["total"] > shown else ""))
    for product in page["produits"]:
        ui.product_row(product, key_prefix="search")


def product_sheet(code: str) -> None:
    api = get_client()
    try:
        product = api.product(code)
        score = api.score(code)
    except APIError as error:
        ui.show_error(error, "Fiche produit")
        if error.code == "not_found":
            report_form(code, "produit_manquant")
        return

    ui.product_card(product)
    if st.button("💬 Demander conseil à l'assistant sur ce produit", key="ask_about_product"):
        state.prepare_question(product_question(product))
        st.switch_page(ASSISTANT_PAGE)
    ui.highlights_section(score)
    if score.get("score_nutriscore") is not None:
        st.caption(f"Nutri-Score : {score['score_nutriscore']} points · éco-score : {score.get('eco_score') or '—'}")
    limit_column, favor_column = st.columns(2)
    with limit_column:
        st.markdown("**À limiter** (ajoutent des points)")
        st.dataframe(ui.nutrients_table(score["a_limiter"]), hide_index=True, width="stretch")
    with favor_column:
        st.markdown("**À favoriser** (retirent des points)")
        st.dataframe(ui.nutrients_table(score["a_favoriser"]), hide_index=True, width="stretch")
    report_form(code, "incoherence")
    substitutes_section(code)


def report_form(code: str, kind: str) -> None:
    """Un formulaire repliable : message facultatif, puis ``POST /reports``. Le résultat s'affiche en dessous."""
    with st.expander(ui.REPORT_LABELS[kind]), st.form(f"report_form_{kind}_{code}", clear_on_submit=True):
        message = st.text_area("Précision (facultatif)", max_chars=500,
                               placeholder="Ex. : le sel indiqué semble trop bas. N'écrivez pas de donnée personnelle.")
        if st.form_submit_button("Envoyer le signalement"):
            try:
                get_client().report(code, kind, message.strip())
            except APIError as error:
                ui.show_error(error, "Signalement")
            else:
                st.success("Merci ! Votre signalement a été transmis à l'équipe.")


def substitutes_section(code: str) -> None:
    """Au plus ``SUBSTITUTES_SHOWN`` alternatives mieux notées, triées selon le critère choisi (NSP-3)."""
    title_column, sort_column = st.columns([3, 2], vertical_alignment="bottom")
    title_column.subheader("Alternatives mieux notées")
    order = sort_column.selectbox("Trier par", list(ui.SUBSTITUTE_ORDERS), key="substitute_order",
                                  filter_mode=None)
    try:
        substitutes = get_client().substitutes(code, n=SUBSTITUTES_SHOWN)["substituts"]
    except APIError as error:
        ui.show_error(error, "Alternatives")
        return
    if not substitutes:
        st.info("Aucune alternative mieux notée et assez proche (produit déjà classé A, ou rayon trop restreint).")
        return
    for substitute in ui.sort_substitutes(substitutes, order):
        ui.substitute_row(substitute)


# --- Page « Catalogue » ------------------------------------------------------------------------------


def catalog_page() -> None:
    st.header("🛒 Catalogue")
    text_column, grade_column, rayon_column = st.columns([2, 1, 1])
    text = text_column.text_input("Nom ou marque", placeholder="nutella", key="catalog_text").strip()
    grade = grade_column.selectbox("Nutri-Score", ["Tous", *ui.GRADES], key="catalog_grade")
    rayon = rayon_column.text_input("Rayon (groupe PNNS 1)", placeholder="Sugary snacks", key="catalog_rayon").strip()
    page_number = st.number_input("Page", min_value=1, value=1, step=1, key="catalog_page")

    try:
        page = get_client().products(limit=PAGE_SIZE, offset=(page_number - 1) * PAGE_SIZE,
                                     nutriscore=None if grade == "Tous" else grade, rayon=rayon or None,
                                     q=text if len(text) >= MIN_SEARCH_LENGTH else None)
    except APIError as error:
        ui.show_error(error, "Catalogue")
        return
    pages = max(1, -(-page["total"] // PAGE_SIZE))  # division arrondie au-dessus
    st.caption(f"{page['total']} produit(s) · page {page_number} / {pages}")
    st.dataframe(ui.products_table(page["produits"]), column_config=ui.PRODUCT_COLUMNS,
                 hide_index=True, width="stretch")


# --- Page « Assistant » ------------------------------------------------------------------------------


def assistant_page() -> None:
    st.header("🤖 Assistant")
    st.caption("Questions sur les produits et le Nutri-Score. L'assistant refuse les questions médicales. "
               "📎 dans la zone de saisie : joindre la photo d'un code-barres ou d'une étiquette.")
    history = state.chat_history()
    if history and st.button("Nouvelle conversation", key="clear_chat_button"):
        state.clear_chat()
        st.rerun()
    for index, message in enumerate(history):
        with st.chat_message(message["role"]):
            if message["role"] == "user":
                user_message(message)
            else:
                st.write(message["content"])
                assistant_extras(message, key=f"history_{index}")

    submitted = st.chat_input("Le Nutella est-il bien noté ? Propose-moi mieux. 📎 : joindre une photo",
                              accept_file=True, file_type=PHOTO_TYPES, max_upload_size=PHOTO_MAX_MB,
                              key="chat_input")
    question, photo = read_chat_input(submitted)
    question = question or ("" if photo else state.pop_pending_question() or "")
    if photo is None and not question:
        return
    asked = {"role": "user", "content": question or (SCAN_DEFAULT_QUESTION if photo else ""), "photo": photo}
    with st.chat_message("user"):
        user_message(asked)
    with st.chat_message("assistant"):
        try:
            with st.spinner("L'assistant réfléchit (plusieurs secondes)…"):
                answer = (get_client().scan(photo["bytes"], photo["name"], photo["type"], question or None)
                          if photo else get_client().ask(question, history=history[-HISTORY_SENT:]))
        except APIError as error:
            ui.show_error(error, "Assistant")
            return
        st.write(answer["reponse"])
        message = {"role": "assistant", "content": answer["reponse"], "sources": answer.get("sources", []),
                   "scan": answer.get("scan")}
        assistant_extras(message, key="latest")
        st.caption(f"{answer.get('modele') or 'modèle inconnu'} · {answer['latence_s']:.1f} s · {answer['issue']}")
    history.append(asked)
    history.append(message)


def read_chat_input(submitted) -> tuple[str, dict | None]:
    """Le texte et la photo jointe (NSP-1) d'un envoi de ``st.chat_input`` ; ``("", None)`` sans envoi.

    La photo est jointe dans la zone de saisie elle-même, comme dans les messageries : sur un téléphone, le
    bouton 📎 propose directement l'appareil photo. Une seule photo par message (l'API n'en lit qu'une).
    """
    if submitted is None:
        return "", None
    files = list(submitted.files or [])
    photo = None
    if files:
        upload = files[0]
        photo = {"bytes": upload.getvalue(), "name": upload.name, "type": upload.type}
    return (submitted.text or "").strip(), photo


def user_message(message: dict) -> None:
    """Un message de l'utilisateur : la photo jointe (miniature), puis le texte."""
    if message.get("photo"):
        st.image(message["photo"]["bytes"], width=PHOTO_PREVIEW_PX, caption="📷 Photo envoyée")
    st.write(message["content"])


def assistant_extras(message: dict, key: str) -> None:
    """Sous une réponse : la lecture de la photo, un lien vers la fiche du produit reconnu, puis les sources."""
    scan = message.get("scan")
    ui.scan_block(scan)
    if scan and scan.get("code") and st.button("Voir la fiche du produit", key=f"scan_open_{key}"):
        state.select_product(scan["code"])
        st.switch_page(PRODUCT_PAGE)
    ui.sources_block(message.get("sources", []))


# Les pages sont des objets : ``st.switch_page(ASSISTANT_PAGE)`` y mène depuis la fiche produit.
PRODUCT_PAGE = st.Page(product_page, title="Produit", icon="🔎", url_path="produit", default=True)
CATALOG_PAGE = st.Page(catalog_page, title="Catalogue", icon="🛒", url_path="catalogue")
ASSISTANT_PAGE = st.Page(assistant_page, title="Assistant", icon="🤖", url_path="assistant")

sidebar_status()
page = st.navigation([PRODUCT_PAGE, CATALOG_PAGE, ASSISTANT_PAGE])
page.run()
