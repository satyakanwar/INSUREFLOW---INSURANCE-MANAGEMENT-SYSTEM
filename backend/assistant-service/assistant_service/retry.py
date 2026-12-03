"""Moved to insureflow_common.retry (shared by assistant-service and document-service); re-exported for existing imports."""

from insureflow_common.retry import with_retries

__all__ = ["with_retries"]
