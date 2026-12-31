FROM docker.io/python:3.14-alpine

COPY flask/ /app
COPY requirements.txt /app/requirements.txt

# For skipping silence
RUN apk add --no-cache ffmpeg

RUN cd /app && \
    pip install --prefer-binary -r requirements.txt && \
    mkdir -p /app/data

WORKDIR /app

# Without this, what YAPM prints only reaches the logs much later, or never
ENV PYTHONUNBUFFERED=1

EXPOSE 8000

# Keep this at 1 worker: each worker runs its own hourly download scheduler.
# Every open audio player can keep a thread busy, so there are plenty. Unused ones cost almost nothing
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--worker-class", "gthread", "--threads", "32", "--log-level", "info", "wsgi:app"]
