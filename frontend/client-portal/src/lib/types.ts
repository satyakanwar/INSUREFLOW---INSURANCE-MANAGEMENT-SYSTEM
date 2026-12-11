// API types (JSON is camelCase). Money arrives as strings to avoid floating-point errors.
export type Money = string;
export interface Page<T> { items: T[]; total: number; page: number; pageSize: number }

export interface User {
  id: string; email: string; fullName: string; phone: string | null; userType: "customer" | "staff"; roles: string[];
  isActive: boolean; emailVerified: boolean; mfaEnabled: boolean; lastLoginAt: string | null; createdAt: string;
}
export interface Session { accessToken: string; expiresIn: number; user: User; mfaSetupRequired?: boolean }

export interface Address { id: string; addressType: string; line1: string; line2?: string | null; city: string; state: string; pincode: string; isPrimary: boolean }
export interface Nominee { id: string; fullName: string; relationship: string; dateOfBirth?: string | null; phone?: string | null; sharePercent: number }
export interface FamilyMember { id: string; fullName: string; relationship: string; dateOfBirth: string; gender?: string | null }
export interface Customer {
  id: string; email: string; fullName: string; phone: string | null; dateOfBirth: string | null; gender: string | null; occupation: string | null;
  annualIncomeBand: string | null; isActive: boolean; kycStatus: "NOT_SUBMITTED" | "PENDING" | "VERIFIED" | "REJECTED" | "RESUBMISSION_REQUIRED"; kycIdType: string | null;
  kycIdLast4: string | null; kycDocumentIds: string[]; kycSubmittedAt: string | null; kycRejectionReason: string | null; kycResubmitMessage: string | null; profileComplete: boolean;
  addresses: Address[]; nominees: Nominee[]; familyMembers: FamilyMember[]; createdAt: string;
}
export interface CustomerSummary { id: string; email: string; fullName: string; phone: string | null; kycStatus: string; isActive: boolean; createdAt: string }

export interface CoverageItem { name: string; description: string; limit?: string | null }
export interface Plan {
  id: string; code: string; name: string; categoryId: string; categoryName: string; line: string; planType: string; tagline: string | null;
  description: string; minEntryAge: number; maxEntryAge: number; minMemberAge: number; maxMembers: number; policyTermYears: number;
  sumInsuredOptions: number[]; coverage: CoverageItem[]; exclusions: string[]; waitingPeriods: { condition: string; months: number }[];
  keyFeatures: string[]; isActive: boolean; isIllustrative: boolean; startingPremiumHint: Money | null;
}
export interface Category { id: string; code: string; name: string; line: string; description: string | null; isActive: boolean }
export interface AgeBand { minAge: number; maxAge: number; ratePerLakh: Money }
export interface RatingTable {
  id: string; planId: string; version: number; effectiveFrom: string; isActive: boolean; ageBands: AgeBand[];
  memberFactors: Record<string, number>; loadings: Record<string, number>; discounts: Record<string, number>; minPremium: Money; notes: string | null;
}
export interface TaxSetting { id: string; code: string; line: string; ratePercent: Money; effectiveFrom: string; note: string | null }

export interface QuoteMember { relationship: string; age: number; smoker?: boolean; preExisting?: boolean }
export interface BreakdownLine { label: string; amount: Money }
export interface Estimate {
  planId: string; planName: string; sumInsured: number; members: QuoteMember[]; ratingVersion: number; breakdown: BreakdownLine[];
  basePremium: Money; loadingAmount: Money; discountAmount: Money; netPremium: Money; taxCode: string; taxRate: Money; taxAmount: Money;
  totalPremium: Money; illustrative: boolean;
}
export interface Quote extends Estimate {
  id: string; quoteNo: string; customerId: string; planCode: string; planType: string; line: string; purpose: "NEW" | "RENEWAL";
  policyId: string | null; status: "ACTIVE" | "USED" | "EXPIRED"; validUntil: string; createdAt: string;
}

export interface InfoRequest { id: string; message: string; response: string | null; documentIds: string[]; status: string; createdAt: string; answeredAt: string | null }
export interface TimelineItem { action: string; fromStatus: string | null; toStatus: string | null; note: string | null; actorRole: string | null; at: string }
export interface ApplicationMember {
  memberId: string; fullName: string; relationship: string; dateOfBirth: string; gender: string; heightCm?: number | null; weightKg?: number | null;
  smoker: boolean; preExisting: boolean; medicalHistory?: string | null;
}
export interface Application {
  id: string; applicationNo: string; customerId: string; quoteId: string; planId: string; planName: string; planType: string; sumInsured: number;
  premiumTotal: Money; quoteSnapshot: { breakdown: BreakdownLine[]; quoteNo: string; ratingVersion: number }; proposer: { fullName: string; email: string; phone?: string };
  members: ApplicationMember[]; nominee: { fullName: string; relationship: string } | null; documentIds: string[]; declarationsAccepted: boolean;
  status: string; assignedUnderwriterId: string | null; decisionReason: string | null; decidedAt: string | null; approvalExpiresAt: string | null;
  submittedAt: string | null; policyId: string | null; createdAt: string; infoRequests: InfoRequest[]; timeline: TimelineItem[];
}
export interface ApplicationSummary {
  id: string; applicationNo: string; customerId: string; planName: string; sumInsured: number; premiumTotal: Money; status: string;
  assignedUnderwriterId: string | null; proposer: { fullName: string }; submittedAt: string | null; createdAt: string;
}

export interface PolicyTerm { termNo: number; startDate: string | null; endDate: string | null; premiumTotal: Money; paymentId: string }
export interface Policy {
  id: string; policyNo: string; applicationId: string; customerId: string; planId: string; planName: string; planType: string; line: string;
  sumInsured: number; remainingSumInsured: Money; claimsApprovedTotal: Money; proposer: { fullName: string; email: string };
  members: ApplicationMember[]; nominee: { fullName: string; relationship: string } | null; status: string; startDate: string | null;
  endDate: string | null; currentTermNo: number; activatedAt: string | null; cancelledAt: string | null; renewalOpen: boolean;
  pendingRenewalId: string | null; terms: PolicyTerm[];
  cancellation: { status: string; reason: string; refundAmount: Money | null; decisionNote: string | null; requestedAt: string } | null; createdAt: string;
}
export interface PolicyHistory { action: string; details: Record<string, unknown>; actorRole: string | null; at: string }
export interface Renewal { id: string; policyId: string; quoteId: string; premiumTotal: Money; status: string; expiresAt: string }

export interface Refund { id: string; refundNo: string; paymentId: string; amount: Money; reason: string; source: string; status: string; createdAt: string }
export interface Payment {
  id: string; paymentNo: string; customerId: string; purpose: "NEW_POLICY" | "RENEWAL"; referenceId: string; description: string; amount: Money;
  refundedAmount: Money; currency: string; status: string; provider: string; providerOrderId: string; providerPaymentId: string | null;
  failureReason: string | null; verifiedAt: string | null; createdAt: string; refunds: Refund[];
  checkout: { provider: string; orderId: string; amount: Money; currency: string; description: string } | null;
}

export interface Claim {
  id: string; claimNo: string; policyId: string; policyNo: string; customerId: string; memberId: string; memberName: string; memberRelationship: string;
  claimType: string; incidentDate: string; admissionDate: string | null; dischargeDate: string | null; hospitalName: string; diagnosisSummary: string;
  claimedAmount: Money; approvedAmount: Money | null; status: string; assignedOfficerId: string | null; decisionReason: string | null;
  decidedAt: string | null; settlementReference: string | null; settledAmount: Money | null; settledOn: string | null; documentIds: string[];
  policySnapshot: Record<string, unknown>; createdAt: string;
  history: { fromStatus: string | null; toStatus: string; note: string | null; actorRole: string | null; at: string }[]; infoRequests: InfoRequest[];
}
export interface ClaimSummary {
  id: string; claimNo: string; policyNo: string; customerId: string; memberName: string; claimType: string; incidentDate: string;
  claimedAmount: Money; approvedAmount: Money | null; status: string; assignedOfficerId: string | null; createdAt: string;
}

export interface DocumentInfo {
  id: string; ownerCustomerId: string; category: string; relatedEntityType: string | null; relatedEntityId: string | null; originalFilename: string;
  contentType: string; sizeBytes: number; status: string; rejectionReason: string | null; verifiedAt: string | null; createdAt: string;
}
export interface AppNotification { id: string; category: string; title: string; body: string; link: string | null; isRead: boolean; createdAt: string; readAt: string | null }

// Knowledge-base RAG assistant (RAG_IMPLEMENTATION.md, "API contract"; /api/v1/assistant/*).
export type KnowledgeDocumentType = "POLICY_WORDING" | "BROCHURE" | "CLAIM_GUIDE" | "FAQ" | "PROCEDURE" | "OTHER";
export type KnowledgeAudience = "CUSTOMER" | "STAFF" | "ALL";
export type KnowledgeDocumentStatus = "PENDING" | "PROCESSING" | "INDEXED" | "FAILED" | "DELETING";
export interface ChatSource { documentId: string; documentName: string; documentType: KnowledgeDocumentType; planCode: string | null; page: number; version?: number; chunkId: string }
export interface ChatRequest { message: string; conversationId?: string }
export interface ChatResponse {
  conversationId: string; messageId: string; answer: string; sources: ChatSource[]; grounded: boolean;
  provider: "microsoft_foundry" | "azure_openai" | "anthropic" | "extractive" | "none"; disclaimer: string;
}
export interface ConversationSummary { id: string; title: string; messageCount: number; createdAt: string; updatedAt: string }
export interface ConversationMessage { id: string; role: "user" | "assistant"; content: string; sources: ChatSource[]; grounded: boolean | null; createdAt: string }
export interface ConversationDetail { id: string; title: string; createdAt: string; updatedAt: string; messages: ConversationMessage[] }
export interface KnowledgeDocument {
  id: string; title: string; filename: string; documentType: KnowledgeDocumentType; audience: KnowledgeAudience; planCode: string | null; version: number;
  allowedRoles?: string[] | null; contentType?: string;
  status: KnowledgeDocumentStatus; errorMessage: string | null; sizeBytes: number; sha256: string; pageCount: number | null; chunkCount: number | null;
  embeddingModel: string | null; uploadedBy: string; createdAt: string; updatedAt: string; indexedAt: string | null;
}

// Multi-agent AI assistant (agent-service, ADR-021; /api/v1/ai/*). The Supervisor routes each message to the agents it needs.
export type AiAgent = "supervisor" | "customer_support" | "document_verification" | "claims_analysis";
export interface AiSource { kind: "document" | "product"; title: string; documentId?: string | null; page?: number | null; planCode?: string | null }
export interface AiPlanComparisonRow {
  code: string; name: string; planType: string | null; categoryName: string | null; sumInsuredOptions: number[] | null; minEntryAge: number | null;
  maxEntryAge: number | null; maxMembers: number | null; policyTermYears: number | null; startingPremiumHint: string | null;
  coverage: string[]; exclusions: string[]; waitingPeriods: { condition: string; months: number | null }[];
}
/** What a customer may see about a check of their own upload (no internal flags, no extracted evidence). */
export interface CustomerVerification {
  documentId: string; fileName: string | null; documentStatus: "looks_complete" | "under_review" | "unreadable"; documentTypeLabel: string | null;
  message: string; missingFields: string[]; problems: string[]; missingDocuments: { key: string; label: string; hint?: string }[]; checkedAt: string;
}
export interface AiDocumentChoice { documentId: string; fileName: string | null; category: string | null; uploadedAt: string | null }
export interface AiData {
  route?: AiAgent[]; routedBy?: string; planComparison?: AiPlanComparisonRow[]; verification?: CustomerVerification;
  documentChoices?: AiDocumentChoice[]; errors?: { agent: string; code: string; message: string }[];
}
export interface AiChatRequest { message: string; conversationId?: string; documentId?: string }
export interface AiChatResponse {
  conversationId: string; messageId: string; agent: AiAgent; route: AiAgent[]; answer: string; verified: boolean; degraded: boolean;
  sources: AiSource[]; data: AiData; disclaimer: string;
}
export interface AiConversationSummary { id: string; title: string; createdAt: string; updatedAt: string }
export interface AiMessage { id: string; role: "user" | "assistant"; content: string; agent: AiAgent | null; verified: boolean | null; sources: AiSource[]; data: AiData; createdAt: string }
export interface AiConversationDetail extends AiConversationSummary { messages: AiMessage[] }
