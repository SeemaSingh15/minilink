# Multi-stage Dockerfile for a small, reproducible, non-root production image.
# Works identically in local Docker Compose and on Render / Koyeb free tiers.

# --- Stage 1: Build wheel/site-packages isolated from final runtime ---
FROM python:3.12-slim AS builder

WORKDIR /build
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

COPY requirements.txt .
RUN pip install --prefix=/install -r requirements.txt

# --- Stage 2: Minimal runtime image ---
FROM python:3.12-slim AS runtime

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

# Create an unprivileged user so the container never runs as root.
RUN adduser --disabled-password --gecos "" appuser

COPY --from=builder /install /usr/local
COPY --chown=appuser:appuser app ./app

USER appuser
EXPOSE 8000

# Shell form lets Render inject $PORT dynamically (defaults to 8000 locally).
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
