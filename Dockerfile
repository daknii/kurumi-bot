FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 --shell /usr/sbin/nologin kurumi

WORKDIR /app

COPY pyproject.toml main.py ./
COPY kurumi ./kurumi

RUN pip install --no-cache-dir . \
    && mkdir -p /app/data \
    && chown -R kurumi:kurumi /app

USER kurumi

ENV PYTHONUNBUFFERED=1
ENV DB_PATH=/app/data/kurumi.db

CMD ["python", "main.py"]
