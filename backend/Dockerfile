# Built from the repository root (docker-compose.yml: context ".", dockerfile backend/Dockerfile);
# backend/Dockerfile.dockerignore keeps everything else, .env included, out of the build.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

# fonts-noto-core: Arabic-capable font for the PDFs (see services/exports.py).
# EXTRA_FONTS: more Debian font packages, e.g. "fonts-noto-cjk" for Chinese/Japanese/Korean names.
ARG EXTRA_FONTS=""
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-noto-core ${EXTRA_FONTS} \
    && rm -rf /var/lib/apt/lists/*

# Same layout as the repository and the native install: the API serves the agent files from
# ../deploy and ../scripts relative to backend/ (app/api/agent_files.py).
WORKDIR /srv/backend
COPY backend/requirements.lock backend/pyproject.toml backend/alembic.ini ./
RUN pip install --no-cache-dir -r requirements.lock
COPY backend/app ./app
COPY backend/migrations ./migrations
RUN pip install --no-cache-dir --no-deps .
COPY deploy/agent/install.sh deploy/agent/install.ps1 /srv/deploy/agent/
COPY deploy/native/gpu-agent.py /srv/deploy/native/
COPY scripts/windows/gpu-agent.ps1 /srv/scripts/windows/

RUN useradd --system --no-create-home app
USER app

EXPOSE 8000
# "*" is safe only because this port is never published: nginx in the web container is the only
# client, and it overwrites X-Forwarded-For with the one address it has validated
# (frontend/deploy/nginx.conf).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header"]
