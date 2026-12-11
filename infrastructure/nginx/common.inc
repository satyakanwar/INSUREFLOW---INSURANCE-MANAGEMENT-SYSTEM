add_header X-Content-Type-Options nosniff always;
add_header X-Frame-Options DENY always;
add_header Referrer-Policy no-referrer always;
add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
add_header Content-Security-Policy $csp always;

location /api/ {
  proxy_pass http://gateway;
  proxy_http_version 1.1;
  proxy_set_header Host $host;
  proxy_set_header X-Forwarded-For $remote_addr;
  proxy_set_header X-Forwarded-Proto $scheme;
  proxy_set_header Connection "";
  proxy_read_timeout 30s;
}
# AI endpoints may wait for the language model and read several documents (gateway allows up to 150 s).
location ~ ^/api/v1/(ai|assistant)/ {
  proxy_pass http://gateway;
  proxy_http_version 1.1;
  proxy_set_header Host $host;
  proxy_set_header X-Forwarded-For $remote_addr;
  proxy_set_header X-Forwarded-Proto $scheme;
  proxy_set_header Connection "";
  proxy_read_timeout 160s;
}
location /.well-known/ { return 404; }
location /internal { return 404; }
location = /health { proxy_pass http://gateway/health; }
location /assets/ { expires 1y; add_header Cache-Control "public, immutable"; try_files $uri =404; }
location / { try_files $uri /index.html; add_header Cache-Control "no-cache"; }
