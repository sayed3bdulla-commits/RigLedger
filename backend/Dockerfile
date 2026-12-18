FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

# fonts-noto-core: Arabic-capable font for PDF exports (see services/exports.py).
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-noto-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.lock pyproject.toml alembic.ini ./
RUN pip install --no-cache-dir -r requirements.lock
COPY app ./app
COPY migrations ./migrations
RUN pip install --no-cache-dir --no-deps .

RUN useradd --system --no-create-home app
USER app

EXPOSE 8000
# "*" is safe only because this port is never published: Nginx is the only client, and it
# overwrites X-Forwarded-For with the one address it has validated (deploy/nginx.conf).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header"]
