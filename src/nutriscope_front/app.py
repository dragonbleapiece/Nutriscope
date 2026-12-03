"""
Le front NutriScope : une application Streamlit qui ne parle **qu'à l'API** (``api_client.py``),
jamais à la base.

Trois pages, déclarées avec ``st.navigation`` à partir de fonctions de ce fichier :
- **Produit** : un code-barres → la fiche, le Nutri-Score expliqué et des substituts mieux notés ;
- **Catalogue** : la liste paginée, filtrable par lettre du Nutri-Score et par rayon ;
- **Assistant** : questions en langage naturel (l'historique est renvoyé à l'API à chaque question).

Ce que fait ce script à chaque exécution (donc à chaque clic, n'importe où dans l'application) :
1. affiche dans la barre latérale l'état de l'API (``GET /health/ready``) ;
2. lance la page courante.

Lancement (depuis ``src/nutriscope_front``, pour que ``.streamlit/config.toml`` soit lu) ::

    API_URL=http://127.0.0.1:8000 streamlit run app.py
"""

from __future__ import annotations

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
EXAMPLE_CODE = "3017620422003"
# Messages d'historique renvoyés à l'API (3 échanges) : le contexte du modèle est petit, et le prompt
# système et les outils en prennent déjà ~3 300 tokens.
HISTORY_SENT = 6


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
    state.show_flash()
    st.header("🔎 Analyser un produit")
    with st.form("search_form"):
        code = st.text_input("Code-barres (EAN-8, UPC-A ou EAN-13)", value=EXAMPLE_CODE, max_chars=13).strip()
        submitted = st.form_submit_button("Analyser")
    if not submitted and "nutriscope_code" not in st.session_state:
        return
    if submitted:
        st.session_state["nutriscope_code"] = code
    code = st.session_state["nutriscope_code"]

    api = get_client()
    try:
        product = api.product(code)
        score = api.score(code)
    except APIError as error:
        ui.show_error(error, "Fiche produit")
        return

    ui.product_card(product)
    if score.get("score_nutriscore") is not None:
        st.caption(f"Nutri-Score : {score['score_nutriscore']} points · éco-score : {score.get('eco_score') or '—'}")
    limit_column, favor_column = st.columns(2)
    with limit_column:
        st.markdown("**À limiter** (ajoutent des points)")
        st.dataframe(ui.nutrients_table(score["a_limiter"]), hide_index=True, width="stretch")
    with favor_column:
        st.markdown("**À favoriser** (retirent des points)")
        st.dataframe(ui.nutrients_table(score["a_favoriser"]), hide_index=True, width="stretch")

    st.subheader("Substituts mieux notés")
    try:
        substitutes = api.substitutes(code, n=5)["substituts"]
    except APIError as error:
        ui.show_error(error, "Substituts")
        return
    if not substitutes:
        st.info("Aucun substitut mieux noté et assez proche (produit déjà classé A, ou rayon trop restreint).")
        return
    for substitute in substitutes:
        label = substitute["nom"] or substitute["code"]
        brand = f" — {substitute['marque']}" if substitute.get("marque") else ""
        st.markdown(f"{substitute['rang']}. **{label}**{brand} · {ui.grade_badge(substitute['nutriscore'])} "
                    f"· code {substitute['code']}")


# --- Page « Catalogue » ------------------------------------------------------------------------------


def catalog_page() -> None:
    st.header("🛒 Catalogue")
    grade_column, rayon_column = st.columns(2)
    grade = grade_column.selectbox("Nutri-Score", ["Tous", *ui.GRADES], key="catalog_grade")
    rayon = rayon_column.text_input("Rayon (groupe PNNS 1)", placeholder="Sugary snacks", key="catalog_rayon").strip()
    page_number = st.number_input("Page", min_value=1, value=1, step=1, key="catalog_page")

    try:
        page = get_client().products(limit=PAGE_SIZE, offset=(page_number - 1) * PAGE_SIZE,
                                     nutriscore=None if grade == "Tous" else grade, rayon=rayon or None)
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
    st.caption("Questions sur les produits et le Nutri-Score. L'assistant refuse les questions médicales.")
    history = state.chat_history()
    if history and st.button("Nouvelle conversation", key="clear_chat_button"):
        state.clear_chat()
        st.rerun()
    for message in history:
        with st.chat_message(message["role"]):
            st.write(message["content"])

    question = st.chat_input("Le Nutella est-il bien noté ? Propose-moi mieux.")
    if not question:
        return
    with st.chat_message("user"):
        st.write(question)
    with st.chat_message("assistant"):
        try:
            with st.spinner("L'assistant réfléchit (plusieurs secondes)…"):
                answer = get_client().ask(question, history=history[-HISTORY_SENT:])
        except APIError as error:
            ui.show_error(error, "Assistant")
            return
        st.write(answer["reponse"])
        st.caption(f"{answer.get('modele') or 'modèle inconnu'} · {answer['latence_s']:.1f} s · {answer['issue']}")
    history.append({"role": "user", "content": question})
    history.append({"role": "assistant", "content": answer["reponse"]})


sidebar_status()
page = st.navigation([
    st.Page(product_page, title="Produit", icon="🔎", url_path="produit", default=True),
    st.Page(catalog_page, title="Catalogue", icon="🛒", url_path="catalogue"),
    st.Page(assistant_page, title="Assistant", icon="🤖", url_path="assistant"),
])
page.run()
