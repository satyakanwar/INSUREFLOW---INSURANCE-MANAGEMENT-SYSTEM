# quotation-service image. Build from the REPOSITORY ROOT (it needs the shared library in libs/):
#   docker build -f backend/quotation-service/Dockerfile -t <dockerhub-user>/quotation-service:<tag> .
# docker compose does this for you (docker-compose.yml -> build.dockerfile). No secrets in here: every setting
# comes from environment variables at start-up, and .dockerignore keeps .env files and keys out of the image.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PORT=8000
WORKDIR /app
RUN groupadd --system app && useradd --system --gid app --home /app app

# 1. Shared library + this service's dependencies (cached layer: only rebuilt when requirements change)
COPY libs/insureflow-common /app/libs/insureflow-common
COPY backend/quotation-service/requirements.txt /app/backend/quotation-service/requirements.txt
RUN cd /app/backend/quotation-service && pip install -r requirements.txt

# 2. This service's code only
COPY backend/quotation-service /app/backend/quotation-service
RUN mkdir -p /app/var && chown -R app:app /app/var

USER app
WORKDIR /app/backend/quotation-service
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=2).status==200 else 1)"
CMD ["uvicorn", "quotation_service.main:create_application", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]
