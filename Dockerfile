# Packages Blush's website so a hosting service can run it.
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 FASTEMBED_CACHE_PATH=/app/models BLUSH_WEB_DATA=/tmp/blush
COPY requirements-web.txt .
RUN pip install --no-cache-dir -r requirements-web.txt
# Download the embedding model while building, so the first visitor doesn't wait for it.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('nomic-ai/nomic-embed-text-v1.5-Q')"
COPY core.py ./
COPY web ./web
# Don't run as the all-powerful root user: if someone ever broke in, they'd have fewer rights.
RUN useradd --create-home blush && mkdir -p /tmp/blush && chown -R blush /tmp/blush /app
USER blush
# Most hosts set PORT; Hugging Face Spaces uses 7860.
# TRUST_PROXY=1: hosts put a proxy in front, which passes on the visitor's real address.
ENV TRUST_PROXY=1
CMD ["sh", "-c", "uvicorn web.server:app --host 0.0.0.0 --port ${PORT:-7860}"]
