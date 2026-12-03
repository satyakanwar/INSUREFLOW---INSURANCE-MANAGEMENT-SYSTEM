# Deployment guide (Docker Compose and Azure Ubuntu VM)

> Docker is **optional for development**. These steps are for running the containerised stack locally or deploying to Azure.
> The Docker and Azure assets have been written and statically checked (YAML parses, all 26 required variables resolve). They have **not yet been
> built or run**: the build sandbox had no Docker. Expect to iterate the first time; report issues back.

## 1. Run with Docker Compose (any machine)

```powershell
python scripts\devtool.py init-env           # creates var\keys\jwt_private.pem (needed by auth-service)
python scripts\devtool.py init-docker-env    # writes root .env with generated secrets (git-ignored)
docker compose up -d --build
docker compose ps                            # all services healthy
docker compose exec auth-service python -m auth_service.cli seed-demo-users   # demo accounts (passwords printed)
docker compose exec product-service python -m product_service.seed
```

Open http://localhost (Client Portal) and http://admin.localhost (Admin Portal). Most browsers resolve `*.localhost` automatically.

Only the `web` container (Nginx) publishes a port. PostgreSQL, RabbitMQ and the services are on the private `backend` network. A one-shot `migrate` container applies all migrations before services start.

## 2. Azure VM: one-time preparation

1. **VM:** Ubuntu Server 24.04 LTS, Standard_D4s_v5 (4 vCPU / 16 GB), 64 GB+ Premium SSD, system-assigned **managed identity** on.
2. **Network security group:** allow 80 and 443 from the Internet; allow 22 **only from your IP**. Deny everything else (no 5432, 5672, 15672 or 8000-8010).
3. **DNS:** A records for `app.<domain>` and `admin.<domain>` pointing at the VM's public IP.
4. **Storage account** (private, no public blob access). Create the private containers `customer-documents`, `claim-documents`, `generated-policy-documents`, `rag-knowledge-base` and `backups` (document-service also creates its containers at start-up when its identity may). Grant the VM's identity **Storage Blob Data Contributor** on the account:
   ```bash
   az storage account create -n <account> -g <rg> -l <region> --sku Standard_LRS --allow-blob-public-access false --min-tls-version TLS1_2
   for c in customer-documents claim-documents generated-policy-documents rag-knowledge-base backups; do
     az storage container create --account-name <account> -n $c --auth-mode login --public-access off
   done
   az role assignment create --assignee <vm-principal-id> --role "Storage Blob Data Contributor" \
     --scope $(az storage account show -n <account> -g <rg> --query id -o tsv)
   ```
5. On the VM:
   ```bash
   sudo apt update && sudo apt -y upgrade
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker $USER && newgrp docker
   sudo apt -y install certbot
   sudo ufw allow OpenSSH && sudo ufw allow 80,443/tcp && sudo ufw enable
   ```
6. **Get the code:** clone the repository to `/opt/insureflow`.
7. **Secrets:** create `/opt/insureflow/.env` with `python3 scripts/devtool.py init-docker-env`, then edit it:
   - `APP_ENV=prod`
   - `CLIENT_HOST=app.<domain>`, `ADMIN_HOST=admin.<domain>`
   - `PUBLIC_BASE_URL=https://app.<domain>`, `ADMIN_BASE_URL=https://admin.<domain>`
   - `AZURE_STORAGE_ACCOUNT_URL=https://<account>.blob.core.windows.net` (no connection string in production: managed identity)
   - Microsoft Foundry (ADR-018): `FOUNDRY_ENDPOINT` (gpt-oss-20b Target URI), `FOUNDRY_MODEL_DEPLOYMENT=gpt-oss-20b`,
     `FOUNDRY_EMBEDDING_DEPLOYMENT`, `EMBEDDING_DIMENSIONS`, and either `FOUNDRY_API_KEY` or (keyless) the role
     **Cognitive Services OpenAI User** for the VM's identity on the Foundry resource. Then `SEARCH_BACKEND=azure_search`,
     `AZURE_SEARCH_ENDPOINT`, `AZURE_SEARCH_INDEX_NAME`. Steps: [RAG_IMPLEMENTATION.md](RAG_IMPLEMENTATION.md) section 5a.

   Then `chmod 600 .env`. Never commit this file. Optionally move secrets to Azure Key Vault.
8. **TLS:** `sudo certbot certonly --standalone -d app.<domain> -d admin.<domain>` (run it before Nginx starts, or use the webroot method). Renewal: `sudo systemctl enable --now certbot.timer` plus a deploy hook that runs `docker compose restart web`.
9. **Document storage:** `docker-compose.prod.yml` sets `STORAGE_PROVIDER=azure_blob` for document-service (`azure-storage-blob` and `azure-identity` are in its requirements). Files uploaded earlier to a single `documents` container stay readable (`AZURE_STORAGE_CONTAINER=documents`).

## 3. Deploy

```bash
cd /opt/insureflow
git fetch && git checkout <release-tag>
export TAG=$(git rev-parse --short HEAD)
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
docker compose ps
curl -fsS https://app.<domain>/health
```

**Production behaviour** (`APP_ENV=prod`):
- API docs are disabled;
- cookies are Secure;
- staff MFA and customer email verification are required;
- services refuse to start with placeholder secrets.

**AI assistant knowledge base (ADR-017):** production stores uploaded PDFs in a private Azure Blob container
(`KNOWLEDGE_STORAGE=azure_blob` is forced by `docker-compose.prod.yml`). Before upgrading an existing VM, create
`assistant_db` once (the Postgres init script only runs on a new volume) and set the Azure OpenAI, Azure AI Search and
storage variables in `.env`. Resource creation, roles and the exact commands are in [RAG_IMPLEMENTATION.md](RAG_IMPLEMENTATION.md)
sections 5, 5a and 8. After the first start, check the model endpoints from inside the container:
`docker compose exec assistant-service python -m assistant_service.llm.probe`. Run the database migrations for
`assistant_db` (0002: allowed roles, content type) and `document_db` (0002: storage container, duplicate index); the
`migrate` container does this on every deploy.

**Better practice:** build images in CI, push them to a registry (GHCR or ACR) tagged with the git SHA, set `REGISTRY` and `TAG` in `.env`, and run `docker compose pull && docker compose up -d` without `--build`.

## 4. Rollback

```bash
export TAG=<previous-sha>
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

Migrations are written expand-then-contract, so the previous version runs on the newer schema. Never run `alembic downgrade` in production without a reviewed plan and a fresh backup.

## 5. Backups and restore

Nightly cron on the VM (`/etc/cron.d/insureflow-backup`). It dumps every service database and uploads the dumps to the `backups` container using the managed identity:

```bash
0 2 * * * root /opt/insureflow/infrastructure/scripts/backup.sh >> /var/log/insureflow-backup.log 2>&1
```

| What | How |
|---|---|
| Database restore (to a new database first, then switch over) | `docker compose exec -T postgres pg_restore -U postgres -d <db>_restore < dump` |
| RabbitMQ definitions | Back up with `docker compose exec rabbitmq rabbitmqctl export_definitions /tmp/defs.json`. Messages are transient by design: the outboxes keep unpublished events. |
| Restore test | Monthly: restore into a scratch VM and run `scripts/smoke_test.py`. |

Retention: 14 daily and 8 weekly backups (Blob lifecycle rule).

## 6. Monitoring

| Signal | Where |
|---|---|
| Health | `/health` on the gateway, `docker compose ps` health status, and an external uptime check on `https://app.<domain>/health` |
| Logs | JSON on stdout with rotation (`docker compose logs -f <service>`). Ship to Azure Monitor (AMA agent) or Loki if needed. Search by `correlationId`. |
| Queues | RabbitMQ UI through an SSH tunnel: `ssh -L 15672:localhost:15672 vm` after publishing the port to `127.0.0.1` only. Alert if a DLQ is non-empty or queue depth stays above 100. |
| Disk | Alert above 80% (Docker volumes, logs, backups staging). |
