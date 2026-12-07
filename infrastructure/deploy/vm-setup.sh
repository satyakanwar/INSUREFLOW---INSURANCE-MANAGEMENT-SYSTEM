#!/usr/bin/env bash
# One-time preparation of the Azure Ubuntu VM (24.04). Run once as your admin user:
#   bash /opt/insureflow/infrastructure/deploy/vm-setup.sh app.example.com admin.example.com you@example.com
# Installs Docker, Azure CLI and certbot, opens the firewall for 22/80/443, gets the TLS certificate and creates .env.
# It does NOT ask for or store any Azure key: you paste those into /opt/insureflow/.env afterwards.
set -euo pipefail

CLIENT_HOST="${1:?usage: vm-setup.sh <client-host> <admin-host> <email-for-letsencrypt>}"
ADMIN_HOST="${2:?admin host missing}"
EMAIL="${3:?email for the TLS certificate missing}"
APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"

echo "==> Packages"
sudo apt-get update -y
sudo apt-get install -y ca-certificates curl python3 openssl certbot ufw
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
fi
# Azure CLI is only needed when images are in Azure Container Registry (ACR_NAME in RELEASE)
if grep -q '^ACR_NAME=' "$(dirname "$0")/../../RELEASE" 2>/dev/null && ! command -v az >/dev/null; then
  curl -fsSL https://aka.ms/InstallAzureCLIDeb | sudo bash
fi

echo "==> Firewall (the Azure NSG should also allow only 22 from your IP, and 80/443)"
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable

echo "==> TLS certificate for $CLIENT_HOST and $ADMIN_HOST (DNS A records must already point to this VM)"
if [ ! -d "/etc/letsencrypt/live/$CLIENT_HOST" ]; then
  sudo certbot certonly --standalone --non-interactive --agree-tos -m "$EMAIL" -d "$CLIENT_HOST" -d "$ADMIN_HOST"
fi
# Renewal: certbot.timer renews; the hook reloads Nginx inside the web container.
sudo mkdir -p /etc/letsencrypt/renewal-hooks/deploy
printf '#!/bin/sh\ncd %s && docker compose -f docker-compose.yml -f docker-compose.prod.yml restart web\n' "$APP_DIR" \
  | sudo tee /etc/letsencrypt/renewal-hooks/deploy/insureflow-web.sh >/dev/null
sudo chmod +x /etc/letsencrypt/renewal-hooks/deploy/insureflow-web.sh
sudo systemctl enable --now certbot.timer

echo "==> Secrets file"
cd "$APP_DIR"
if [ ! -f .env ]; then
  python3 scripts/devtool.py init-docker-env --client-host "$CLIENT_HOST" --admin-host "$ADMIN_HOST"
fi
chmod 600 .env
# Copy the registry name from the bundle into .env if it is not there yet
if [ -f RELEASE ] && ! grep -q '^ACR_NAME=' .env; then
  grep -E '^(ACR_NAME|REGISTRY)=' RELEASE >> .env
fi
chmod 600 var/local-secrets.json 2>/dev/null || true

cat <<EOF

Done. Next:
  1. Log out and back in (so your user can run docker without sudo).
     Docker Hub private repos: then run once  docker login -u <your-dockerhub-user>  (read-only access token).
  2. nano $APP_DIR/.env   -> fill in sections C-F (Foundry, Search, OCR, Blob). See DEPLOYMENT_GUIDE.md "Where each key goes".
  3. bash $APP_DIR/infrastructure/deploy/vm-deploy.sh <tag>
EOF
