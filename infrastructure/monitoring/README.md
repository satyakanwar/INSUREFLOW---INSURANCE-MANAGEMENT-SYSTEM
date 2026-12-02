# Monitoring
- Uptime: external check on `https://app.<domain>/health` (Azure Monitor availability test or similar).
- Logs: services log JSON to stdout (rotated by Docker). Install the Azure Monitor Agent or Promtail+Loki to centralise. Query by `correlationId`.
- RabbitMQ: alert when any `*.dlq` queue has messages, or a `*.events` queue exceeds 100 ready messages for 5 minutes.
- Outbox lag: `SELECT count(*) FROM outbox_events WHERE published_at IS NULL AND created_at < now() - interval '5 minutes'` per service DB should be 0.
- Disk usage above 80% on the VM.
