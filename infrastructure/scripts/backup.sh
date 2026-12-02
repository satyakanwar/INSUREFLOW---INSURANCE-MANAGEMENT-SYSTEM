#!/usr/bin/env bash
# Nightly logical backup of every service database to Azure Blob (managed identity via azcopy login --identity).
set -euo pipefail
cd /opt/insureflow
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
OUT=/var/backups/insureflow/$STAMP
mkdir -p "$OUT"
for db in auth customer product quotation policy payment claims document notification audit; do
  docker compose exec -T postgres pg_dump -U postgres -Fc "${db}_db" > "$OUT/${db}_db.dump"
done
docker compose exec -T rabbitmq rabbitmqctl export_definitions /tmp/defs.json >/dev/null && docker compose cp rabbitmq:/tmp/defs.json "$OUT/rabbitmq-definitions.json"
azcopy login --identity >/dev/null
azcopy copy "$OUT" "${BACKUP_CONTAINER_URL:?set BACKUP_CONTAINER_URL}" --recursive >/dev/null
find /var/backups/insureflow -maxdepth 1 -mtime +3 -exec rm -rf {} +
echo "backup $STAMP ok"
