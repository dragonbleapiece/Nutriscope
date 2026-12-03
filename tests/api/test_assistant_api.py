"""Route de l'assistant : réponse, historique transmis, validation, indisponibilité."""

from __future__ import annotations

import pytest

from api_fakes import FakeAssistant

URL = "/api/v1/assistant"


def test_assistant_answers(client, assistant):
    response = client.post(URL, json={"question": "Le Nutella est-il bien noté ?"})
    assert response.status_code == 200
    body = response.json()
    assert body["reponse"] == "Le Nutella est classé E."
    assert body["issue"] == "answered"
    assert body["modele"] == "fake-model"
    assert body["outils"] == [{"nom": "chercher_produit", "latence_s": 0.01}]
    assert body["tokens_entree"] == 120 and body["tokens_sortie"] == 12
    assert [source["editeur"] for source in body["sources"]] == ["Open Food Facts contributors (licence ODbL)"]
    assert assistant.calls == [("Le Nutella est-il bien noté ?", [])]


def test_history_is_passed_to_the_assistant(client, assistant):
    history = [{"role": "user", "content": "Parle-moi du Nutella"},
               {"role": "assistant", "content": "Le Nutella est classé E."}]
    response = client.post(URL, json={"question": "Pourquoi ?", "historique": history})
    assert response.status_code == 200
    assert assistant.calls == [("Pourquoi ?", history)]


def test_empty_question_is_422(client, assistant):
    response = client.post(URL, json={"question": ""})
    assert response.status_code == 422
    assert response.json()["detail"][0]["msg"] == "Ne doit pas être vide"
    assert assistant.calls == []


def test_missing_question_is_422(client):
    response = client.post(URL, json={})
    assert response.status_code == 422
    assert response.json()["detail"][0]["msg"] == "Champ obligatoire"


def test_bad_history_role_is_422(client):
    response = client.post(URL, json={"question": "Et alors ?", "historique": [{"role": "system", "content": "x"}]})
    assert response.status_code == 422


def test_model_down_is_503(app_factory):
    client = app_factory(assistant_factory=lambda _: FakeAssistant(outcome="error: ConnectError"))
    response = client.post(URL, json={"question": "Le Nutella est-il bien noté ?"})
    assert response.status_code == 503
    assert response.json()["code"] == "service_unavailable"


def test_assistant_that_cannot_be_built_is_503(app_factory):
    def broken(_):
        raise ConnectionError("Chroma injoignable (faux)")

    client = app_factory(assistant_factory=broken)
    response = client.post(URL, json={"question": "Bonjour"})
    assert response.status_code == 503
    assert "Chroma injoignable" in response.json()["detail"]


def test_assistant_is_built_once(app_factory):
    built = []

    def factory(_):
        built.append(1)
        return FakeAssistant()

    client = app_factory(assistant_factory=factory)
    client.post(URL, json={"question": "Un"})
    client.post(URL, json={"question": "Deux"})
    assert built == [1]


# --- POST /assistant/scan (NSP-1) ---------------------------------------------------------------------

SCAN_URL = "/api/v1/assistant/scan"
JPEG = b"\xff\xd8\xff\xe0fake-jpeg"


def test_photo_is_sent_to_the_assistant(client, assistant):
    response = client.post(SCAN_URL, files={"image": ("photo.jpg", JPEG, "image/jpeg")},
                           data={"question": "Est-il bien noté ?"})
    assert response.status_code == 200
    body = response.json()
    assert body["scan"] == {"statut": "verifie", "code": "3017620422003", "nom": "Nutella",
                            "code_lu": "3017620422003", "alertes": []}
    assert assistant.images == [JPEG] and assistant.calls == [("Est-il bien noté ?", [])]


def test_photo_without_question_gets_the_default_one(client, assistant):
    assert client.post(SCAN_URL, files={"image": ("p.png", b"png", "image/png")}).status_code == 200
    assert assistant.calls[0][0].startswith("Quel est ce produit ?")


def test_plain_question_has_no_scan(client):
    assert client.post(URL, json={"question": "Bonjour"}).json()["scan"] is None


@pytest.mark.parametrize("files, detail", [
    ({"image": ("doc.pdf", b"%PDF", "application/pdf")}, "Format d'image non accepté"),
    ({"image": ("vide.jpg", b"", "image/jpeg")}, "Image vide"),
])
def test_invalid_photo_is_422(client, assistant, files, detail):
    response = client.post(SCAN_URL, files=files)
    assert response.status_code == 422 and response.json()["detail"].startswith(detail)
    assert assistant.calls == []


def test_too_heavy_photo_is_422(app_factory, settings):
    client = app_factory()
    client.app.state.settings = settings.model_copy(update={"scan_max_bytes": 10})
    response = client.post(SCAN_URL, files={"image": ("p.jpg", b"x" * 11, "image/jpeg")})
    assert response.status_code == 422 and "trop lourde" in response.json()["detail"]


def test_missing_photo_is_422(client):
    assert client.post(SCAN_URL, data={"question": "?"}).status_code == 422
