# Backend PÉDAGO PILOT

## Prerequisites

- Docker Compose plugin
- The container and CI run the required Python 3.12 runtime. Local tooling may use Python 3.14 where that is the installed interpreter.
- `uv` for dependency locking and local development

## Run locally

From the repository root:

```sh
cp .env.example .env
docker compose --env-file .env -f infra/docker-compose.yml up --build
```

This Compose file is for local development only: it selects development settings, runs Django `runserver`, and publishes the API port. Do not use it as a production deployment. The runtime image defaults to Gunicorn and runs as UID 10001; production still needs an approved host, domain, reverse proxy and trusted-proxy configuration (D10).

New private-file volumes inherit UID/GID 10001 from the image. If upgrading volumes created by the earlier root-running image, back them up and plan an explicit ownership migration before starting the new image; do not apply a blind recursive permission change to private data.

Apply migrations with `docker compose --env-file .env -f infra/docker-compose.yml exec api python manage.py migrate`. The health endpoint is `/health/`; the generated OpenAPI schema is `/api/v1/schema/`. Compose runs the built image without a host source bind mount; rebuild after backend changes.

The PostgreSQL container is exposed to the host only on loopback at `127.0.0.1:5432` by default (override the host-side port with `POSTGRES_PORT`). For host-side tests using `backend/.venv`, load the same local environment used by Compose, then point Django to the loopback port:

```sh
set -a
. ./.env
set +a
export POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=5432
backend/.venv/bin/pytest
```

The environment configuration is selected with `DJANGO_SETTINGS_MODULE`: `config.settings.dev` locally and `config.settings.prod` behind an HTTPS reverse proxy. Never use the development settings or placeholder values in a deployment. Set `SECURE_TRUSTED_PROXY_IPS` to the proxy's direct peer IPs; the proxy must overwrite `X-Forwarded-Proto`, and its network boundary must prevent direct untrusted access to the app. Verify this against the chosen host before deployment. HSTS remains off by default pending domain approval.

The API keeps session and CSRF cookies `HttpOnly`, `Secure` in production, and `SameSite=Lax`. EP-1 exposes a CSRF-token bootstrap endpoint that returns the masked token in its response body for a separate SPA client to send in `X-CSRFToken`; the client must not read the HttpOnly cookie. The OpenAPI freshness gate compares the validated schema with `schema/openapi.yaml`. The current snapshot has been generated and diff-checked locally with Python 3.14.8; CI still pins Python 3.12. The GitHub workflow was not run in this workspace, which is nested under a parent Git checkout and is not a standalone tracked project checkout.

## Dependency policy

`pyproject.toml` allows Python 3.12–3.14 so the lock and static checks can run on the available local Python 3.14 interpreter. The application runtime remains Python 3.12: Docker and CI explicitly use Python 3.12. `uv.lock` records exact resolved versions for the declared Python range. Update both together with `uv lock` and review `pip-audit` output before merging.

## Demo seed

After applying migrations, run `python manage.py seed_demo --year-start YYYY-MM-DD --year-end YYYY-MM-DD` with development settings. The command requires per-account password environment variables from `.env.example` only for accounts it needs to create. It is disabled when `DEBUG` is false, is idempotent, leaves L2/L3 inactive pending admin activation, marks fictitious module volumes with `DEMO-` codes, and does not invent semester calendar dates. D1 selects L3 DSER 3 S5. GOLDEN-01 is available at `backend/tests/fixtures/imports/GOLDEN-01.pdf`; its real extraction accuracy remains to be measured, and the seed does not create or claim that import fixture.
