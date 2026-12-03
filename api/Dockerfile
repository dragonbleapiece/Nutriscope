# syntax=docker/dockerfile:1.7

# ---------- base : socle commun (utilisateur non-root, variables Python) ----------
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src
RUN useradd --create-home --uid 1000 appuser
WORKDIR /app

# ---------- builder : installe les dépendances (jeté après le build) ----------
FROM base AS builder
COPY api/requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --prefix=/install -r requirements.txt

# ---------- dev : rechargement automatique + tests (cible du compose.override.yml) ----------
FROM base AS dev
COPY --from=builder /install /usr/local
COPY api/requirements-dev.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements-dev.txt
COPY --chown=appuser:appuser src ./src
COPY --chown=appuser:appuser models/nutriscore ./models/nutriscore
COPY --chown=appuser:appuser tests/api ./tests/api
USER 1000:1000
EXPOSE 8000
# On ne surveille que le code de l'API : un changement du front (src/nutriscope_front) ne doit pas
# relancer l'API, dont le démarrage (ajustement du moteur de substitution) prend ~2 min.
CMD ["uvicorn", "nutriscope_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--reload-dir", "/app/src/nutriscope_api", "--reload-dir", "/app/src/nutriscope"]

# ---------- test : fait échouer le build si les tests échouent ----------
FROM dev AS test
RUN pytest -q -p no:cacheprovider tests/api

# ---------- runner : image de production, minimale ----------
FROM base AS runner
COPY --from=builder /install /usr/local
COPY --chown=appuser:appuser src ./src
COPY --chown=appuser:appuser models/nutriscore ./models/nutriscore
USER 1000:1000
EXPOSE 8000
# start-period : le moteur de substitution est ajusté sur PostgreSQL au démarrage (≈ 90 s)
HEALTHCHECK --interval=15s --timeout=3s --start-period=180s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health/live', timeout=2)"]
CMD ["uvicorn", "nutriscope_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
