# Deployment requirements

| Environment | Requirements |
|---|---|
| Local (Windows, no Docker) | Python 3.12, Node 22, PostgreSQL 16+, Erlang + RabbitMQ, VS Code; `scripts/setup.ps1`; services on 8000-8010, portals 5173/5174 |
| Docker (optional) | Docker Desktop / Engine with Compose v2; `devtool.py init-docker-env`; only Nginx publishes port 80 |
| Azure VM (production) | Ubuntu 24.04 LTS, 4 vCPU / 16 GB, Docker Engine + Compose, NSG 80/443 public + 22 from admin IP, DNS for client and admin hosts, Let's Encrypt certificates, managed identity with Storage Blob Data Contributor on a private container, nightly backups to Blob |
| Configuration | All settings via environment; prod refuses placeholder secrets; `APP_ENV=prod` disables API docs, enables secure cookies, staff MFA and email verification |
| Release | Images tagged with git SHA; migrations expand-then-contract; rollback = redeploy previous tag |
