# syntax=docker/dockerfile:1
# ── Stage: runtime ────────────────────────────────────────────────────────────
FROM python:3.11-slim

# Prevent .pyc files and enable unbuffered stdout/stderr
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install system packages needed by psycopg2-binary and Pillow
RUN apt-get update && apt-get install -y --no-install-recommends \
        libpq5 \
        curl \
    && rm -rf /var/lib/apt/lists/*

# Copy and install Python dependencies first (layer cache)
COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-dev.txt

# Optional CPU-only Transformers runtime for the real TrOCR provider. Model
# weights are downloaded lazily on first inference, never during image build.
COPY requirements-ocr.txt ./
ARG INSTALL_TROCR=false
RUN if [ "$INSTALL_TROCR" = "true" ]; then \
      pip install --no-cache-dir -r requirements-ocr.txt; \
    fi

# Copy application source
COPY . .

# Create upload directory
RUN mkdir -p /app/uploads

# Expose application port
EXPOSE 8000

# Startup: wait for DB, run migrations, then start uvicorn
# The entrypoint script handles DB readiness and migration.
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]
