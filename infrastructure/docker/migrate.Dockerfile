# One-shot migration runner: applies Alembic migrations for all services, then exits.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY libs /app/libs
COPY backend /app/backend
COPY scripts/devtool.py /app/scripts/devtool.py
RUN for s in /app/backend/*-service; do (cd $s && pip install -r requirements.txt) || exit 1; done
CMD ["python", "scripts/devtool.py", "migrate"]
