#!/bin/sh
# Creates the agent-service role and database if they do not exist yet (ADR-021). Safe to run on every start:
# existing roles, databases and passwords are never changed. Password from AGENT_DB_PASSWORD (Compose .env).
set -eu
if [ -z "${AGENT_DB_PASSWORD:-}" ]; then
  echo "AGENT_DB_PASSWORD is not set in .env. Run: python3 scripts/devtool.py upgrade-docker-env   (adds it without changing anything else)" >&2
  exit 1
fi
case "$AGENT_DB_PASSWORD" in *"'"*) echo "AGENT_DB_PASSWORD must not contain a single quote" >&2; exit 1 ;; esac
if [ "$(psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='agent_svc'")" != "1" ]; then
  psql -v ON_ERROR_STOP=1 -c "CREATE ROLE agent_svc LOGIN PASSWORD '${AGENT_DB_PASSWORD}'"
  echo "created role agent_svc"
fi
if [ "$(psql -tAc "SELECT 1 FROM pg_database WHERE datname='agent_db'")" != "1" ]; then
  psql -v ON_ERROR_STOP=1 -c "CREATE DATABASE agent_db OWNER agent_svc"
  psql -v ON_ERROR_STOP=1 -c "REVOKE CONNECT ON DATABASE agent_db FROM PUBLIC"
  echo "created database agent_db"
fi
echo "agent_db ready"
