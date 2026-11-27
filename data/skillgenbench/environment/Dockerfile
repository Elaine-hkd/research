# Local light template for SkillGenBench; upstream publishes no image or Dockerfile.
# Pin and extend task-specific dependencies before treating scores as comparable.
FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends bash ca-certificates git ripgrep \
    && rm -rf /var/lib/apt/lists/*

# PDFPlumber_gtb01/02 smoke tests; additional tasks need their own pinned runtime.
RUN python -m pip install --no-cache-dir pdfplumber==0.11.4

WORKDIR /workspace
