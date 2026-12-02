# Coding standards
Python 3.12, Ruff (line 140, rules in pyproject.toml), Mypy (typed defs), no bare `except` without logging, `Decimal` for money,
timezone-aware UTC datetimes, errors as `AppError` subclasses with stable `code`. Business numbers via `next_number`. No print in services.
TypeScript strict, ESLint (no `any`), React function components, React Query for server state, RHF + Zod for forms, Tailwind utilities.
Shared frontend files are duplicated across portals on purpose (independent apps); change both copies.
