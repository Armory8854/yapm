FROM docker.io/python:3.10-alpine

COPY flask/ /app
COPY requirements.txt /app/requirements.txt

RUN cd /app && \
    pip install --prefer-binary -r requirements.txt && \
    mkdir -p /app/data

WORKDIR /app

# Without this, what YAPM prints only reaches the logs much later, or never
ENV PYTHONUNBUFFERED=1

EXPOSE 8000

# Keep this at 1 worker: each worker runs its own hourly download scheduler
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--worker-class", "gevent", "--log-level", "info", "wsgi:app"]
