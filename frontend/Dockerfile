# web image: builds BOTH React portals and serves them with Nginx (which also proxies /api to the gateway).
# Build from the REPOSITORY ROOT:  docker build -f frontend/Dockerfile -t <dockerhub-user>/web:<tag> .
# The portals contain no secrets: they only call /api on the same host.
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
# Remove the stock "Welcome to nginx" site: it claims server_name localhost and would answer unmatched hosts.
RUN rm -f /etc/nginx/conf.d/default.conf
COPY --from=client /src/dist /usr/share/nginx/client
COPY --from=admin /src/dist /usr/share/nginx/admin
COPY infrastructure/nginx/nginx.conf /etc/nginx/nginx.conf
COPY infrastructure/nginx/insureflow.conf.template /etc/nginx/templates/insureflow.conf.template
COPY infrastructure/nginx/common.inc /etc/nginx/templates/common.inc
EXPOSE 80 443
