"""Retries with exponential backoff and jitter for calls to external services (Azure Storage, Search, OCR, ...)."""

import logging
import random
import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")
log = logging.getLogger("insureflow.retry")


def with_retries(
    fn: Callable[[], T],
    *,
    attempts: int = 3,
    base_delay: float = 0.5,
    max_delay: float = 8.0,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
    give_up_on: tuple[type[BaseException], ...] = (),
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Call fn; on a retryable error wait base_delay * 2^n (+ jitter, capped) and try again, up to `attempts` calls."""
    attempts = max(1, attempts)
    for n in range(attempts):
        try:
            return fn()
        except give_up_on:
            raise
        except retry_on as exc:
            if n == attempts - 1:
                raise
            delay = min(max_delay, base_delay * (2**n)) * (0.5 + random.random() / 2)  # noqa: S311 - jitter, not crypto
            log.info("retrying after %s (attempt %d/%d, wait %.2fs)", type(exc).__name__, n + 1, attempts, delay)
            sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover
