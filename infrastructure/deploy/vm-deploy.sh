#!/usr/bin/env bash
# Deploy (or roll back to) one released version on the Azure VM: pulls every image and starts the whole app with Compose.
#   bash /opt/insureflow/infrastructure/deploy/vm-deploy.sh <tag>        e.g. a1b2c3d (printed by scripts/release.ps1)
#   bash /opt/insureflow/infrastructure/deploy/vm-deploy.sh <tag> --seed-products   first deploy: load the insurance plans
# Images come from Docker Hub (REGISTRY=docker.io/<user>) or Azure Container Registry (ACR_NAME set).
# Docker Hub: run 'docker login -u <user>' ONCE on the VM with a READ-ONLY access token (needed for private repos).
# ACR: the VM's managed identity needs the AcrPull role (no registry password on the VM).
set -euo pipefail

TAG="${1:?usage: vm-deploy.sh <tag> [--seed-products]}"
SEED="${2:-}"
APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$APP_DIR"
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)

fail() { echo "ERROR: $*" >&2; exit 1; }

# ---- 1. Secrets file: must exist, private, and never contain placeholders ----
[ -f .env ] || fail ".env missing. Run infrastructure/deploy/vm-setup.sh first (it creates it), then fill in the Azure values."
chmod 600 .env
if grep -qE '=(change-me|build-only)$' .env; then fail ".env still has placeholder values (change-me)."; fi

# Read a value from .env without executing it (values may contain characters bash would interpret)
envget() { grep -E "^$1=" .env | tail -1 | cut -d= -f2- || true; }

ACR_NAME="$(envget ACR_NAME)"
REGISTRY="$(envget REGISTRY)"
[ -n "$REGISTRY" ] || { [ -n "$ACR_NAME" ] && REGISTRY="$ACR_NAME.azurecr.io"; } || true
[ -n "$REGISTRY" ] || fail "Set REGISTRY=docker.io/<your-dockerhub-user> (or ACR_NAME=<acr>) in .env"
CLIENT_HOST="$(envget CLIENT_HOST)"

# Record the version in .env so restarts and 'docker compose' commands use the same images
sed -i '/^TAG=/d;/^REGISTRY=/d' .env
printf 'REGISTRY=%s\nTAG=%s\n' "$REGISTRY" "$TAG" >> .env

# Production stores documents in Azure Blob (docker-compose.prod.yml), so storage settings are required.
if [ -z "$(envget AZURE_STORAGE_ACCOUNT_URL)" ] && [ -z "$(envget AZURE_STORAGE_CONNECTION_STRING)" ]; then
  fail "Set AZURE_STORAGE_ACCOUNT_URL=https://<account>.blob.core.windows.net in .env (section F)."
fi

# ---- 2. JWT signing key (created on the VM, never leaves it, never in an image) ----
mkdir -p var/keys && chmod 700 var/keys
if [ ! -f var/keys/jwt_private.pem ]; then
  echo "==> Creating the JWT signing key"
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out var/keys/jwt_private.pem 2>/dev/null
fi
# 644 so the non-root 'app' user in the auth container can read the bind-mounted file; var/keys itself stays 700.
chmod 644 var/keys/jwt_private.pem

# ---- 3. TLS certificate must exist before Nginx starts ----
[ -f "/etc/letsencrypt/live/$CLIENT_HOST/fullchain.pem" ] || \
  fail "No certificate for $CLIENT_HOST. Run vm-setup.sh (certbot) first, or check CLIENT_HOST in .env."

# ---- 4. Registry sign-in ----
if [ -n "$ACR_NAME" ]; then
  echo "==> Signing in to $REGISTRY with the VM's managed identity"
  az login --identity --output none
  az acr login --name "$ACR_NAME"
else
  echo "==> Docker Hub: using the login stored by 'docker login' (public repositories need none)"
fi

# ---- 5. Pull and start. 'migrate' runs first and applies database migrations. ----
echo "==> Pulling $REGISTRY/*:$TAG"
"${COMPOSE[@]}" pull || fail "Pull failed. Docker Hub private repos: run 'docker login -u <user>' once on this VM (read-only access token)."
echo "==> Starting"
"${COMPOSE[@]}" up -d --no-build --remove-orphans

echo "==> Waiting for services to become healthy"
for _ in $(seq 1 40); do
  if ! "${COMPOSE[@]}" ps --format '{{.Service}} {{.Health}}' | grep -qE ' (starting|unhealthy)$'; then break; fi
  sleep 5
done
"${COMPOSE[@]}" ps

if [ "$SEED" = "--seed-products" ]; then
  echo "==> Loading insurance plans"
  "${COMPOSE[@]}" exec -T product-service python -m product_service.seed
fi

if curl -fsS "https://$CLIENT_HOST/health" >/dev/null; then
  echo "OK: https://$CLIENT_HOST is up (version $TAG)"
else
  echo "WARNING: https://$CLIENT_HOST/health did not answer yet. Check: ${COMPOSE[*]} logs --tail 50 <service>"
fi
cat <<EOF
First deploy only - create your admin account (asks for a password, nothing is stored in a file):
  ${COMPOSE[*]} exec auth-service python -m auth_service.cli create-superadmin --email you@example.com --name "Your Name"
Rollback: bash $0 <previous-tag>
EOF
