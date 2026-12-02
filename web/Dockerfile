# syntax=docker/dockerfile:1.7
# Front Streamlit (src/nutriscope_front) : parle à l'API FastAPI en HTTP (API_URL), jamais à la base.

# ---------- base : socle commun (utilisateur non-root, variables Python et Streamlit) ----------
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    # Conteneur en lecture seule : Streamlit écrit son état (~/.streamlit) dans le tmpfs /tmp
    HOME=/tmp \
    STREAMLIT_SERVER_PORT=8080 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
RUN useradd --create-home --uid 1000 appuser
WORKDIR /app

# ---------- builder : installe les dépendances (jeté après le build) ----------
FROM base AS builder
COPY web/requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --prefix=/install -r requirements.txt

# ---------- dev : rechargement à chaque sauvegarde (cible du compose.override.yml) ----------
FROM base AS dev
COPY --from=builder /install /usr/local
COPY --chown=appuser:appuser src/nutriscope_front ./src/nutriscope_front
# Lancé depuis le dossier du front pour que Streamlit y trouve .streamlit/config.toml
WORKDIR /app/src/nutriscope_front
# Polling : les événements fichiers ne traversent pas les bind mounts sous Windows / macOS
ENV STREAMLIT_SERVER_RUN_ON_SAVE=true \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=poll
USER 1000:1000
EXPOSE 8080
CMD ["streamlit", "run", "app.py"]

# ---------- runner : image de production, minimale ----------
FROM base AS runner
COPY --from=builder /install /usr/local
COPY --chown=appuser:appuser src/nutriscope_front ./src/nutriscope_front
WORKDIR /app/src/nutriscope_front
ENV STREAMLIT_SERVER_FILE_WATCHER_TYPE=none
USER 1000:1000
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8080/_stcore/health', timeout=2)"]
CMD ["streamlit", "run", "app.py"]
