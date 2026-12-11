"""Read-only tools over existing services' APIs: documents, claims, customers.

The token passed in is either the signed-in user's own token (requests from the portals) or this service's own
service token (automatic checks after an upload). The called services enforce ownership and permissions either way.
"""

from typing import Any

from insureflow_common.errors import AppError

from .http import StepLog, UserTokenCaller


class RecordTools:
    """GET only. There is deliberately no method that changes anything (no decide, assign, request-info or verify)."""

    def __init__(
        self,
        documents: UserTokenCaller,
        claims: UserTokenCaller,
        customers: UserTokenCaller,
        max_bytes: int,
        policies: UserTokenCaller | None = None,
        products: UserTokenCaller | None = None,
    ) -> None:
        self.documents = documents
        self.claims = claims
        self.customers = customers
        self.policies = policies
        self.products = products
        self.max_bytes = max_bytes

    def document(self, token: str, document_id: str, steps: StepLog) -> dict[str, Any]:
        return dict(self.documents.call("GET", f"/api/v1/documents/{document_id}", token, steps, tool="documents.get") or {})

    def document_content(self, token: str, document_id: str, steps: StepLog) -> bytes:
        return self.documents.get_bytes(
            f"/api/v1/documents/{document_id}/content", token, steps, tool="documents.content", max_bytes=self.max_bytes
        )

    def related_documents(self, token: str, entity_id: str, limit: int, steps: StepLog) -> list[dict[str, Any]]:
        page = self.documents.call(
            "GET", "/api/v1/documents", token, steps, tool="documents.list", params={"relatedEntityId": entity_id, "pageSize": limit}
        )
        return list((page or {}).get("items", []))

    def claim_documents(self, token: str, claim: dict[str, Any], limit: int, steps: StepLog) -> list[dict[str, Any]]:
        """Every document of a claim: those uploaded on the claim (relatedEntityId) and those attached when the claim
        was filed (the claim's documentIds; they carry no relatedEntityId). Ids the caller cannot see are skipped."""
        docs = self.related_documents(token, str(claim["id"]), limit, steps)
        seen = {str(d["id"]) for d in docs}
        for doc_id in claim.get("documentIds") or []:
            if len(docs) >= limit:
                break
            if str(doc_id) in seen:
                continue
            try:
                docs.append(self.document(token, str(doc_id), steps))
            except AppError:  # deleted, or not visible to this caller
                continue
            seen.add(str(doc_id))
        return docs

    def recent_documents(self, token: str, limit: int, steps: StepLog) -> list[dict[str, Any]]:
        """The caller's newest documents (document-service limits customers to their own)."""
        page = self.documents.call("GET", "/api/v1/documents", token, steps, tool="documents.list", params={"pageSize": limit})
        return list((page or {}).get("items", []))

    def find_claims(self, token: str, text: str, limit: int, steps: StepLog) -> list[dict[str, Any]]:
        """Claims matching a claim number (claims-service limits customers to their own)."""
        page = self.claims.call("GET", "/api/v1/claims", token, steps, tool="claims.search", params={"q": text, "pageSize": limit})
        return list((page or {}).get("items", []))

    def claim(self, token: str, claim_id: str, steps: StepLog) -> dict[str, Any]:
        return dict(self.claims.call("GET", f"/api/v1/claims/{claim_id}", token, steps, tool="claims.get") or {})

    def claim_checklist(self, token: str, claim_type: str, steps: StepLog) -> dict[str, Any]:
        return dict(
            self.claims.call(
                "GET", "/api/v1/claims/document-checklist", token, steps, tool="claims.checklist", params={"claimType": claim_type}
            )
            or {}
        )

    def customer(self, token: str, customer_id: str, own: bool, steps: StepLog) -> dict[str, Any]:
        """The customer's profile with family members. Customers read /me; staff and the service read /{id}."""
        path = "/api/v1/customers/me" if own else f"/api/v1/customers/{customer_id}"
        return dict(self.customers.call("GET", path, token, steps, tool="customers.get") or {})

    def claim_assessment(self, token: str, claim_id: str, steps: StepLog) -> dict[str, Any]:
        """The existing AI claim assessment (claims-service, ADR-019). Staff only there as well."""
        return dict(self.claims.call("GET", f"/api/v1/claims/{claim_id}/assessment", token, steps, tool="claims.assessment") or {})

    def policy(self, token: str, policy_id: str, steps: StepLog) -> dict[str, Any]:
        assert self.policies is not None
        return dict(self.policies.call("GET", f"/api/v1/policies/{policy_id}", token, steps, tool="policies.get") or {})

    def plan(self, token: str, plan_id: str, steps: StepLog) -> dict[str, Any]:
        assert self.products is not None
        return dict(self.products.call("GET", f"/api/v1/plans/{plan_id}", token, steps, tool="product.get_plan") or {})
