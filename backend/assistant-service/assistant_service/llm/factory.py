"""Moved to insureflow_common.llm.factory (shared with claims-service, ADR-019); re-exported here."""

from insureflow_common.llm.factory import (
    build_foundry_chat_model,
    build_foundry_embedder,
    chat_api_style,
    resolve_chat_endpoint,
    resolve_embedding_endpoint,
)

__all__ = ["build_foundry_chat_model", "build_foundry_embedder", "chat_api_style", "resolve_chat_endpoint", "resolve_embedding_endpoint"]
