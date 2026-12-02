# Event-driven architecture
Reference: specs/event-contracts.md (generated, with real payload examples). Publish with `record_event(session, OutboxEvent, ...)` inside
the business transaction; consume with `EventHandlers.on("EventType")`; handlers run inside `process_event` (idempotent, same transaction
as the inbox row). Raise to retry; poison messages go to `<svc>.events.dlq`. New event: add to `EVENT_CATALOG`, version bumps for breaking changes.
