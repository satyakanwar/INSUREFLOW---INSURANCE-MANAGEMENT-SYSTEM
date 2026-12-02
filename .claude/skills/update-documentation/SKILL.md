---
name: update-documentation
description: Keep InsureFlow specs, architecture docs, API docs and context files in sync after a change.
---
# Update documentation

1. `python scripts/gen_docs.py` regenerates API_DOCUMENTATION.md, specs/api-contracts.md, specs/database-design.md and specs/event-contracts.md from code.
2. Hand-written docs to review: specs/business-rules.md (rule IDs), specs/acceptance-criteria.md (test mapping), ARCHITECTURE.md (diagrams, catalogue),
   DEVELOPMENT_GUIDE.md (commands), TROUBLESHOOTING.md (new failure modes), docs/adr/ (decisions).
3. context/ files are short pointers for AI assistants; update them only when a convention changes. Avoid copying large sections between files.
