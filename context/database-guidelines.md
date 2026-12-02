# Database guidelines
Generated reference: specs/database-design.md. Rules: one Alembic history per service (`backend/<svc>/migrations`), autogenerate then review,
expand-then-contract, `alembic check` must be clean, CHECK constraints for statuses, unique constraints for invariants, index foreign ids,
NUMERIC(14,2) money, timestamptz. Tests use `*_test` DBs (create_all/truncate); dev/prod use migrations only. Never drop/downgrade without approval.
