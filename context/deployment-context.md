# Deployment context
Reference: DEPLOYMENT_GUIDE.md and specs/deployment-requirements.md. Compose: docker-compose.yml (+ docker-compose.prod.yml on Azure).
Only Nginx is public. Secrets in a root-only .env on the VM. Deploy/rollback by image tag. Assistants prepare commands; humans run production actions.
