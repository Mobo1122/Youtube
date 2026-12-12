# yt-ui-api — FastAPI process serving the Midnight Control API.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install dependencies. Copy pyproject first for better layer caching.
COPY pyproject.toml /app/
RUN pip install --upgrade pip && \
    pip install \
      "anthropic>=0.39.0" "elevenlabs>=2.37.0" "openai>=1.30.0" \
      "httpx>=0.27.0" "ffmpeg-python>=0.2.0" "Pillow>=10.4.0" \
      "google-api-python-client>=2.150.0" "google-auth-oauthlib>=1.2.1" \
      "pyyaml>=6.0.2" "click>=8.1.7" "fal-client>=0.5.0" "pydantic>=2.9.0" \
      "fastapi>=0.115.0" "uvicorn[standard]>=0.32.0" "sse-starlette>=2.1.3"

# Copy source
COPY src/ /app/src/
COPY channels/ /app/channels/
COPY scripts/ /app/scripts/

# Run as root to share the studio/ volume with yt-studio (which runs as root).
# Non-root would require uid alignment with the host studio/ owner.

EXPOSE 8000

# Healthcheck via curl — install curl as root first if we need it.
# Prefer python one-liner to avoid adding curl.
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request, sys; urllib.request.urlopen('http://localhost:8000/api/healthz').read()" || exit 1

CMD ["uvicorn", "src.ui_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
