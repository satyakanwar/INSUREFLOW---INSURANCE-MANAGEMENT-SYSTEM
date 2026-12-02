# One Dockerfile for every Python service. Build with:
#   docker build -f infrastructure/docker/service.Dockerfile --build-arg SERVICE=policy-service --build-arg PACKAGE=policy_service -t insureflow/policy-service .
# Business code is identical to local runs; only environment variables differ.
FROM python:3.12-slim AS base
ARG SERVICE
ARG PACKAGE
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 SERVICE=${SERVICE} PACKAGE=${PACKAGE} PORT=8000
WORKDIR /app
RUN groupadd --system app && useradd --system --gid app --home /app app
COPY libs/insureflow-common /app/libs/insureflow-common
COPY backend/${SERVICE}/requirements.txt /app/backend/${SERVICE}/requirements.txt
RUN cd /app/backend/${SERVICE} && pip install -r requirements.txt
COPY backend/${SERVICE} /app/backend/${SERVICE}
RUN mkdir -p /app/var && chown -R app:app /app/var
USER app
WORKDIR /app/backend/${SERVICE}
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=5 \
  CMD python -c "import os,urllib.request,sys; p='/health' if os.environ['SERVICE']=='api-gateway' else '/health/ready'; sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}{p}', timeout=2).status==200 else 1)"
CMD ["sh", "-c", "uvicorn ${PACKAGE}.main:create_application --factory --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
