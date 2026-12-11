# Deployment guide (Docker Compose and Azure Ubuntu VM)

> Docker is **optional for development**. Deployment works like this: **each microservice has its own Dockerfile → build the images
> on your PC → push them to Docker Hub → `docker compose` pulls them and runs the whole application, one container per service**
> (on your PC or on the Azure VM). The VM never gets source code and never builds anything. (Azure Container Registry works too:
> `release.ps1 -AcrName <acr>`.)
>
> **Test status:** the compose files (base + prod) were validated with Docker Compose. A test build checked that `.dockerignore`
> keeps every `.env`, `var/`, `*.pem` and `local-secrets.json` out of the build context. The VM scripts pass `bash -n`.
> Not yet tested end to end: building the images, pushing to Docker Hub, and running them, because the sandbox could not reach
> Docker Hub. `release.ps1` has not been run yet. Treat the first real deploy as the test, and report any errors.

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

## 2. How the release flow works

```
 YOUR PC (Windows)                         AZURE                                   AZURE UBUNTU VM
 release.ps1 -DockerHubUser U   ──push──▶  docker.io/U/<image>:<git-sha>   ◀──pull──  vm-deploy.sh <git-sha>
  docker compose build (14 images)            (Docker Hub)                             docker compose pull + up
  + deploy bundle (.tgz, no code/keys)  ──scp──────────────────────────────────────▶  /opt/insureflow
                                                                                       .env  ← ALL keys live only here
```

| Image | Built from |
|---|---|
| auth, customer, product, quotation, policy, payment, claims, document, notification, audit, assistant services, api-gateway (12) | each its own `backend/<service>/Dockerfile` (build context = repository root, for the shared library) |
| `web` (Nginx + both React portals) | `frontend/Dockerfile` |
| `migrate` (runs Alembic for all service databases, then exits) | `infrastructure/docker/migrate.Dockerfile` |
| `postgres:17`, `rabbitmq:4-management` | pulled from Docker Hub by the VM |

**Images contain no secrets.** `.dockerignore` excludes every `.env`, `var/` (JWT keys, uploads), `*.pem`, `*.key`, `.venv`, `node_modules`, tests and docs.
Every setting reaches a container as an environment variable from the VM's `.env`, at start-up.

## 3. Where each key goes

**Rule: all keys go in one file, `/opt/insureflow/.env` on the VM** (`chmod 600`). They never go in Git, in an image, in the
frontend, or in `release.ps1`. On your PC you need no Azure keys at all, only `az login`.

| What | `.env` variable(s) on the VM | Where to get it | Used by |
|---|---|---|---|
| DB passwords, RabbitMQ password, service client secrets, download signing key, KYC fingerprint key | generated, section A | `vm-setup.sh` runs `devtool.py init-docker-env` | all services |
| JWT signing key | not in `.env`: file `var/keys/jwt_private.pem` | created by `vm-deploy.sh` with `openssl` on the VM | auth-service (mounted read-only) |
| Foundry chat model | `FOUNDRY_ENDPOINT`, `FOUNDRY_API_KEY`, `FOUNDRY_MODEL_DEPLOYMENT` (+ `FOUNDRY_API_VERSION` if needed) | Foundry portal → your gpt-oss-20b deployment → Target URI and Key | assistant, claims (ADR-019), customer KYC (ADR-020) |
| Foundry embeddings | `FOUNDRY_EMBEDDING_DEPLOYMENT`, `FOUNDRY_EMBEDDING_ENDPOINT`, `FOUNDRY_EMBEDDING_API_KEY`, `EMBEDDING_DIMENSIONS` | Foundry portal → embedding deployment | assistant |
| Keyless Foundry (better) | leave `FOUNDRY_API_KEY` empty | VM identity gets **Cognitive Services OpenAI User** on the Foundry resource | same |
| Blob Storage (production) | `AZURE_STORAGE_ACCOUNT_URL=https://<account>.blob.core.windows.net` and **no** connection string | storage account → Endpoints. VM identity gets **Storage Blob Data Contributor** | document-service, assistant |
| Blob fallback (only if you cannot use managed identity) | `AZURE_STORAGE_CONNECTION_STRING` | storage account → Access keys | same |
| Azure AI Search | `SEARCH_BACKEND=azure_search`, `AZURE_SEARCH_ENDPOINT`, `AZURE_SEARCH_ADMIN_KEY`, `AZURE_SEARCH_INDEX_NAME` | Search service → Keys | assistant |
| Document Intelligence (OCR, optional) | `*_OCR_PROVIDER=azure_document_intelligence`, `AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT`, `AZURE_DOCUMENT_INTELLIGENCE_KEY` | Document Intelligence resource → Keys and Endpoint | assistant, claims, customer |
| Registry | `REGISTRY=docker.io/<your-dockerhub-user>` (`TAG` is written by `vm-deploy.sh`). The Docker Hub login is NOT in `.env`: run `docker login` once | hub.docker.com | VM pull |
| Hosts | `CLIENT_HOST`, `ADMIN_HOST`, `PUBLIC_BASE_URL`, `ADMIN_BASE_URL` | your DNS names | web, auth, document |

To change a key later: edit `.env`, then `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d` (it recreates only the
containers whose settings changed). Optional hardening: move the keys to Azure Key Vault and write `.env` from it at boot.

## 4. One-time Azure setup

Run these from your PC (`az login` first). Replace `<rg>`, `<region>`, `<acr>`, `<vm>`, `<account>`.

1. **Container registry (only if you use ACR instead of Docker Hub):**
   ```bash
   az acr create -g <rg> -n <acr> --sku Basic --admin-enabled false
   ```
2. **VM:** Ubuntu Server 24.04 LTS, Standard_D4s_v5 (4 vCPU / 16 GB), 64 GB+ disk, **system-assigned managed identity on**.
   ```bash
   az vm identity assign -g <rg> -n <vm>
   PRINCIPAL=$(az vm show -g <rg> -n <vm> --query identity.principalId -o tsv)
   # ACR only: the VM may PULL images (not push)
   az role assignment create --assignee $PRINCIPAL --role AcrPull --scope $(az acr show -n <acr> --query id -o tsv)
   ```
3. **Network security group:** 80 and 443 from the Internet; 22 **only from your IP**. Nothing else (no 5432, 5672, 15672, 8000-8010).
4. **DNS:** A records for `app.<domain>` and `admin.<domain>` → the VM's public IP.
5. **Storage account** (private) and the VM identity's access to it:
   ```bash
   az storage account create -n <account> -g <rg> -l <region> --sku Standard_LRS --allow-blob-public-access false --min-tls-version TLS1_2
   for c in customer-documents claim-documents generated-policy-documents rag-knowledge-base backups; do
     az storage container create --account-name <account> -n $c --auth-mode login --public-access off
   done
   az role assignment create --assignee $PRINCIPAL --role "Storage Blob Data Contributor" \
     --scope $(az storage account show -n <account> -g <rg> --query id -o tsv)
   ```
6. **Foundry (optional, keyless):** `az role assignment create --assignee $PRINCIPAL --role "Cognitive Services OpenAI User" --scope <foundry-resource-id>`.
   Otherwise put the key in `FOUNDRY_API_KEY` in the VM's `.env`.

## 4a. Automatic builds with GitHub Actions (CI/CD)

- **CI** (`.github/workflows/ci.yml`, already there): on every push and pull request it runs lint, type checks, security checks,
  migrations and all tests, and builds both portals.
- **CD** (`.github/workflows/docker-publish.yml`): when CI **passes** on `main`, it builds the 15 images (one per microservice,
  including agent-service, plus web and migrate, in parallel) and pushes them to Docker Hub as `<user>/<image>:<7-char commit sha>` and `:latest`.
  A version tag (`git tag v1.0.0 && git push origin v1.0.0`) also pushes `:v1.0.0`. You can also start it by hand:
  Actions → **Docker images** → *Run workflow*.

One-time setup in GitHub → your repository → **Settings → Secrets and variables → Actions**:

| Tab | Name | Value |
|---|---|---|
| Variables | `DOCKERHUB_USERNAME` | your Docker Hub username |
| Secrets | `DOCKERHUB_TOKEN` | Docker Hub access token with **Read & Write** (never your password) |

Then on the VM, deploying a new version is only: set `TAG=<sha>` (or `latest`) in `.env`, `docker compose pull`, `docker compose up -d`.
No build on the VM. The application keys stay in the VM's `.env`; GitHub only gets the Docker Hub token.

## 4c. Multi-agent AI service (ADR-021): upgrading an existing VM

The AI agents run in their own container (`agent-service`, image `<user>/agent-service`) with their own database
(`agent_db`). If it cannot start, every other service still runs. On a VM that was set up before this service existed:

1. **CI image:** `.github/workflows/docker-publish.yml` must build the 15th image. Add this line to the `matrix.include`
   list (next to `assistant-service`), otherwise `docker compose pull` cannot find `agent-service`:
   ```yaml
             - { image: agent-service, dockerfile: backend/agent-service/Dockerfile }
   ```
2. **VM `.env`, once** (adds `AGENT_DB_PASSWORD`, `AGENT_CLIENT_SECRET` and the `agent-service` client in
   `SERVICE_CLIENTS_JSON`; a backup `.env.bak-<time>` is written; nothing else changes):
   ```bash
   cd /opt/insureflow && git pull && python3 scripts/devtool.py upgrade-docker-env
   ```
3. Deploy as usual (`docker compose pull && docker compose up -d`, or push to `main`). `agent-db-init` creates
   `agent_db` in the existing database volume, `agent-service` applies its own migrations, and auth-service restarts
   with the new client list. Check: `curl -s http://127.0.0.1/api/v1/ai/health`.
4. Optional: the agents use the same `FOUNDRY_*` values as the other services (or `AGENT_FOUNDRY_*` overrides). Without
   them every agent works rules-only. `DOC_VERIFY_ON_UPLOAD=false` turns off the automatic check after uploads.

Portals: Client Portal → **AI Assistant** (the older knowledge-base page is now **Document Q&A**); Admin Portal →
**AI Claims Assistant** (claims staff), and an **AI claim analysis** panel on each claim page. Decisions stay manual.

## 4b. Docker Hub account (once)

1. Sign up at hub.docker.com. Under **Account settings → Personal access tokens** create two tokens:
   **Read & Write** (for your PC, to push) and **Read-only** (for the VM, to pull). Use a token, never your account password.
2. **Privacy:** repositories are created automatically on the first push and are **public by default** on a free account.
   The images contain no secrets, but they do contain your application code. To keep it private, create the repositories as
   *private* first (free plans allow a limited number) or use Azure Container Registry (`release.ps1 -AcrName`).
3. On the VM, once: `docker login -u <user>` with the read-only token (needed for private repositories; also avoids pull limits).

## 5. First release

**Test on your PC first** (Docker Desktop running): `python scripts\devtool.py init-docker-env`, fill in `.env`, then
`docker compose up -d --build` and check http://localhost. This builds the same images locally.

**On your PC** (Docker Desktop running, code committed):
```powershell
.\scripts\release.ps1 -DockerHubUser <user>
# docker login (asks for the read & write token), builds 14 images, pushes docker.io/<user>/<image>:<git-sha>,
# writes deploy-bundle\insureflow-deploy-<sha>.tgz
scp deploy-bundle\insureflow-deploy-<sha>.tgz azureuser@<vm-ip>:/tmp/insureflow-deploy.tgz
```

**On the VM** (`ssh azureuser@<vm-ip>`):
```bash
sudo mkdir -p /opt/insureflow && sudo chown $USER /opt/insureflow
tar -xzf /tmp/insureflow-deploy.tgz -C /opt/insureflow
bash /opt/insureflow/infrastructure/deploy/vm-setup.sh app.<domain> admin.<domain> you@<domain>
#   installs Docker, Azure CLI, certbot; firewall; TLS certificate; creates .env with generated secrets
exit   # log out and back in once, so you can run docker without sudo
nano /opt/insureflow/.env            # fill in sections C-F (table in section 3)
bash /opt/insureflow/infrastructure/deploy/vm-deploy.sh <sha> --seed-products
cd /opt/insureflow && docker compose -f docker-compose.yml -f docker-compose.prod.yml exec auth-service \
  python -m auth_service.cli create-superadmin --email you@<domain> --name "Your Name"
```

`vm-deploy.sh` refuses to start if `.env` still has placeholders, if no storage account URL is set, or if there is no TLS certificate.
It pulls every image (Docker Hub: with the stored `docker login`; ACR: with the VM's managed identity), starts (`migrate` runs
first), waits for health checks, and calls `https://<client-host>/health`. Check the AI connections afterwards:
`docker compose ... exec assistant-service python -m assistant_service.llm.probe`.

**Email verification:** production requires customers to verify their email, but notifications are only written to files (no mail
server yet). Until you add one, put `REQUIRE_EMAIL_VERIFICATION=false` in `.env`, or new customers cannot sign in.

**Production behaviour** (`APP_ENV=prod`): API docs are disabled; cookies are Secure; staff MFA is required; services refuse to start
with placeholder secrets; documents and knowledge-base files go to private Blob containers.

## 6. Next releases and rollback

```powershell
.\scripts\release.ps1 -DockerHubUser <user> -VmHost azureuser@<vm-ip>   # build, push, copy bundle, deploy (one command)
```
**Rollback:** `bash /opt/insureflow/infrastructure/deploy/vm-deploy.sh <previous-sha>`. The old images are still in the registry.
Migrations are written expand-then-contract, so the previous version runs on the newer schema. Never run `alembic downgrade` in production without a reviewed plan and a fresh backup.

## 7. Backups and restore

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

## 8. Monitoring

| Signal | Where |
|---|---|
| Health | `/health` on the gateway, `docker compose ps` health status, and an external uptime check on `https://app.<domain>/health` |
| Logs | JSON on stdout with rotation (`docker compose logs -f <service>`). Ship to Azure Monitor (AMA agent) or Loki if needed. Search by `correlationId`. |
| Queues | RabbitMQ UI through an SSH tunnel: `ssh -L 15672:localhost:15672 vm` after publishing the port to `127.0.0.1` only. Alert if a DLQ is non-empty or queue depth stays above 100. |
| Disk | Alert above 80% (Docker volumes, logs, backups staging). |
