#!/bin/sh
# Runs once on first start of the postgres container: one role + one database per service.
# Passwords come from environment variables (see .env.docker.example); nothing is hardcoded.
set -eu
for svc in auth customer product quotation policy payment claims document notification audit assistant agent; do
  var=$(echo "${svc}_DB_PASSWORD" | tr '[:lower:]' '[:upper:]')
  pw=$(eval echo "\${$var}")
  if [ -z "$pw" ]; then echo "skip ${svc}: ${var} is not set"; continue; fi
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
CREATE ROLE ${svc}_svc LOGIN PASSWORD '${pw}';
CREATE DATABASE ${svc}_db OWNER ${svc}_svc;
REVOKE CONNECT ON DATABASE ${svc}_db FROM PUBLIC;
SQL
done
