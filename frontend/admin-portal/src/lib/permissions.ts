// UI-side mirror of the backend role -> permission map. Used only to show/hide controls;
// every action is still authorised by the backend services.
const ADMIN = [
  "customers:read", "customers:manage", "kyc:verify", "products:write", "applications:read", "applications:assign", "applications:decide",
  "policies:read", "policies:manage", "payments:read", "payments:refund", "claims:read", "claims:assign", "claims:decide", "claims:settle",
  "claims:approve_high", "documents:read", "documents:verify", "audit:read", "reports:read", "users:read", "notifications:read",
  "knowledge:manage", // RAG knowledge base (RAG_IMPLEMENTATION.md): ADMIN and SUPER_ADMIN only
];
export const ROLE_PERMISSIONS: Record<string, string[]> = {
  UNDERWRITER: ["customers:read", "kyc:verify", "applications:read", "applications:decide", "policies:read", "documents:read", "documents:verify", "users:read"],
  CLAIMS_OFFICER: ["customers:read", "policies:read", "claims:read", "claims:decide", "claims:settle", "documents:read", "documents:verify", "users:read"],
  ADMIN,
  SUPER_ADMIN: [...ADMIN, "users:manage", "roles:manage"],
};
export const STAFF_ROLES = ["SUPER_ADMIN", "ADMIN", "UNDERWRITER", "CLAIMS_OFFICER"];

export function can(roles: string[] | undefined, perm: string): boolean {
  return Boolean(roles?.some((r) => ROLE_PERMISSIONS[r]?.includes(perm)));
}
