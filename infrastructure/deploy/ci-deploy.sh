
#!/usr/bin/env bash
# Deploy a released InsureFlow version on the Azure VM using Docker Hub.
# Usage:
#   bash infrastructure/deploy/vm-deploy.sh <tag>
#   bash infrastructure/deploy/vm-deploy.sh <tag> --seed-products

set -euo pipefail

TAG="${1:?Usage: vm-deploy.sh <tag> [--seed-products]}"
SEED="${2:-}"

APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$APP_DIR"

COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

# 1. Check VM environment file
[ -f .env ] || fail ".env is missing. Create and configure it on the Azure VM."

chmod 600 .env

if grep -qE '=(change-me|build-only)$' .env; then
  fail ".env still contains placeholder values."
fi

envget() {
  grep -E "^$1=" .env | tail -1 | cut -d= -f2- || true
}

REGISTRY="docker.io/satyapal"

# Preserve Azure Blob Storage configuration
if [ -z "$(envget AZURE_STORAGE_ACCOUNT_URL)" ] && \
   [ -z "$(envget AZURE_STORAGE_CONNECTION_STRING)" ]; then
  fail "Configure AZURE_STORAGE_ACCOUNT_URL or AZURE_STORAGE_CONNECTION_STRING in the VM .env."
fi

# 2. Store the image registry and deployment version
sed -i '/^TAG=/d;/^REGISTRY=/d' .env

printf 'REGISTRY=%s\nTAG=%s\n' "$REGISTRY" "$TAG" >> .env

# 3. Create JWT signing key on the VM
mkdir -p var/keys
chmod 700 var/keys

if [ ! -f var/keys/jwt_private.pem ]; then
  echo "==> Creating JWT signing key"
  openssl genpkey -algorithm RSA \
    -pkeyopt rsa_keygen_bits:3072 \
    -out var/keys/jwt_private.pem 2>/dev/null
fi

chmod 644 var/keys/jwt_private.pem

# 4. Docker Hub authentication
echo "==> Using Docker Hub registry: $REGISTRY"
echo "==> Ensure Docker Hub repositories are public or the VM is logged in."

# 5. Pull images
echo "==> Pulling images with tag: $TAG"

"${COMPOSE[@]}" pull || fail \
  "Image pull failed. Check Docker Hub repositories, image tags and VM Docker Hub login."

# 6. Start application
echo "==> Starting InsureFlow"

"${COMPOSE[@]}" up -d --no-build --remove-orphans

# 7. Wait for services
echo "==> Waiting for services"

for _ in $(seq 1 40); do
  if ! "${COMPOSE[@]}" ps --format '{{.Service}} {{.Health}}' |
       grep -qE ' (starting|unhealthy)$'; then
    break
  fi
  sleep 5
done

"${COMPOSE[@]}" ps

# 8. Optionally seed insurance products
if [ "$SEED" = "--seed-products" ]; then
  echo "==> Loading insurance plans"
  "${COMPOSE[@]}" exec -T product-service \
    python -m product_service.seed
fi

# 9. Check HTTP access
if curl -fsS "http://127.0.0.1/health" >/dev/null; then
  echo "SUCCESS: InsureFlow HTTP health check passed."
  echo "Application URL: http://172.214.236.179"
else
  echo "WARNING: HTTP health check did not respond."
  echo "Check Nginx and application logs:"
  echo "${COMPOSE[*]} logs --tail 50 web api-gateway"
fi

cat <<EOF

Deployment attempted for version: $TAG

First deployment only:
Create your administrator account using:
${COMPOSE[*]} exec auth-service python -m auth_service.cli create-superadmin --email you@example.com --name "Your Name"

Rollback:
bash $0 <previous-tag>

EOF
