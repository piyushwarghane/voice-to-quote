FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY alembic.ini .
COPY migrations ./migrations
COPY app ./app
COPY samples ./samples
COPY scripts ./scripts
ENV DATA_DIR=/data
VOLUME /data
EXPOSE 8000
# Migrations run on startup (app.db.init_db). The job worker runs in-process unless RUN_WORKER_IN_APP=false.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
