---
name: run-tests
description: How to run InsureFlow's quality gates and tests (all or one service) and how to report results honestly.
---
# Run tests and checks

- Everything (same as CI): `.\scripts\check-all.ps1` (Windows) - Ruff, Mypy, Bandit, pip-audit, all pytest suites, ESLint, tsc, Vitest, builds.
- One service: `cd backend\policy-service; ..\..\.venv\Scripts\python -m pytest`
- All Python tests from the root: `python -m pytest` (uses root pyproject; includes tests/e2e).
- End-to-end only: `python -m pytest tests/e2e`
- Frontend: `cd frontend\client-portal; npm run lint; npm run typecheck; npm test; npm run build`
- Live smoke test against running services: `python scripts/smoke_test.py`

Tests need the `*_test` databases (created by `devtool.py setup-db`). They refuse to touch non-test databases.
Report the actual pass/fail counts from the output. If something fails, show the failure and fix the cause; never skip it.
