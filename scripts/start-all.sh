#!/usr/bin/env bash
# Linux/macOS equivalent of start-all.ps1 (useful on the Azure VM without Docker, or WSL).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
mkdir -p var/run var/logs
while read -r name pkg port; do
  [ -z "$name" ] && continue
  if [ -f "var/run/$name.pid" ] && kill -0 "$(cat var/run/$name.pid)" 2>/dev/null; then echo "skip $name (running)"; continue; fi
  nohup "$PY" -m uvicorn "$pkg.main:create_application" --factory --app-dir "backend/$name" --host 127.0.0.1 --port "$port" \
    >"var/logs/$name.log" 2>&1 &
  echo $! > "var/run/$name.pid"; echo "started $name :$port (pid $!)"
done <<'LIST'
api-gateway api_gateway 8000
auth-service auth_service 8001
customer-service customer_service 8002
product-service product_service 8003
quotation-service quotation_service 8004
policy-service policy_service 8005
payment-service payment_service 8006
claims-service claims_service 8007
document-service document_service 8008
notification-service notification_service 8009
audit-service audit_service 8010
assistant-service assistant_service 8011
LIST
