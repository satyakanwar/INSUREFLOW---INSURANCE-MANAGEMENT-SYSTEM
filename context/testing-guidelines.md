# Testing guidelines
Reference: TESTING_GUIDE.md and specs/testing-strategy.md. Fixtures per service in `tests/conftest.py` (TokenFactory, test DB, InMemoryBroker,
`deliver()` for events, fake clients). Cross-service flows go in tests/e2e. Map new criteria in specs/acceptance-criteria.md. Never weaken tests.
