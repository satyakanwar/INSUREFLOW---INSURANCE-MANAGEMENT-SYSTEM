# Builds both portals and serves them (plus the /api proxy) from Nginx.
FROM node:22-alpine AS client
WORKDIR /src
COPY frontend/client-portal/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/client-portal/ ./
RUN npm run build

FROM node:22-alpine AS admin
WORKDIR /src
COPY frontend/admin-portal/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/admin-portal/ ./
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=client /src/dist /usr/share/nginx/client
COPY --from=admin /src/dist /usr/share/nginx/admin
COPY infrastructure/nginx/nginx.conf /etc/nginx/nginx.conf
COPY infrastructure/nginx/insureflow.conf.template /etc/nginx/templates/insureflow.conf.template
COPY infrastructure/nginx/common.inc /etc/nginx/templates/common.inc
