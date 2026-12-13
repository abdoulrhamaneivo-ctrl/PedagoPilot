FROM python:3.12-slim AS build

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

RUN apt-get update \
    && apt-get install --no-install-recommends -y gcc libpq-dev \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv==0.12.5

COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:${PATH}" \
    PROJECT_ROOT=/app

WORKDIR /app

RUN apt-get update \
    && apt-get install --no-install-recommends -y libpq5 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 pedago \
    && useradd --system --uid 10001 --gid pedago --no-create-home \
        --home-dir /nonexistent --shell /usr/sbin/nologin pedago \
    && install -d -o 10001 -g 10001 /var/lib/pedago-private/imports \
        /var/lib/pedago-private/reports

COPY --from=build --chown=10001:10001 /build/.venv /app/.venv
COPY --chown=10001:10001 backend/config ./config
COPY --chown=10001:10001 backend/api ./api
COPY --chown=10001:10001 backend/apps ./apps
COPY --chown=10001:10001 backend/ai ./ai
COPY --chown=10001:10001 backend/manage.py ./manage.py
COPY --chown=10001:10001 backend/run_render_free.py ./run_render_free.py

USER 10001:10001

EXPOSE 8000

CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3"]
