"""Moved to insureflow_common.llm.endpoint (shared with claims-service, ADR-019); re-exported here."""

from insureflow_common.llm.endpoint import (
    ENTRA_SCOPE,
    KEY_HEADER,
    KINDS,
    EndpointConfigError,
    ResolvedEndpoint,
    detect_kind,
    detect_operation,
    resolve_endpoint,
)

__all__ = [
    "ENTRA_SCOPE",
    "KEY_HEADER",
    "KINDS",
    "EndpointConfigError",
    "ResolvedEndpoint",
    "detect_kind",
    "detect_operation",
    "resolve_endpoint",
]
