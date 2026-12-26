# Finance Tracker: app Flask servita da gunicorn. Il database è PostgreSQL (servizio «db» di docker-compose.yml).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.lock ./
RUN pip install --require-hashes -r requirements.lock

# Il codice resta di root: l'app gira come utente senza privilegi e non può modificarlo.
COPY . .
RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8000
# Niente registro degli accessi (--access-logfile): gli indirizzi dei link nelle email contengono codici segreti.
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--worker-class", "gthread", "--threads", "4", \
     "--worker-tmp-dir", "/dev/shm", "--no-control-socket", "app:create_app()"]
