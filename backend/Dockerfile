ARG PYTHON_IMAGE=public.ecr.aws/docker/library/python:3.13-slim-bookworm
FROM ${PYTHON_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends libreoffice-writer libreoffice-impress python3-uno libseccomp2 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
COPY assets ./assets
COPY migrations ./migrations
COPY alembic.ini ./

RUN python -m pip install --no-cache-dir .

USER 10001:10001
EXPOSE 8000
