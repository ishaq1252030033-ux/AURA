# syntax=docker/dockerfile:1.7@sha256:a57df69d0ea827fb7266491f2813635de6f17269be881f696fbfdf2d83dda33e
FROM python:3.13.1-slim-bookworm@sha256:031ebf3cde9f3719d2db385233bcb18df5162038e9cda20e64e08f49f4b47a2f AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

RUN pip install --no-cache-dir uv==0.13.13

WORKDIR /opt/aura/apps/api

# Install CPU-only locked production dependencies first without retaining uv wheel cache
COPY apps/api/pyproject.toml apps/api/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache

COPY apps/api/README.md ./README.md
COPY apps/api/app ./app

# Install the local non-editable package cleanly and drop non-runtime PyTorch C++ headers/tests
RUN uv sync --frozen --no-dev --no-editable --no-cache \
    && rm -rf /opt/aura/apps/api/.venv/lib/python3.13/site-packages/torch/test \
              /opt/aura/apps/api/.venv/lib/python3.13/site-packages/torch/include \
              /root/.cache

FROM python:3.13.1-slim-bookworm@sha256:031ebf3cde9f3719d2db385233bcb18df5162038e9cda20e64e08f49f4b47a2f

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/var/cache/aura/huggingface \
    AURA_DATASETS_ROOT=/opt/aura/datasets \
    PATH="/opt/aura/apps/api/.venv/bin:$PATH"

RUN groupadd --gid 10001 aura \
    && useradd --uid 10001 --gid aura --create-home --home-dir /home/aura --shell /usr/sbin/nologin aura \
    && mkdir -p /opt/aura/apps/api /opt/aura/datasets /var/lib/aura/uploads /var/cache/aura/huggingface /var/lib/aura/backups \
    && chown -R aura:aura /opt/aura /var/lib/aura /var/cache/aura

WORKDIR /opt/aura/apps/api

COPY --from=builder --chown=aura:aura /opt/aura/apps/api/.venv /opt/aura/apps/api/.venv
COPY --chown=aura:aura apps/api/README.md ./README.md
COPY --chown=aura:aura apps/api/alembic.ini ./alembic.ini
COPY --chown=aura:aura apps/api/app ./app
COPY --chown=aura:aura datasets/benchmark_v1 /opt/aura/datasets/benchmark_v1
COPY --chown=aura:aura datasets/fixtures /opt/aura/datasets/fixtures
COPY --chown=aura:aura datasets/reviews /opt/aura/datasets/reviews

USER aura

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=4 \
    CMD ["python", "-c", "import urllib.request; r = urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3); assert r.status == 200"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
