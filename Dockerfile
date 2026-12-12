# Build frontend
FROM node:20-alpine AS frontend-build
WORKDIR /app
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Production image
FROM python:3.11-slim

# Install media inspection and MKV editing tools. Writes remain opt-in.
RUN apt-get update && \
    apt-get install -y --no-install-recommends mediainfo mkvtoolnix && \
    mkvmerge --version && mkvpropedit --version && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies
COPY backend/requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt && pip check

# Copy backend code
COPY LICENSE ./LICENSE
COPY backend/app ./app

# Copy frontend build
COPY --from=frontend-build /app/dist ./static

# Create non-root user and data directory
RUN groupadd --gid 1000 appuser && \
    useradd --uid 1000 --gid appuser --shell /bin/bash --create-home appuser && \
    mkdir -p /app/data && \
    chown -R appuser:appuser /app

USER appuser

# Environment
ARG BUILD_REVISION=development
ENV BUILD_REVISION=${BUILD_REVISION}
LABEL org.opencontainers.image.revision=${BUILD_REVISION}
ENV PYTHONUNBUFFERED=1 ENVIRONMENT=production MEDIA_WRITES_ENABLED=false

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health')" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
