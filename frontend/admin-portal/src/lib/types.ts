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
export interface CustomerSummary {
  id: string; email: string; fullName: string; phone: string | null; kycStatus: string; isActive: boolean; createdAt: string;
  kycSubmittedAt?: string | null; kycAiRecommendation?: KycRecommendation | null; kycAiConfidence?: string | null; kycAiFastTrack?: boolean;
}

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

// AI claim assessment (ADR-019). Advisory: the claims officer makes the decision.
export interface AssessmentCheck { code: string; label: string; status: "PASS" | "WARN" | "FAIL" | "NA"; detail: string }
export interface AssessmentDocument {
  documentId: string; filename: string; category: string; docType: string; typeConfidence: string | null; readMethod: string;
  extractMethod: string | null; pages: number; issue: string | null; issueDetail: string | null; ignored: string | null; duplicateOf: string[];
  fields: Record<string, unknown>;
}
export interface ClaimAssessment {
  id: string; runNo: number; trigger: string; status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED" | "SUPERSEDED"; attempts: number;
  errorMessage: string | null; mode: "AI" | "RULES_ONLY" | null; model: string | null; recommendation: "APPROVE" | "PARTIAL" | "REJECT" | "NEED_INFO" | null;
  recommendedAmount: Money | null; confidence: "HIGH" | "MEDIUM" | "LOW" | null; reasons: { code: string; text: string }[]; checks: AssessmentCheck[];
  deductions: { label: string; amount: Money; reason: string }[]; riskFlags: { code: string; severity: string; detail: string }[];
  documents: AssessmentDocument[]; facts: Record<string, unknown>; checklist: { missing?: { key: string; label: string; hint: string }[] };
  customerRequest: string | null; createdAt: string; startedAt: string | null; completedAt: string | null;
}
export interface ClaimAssessmentView {
  claimId: string; claimNo: string; aiEnabled: boolean; modelConfigured: boolean; ocrEnabled: boolean;
  latest: ClaimAssessment | null; latestCompleted: ClaimAssessment | null;
  aiRecommendation: string | null; aiRecommendedAmount: Money | null; aiOutcome: "AGREED" | "CHANGED" | "OVERRIDDEN" | "NO_AI" | null;
}

// AI KYC validation (ADR-020). Advisory: the underwriter verifies or rejects.
export type KycRecommendation = "VERIFY" | "NEEDS_REVIEW" | "REJECT" | "RESUBMIT";
export interface KycCheckDoc {
  documentId: string; filename: string; docType: string; readMethod: string; extractMethod: string | null; pages: number;
  ocrConfidence: number | null; issue: string | null; issueDetail: string | null; ignored: string | null; editedHint: string | null;
  fields: { docType?: string; name?: string | null; dateOfBirth?: string | null; yearOfBirth?: number | null; idLast4?: string | null;
    expiry?: string | null; hasAddress?: boolean | null; aadhaarMasked?: boolean | null; qualityIssues?: string[]; tamperSigns?: string[]; notes?: string | null };
}
export interface KycCheck {
  id: string; runNo: number; trigger: string; status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED" | "SUPERSEDED"; attempts: number;
  errorMessage: string | null; mode: "AI" | "RULES_ONLY" | null; model: string | null; idType: string | null;
  recommendation: KycRecommendation | null; confidence: "HIGH" | "MEDIUM" | "LOW" | null; fastTrack: boolean;
  reasons: { code: string; text: string }[]; checks: AssessmentCheck[]; riskFlags: { code: string; severity: string; detail: string }[];
  documents: KycCheckDoc[]; customerMessage: string | null; createdAt: string; completedAt: string | null;
}
export interface KycCheckView {
  customerId: string; kycStatus: string; aiEnabled: boolean; modelConfigured: boolean; ocrEnabled: boolean;
  latest: KycCheck | null; latestCompleted: KycCheck | null; aiOutcome: "AGREED" | "REVIEWED" | "OVERRIDDEN" | "NO_AI" | null;
}

// AI Claims Assistant (agent-service Claims Analysis Agent, ADR-021; /api/v1/ai/claims/*). Advisory only: never decides.
export type AiNextStep = "request_additional_information" | "further_investigation" | "human_review";
export interface AiClaimIssue { code: string; message: string; source: string; severity: "high" | "medium" | "low" }
export interface AiClaimDocument { documentId: string; fileName: string | null; documentType: string | null; status: "no_issues_found" | "review_required" | "unreadable"; missingFields: string[]; findings: string[] }
export interface AiClaimAnalysis {
  claimId: string; claimNo: string | null; claimStatus: string | null; claimSummary: string;
  coverageStatus: "within_policy_terms" | "requires_verification" | "outside_policy_terms";
  coverageChecks: { code: string; result: "pass" | "fail" | "verify"; detail: string }[];
  documentsStatus: string; documents: AiClaimDocument[]; missingDocuments: { key: string; label: string; hint?: string }[];
  identifiedIssues: AiClaimIssue[]; recommendation: AiNextStep; recommendationText: string; confidence: number; confidenceNote: string;
  assessmentReference: { recommendation: string | null; recommendedAmount: Money | null; confidence: number | null; officerOutcome: string | null; note: string } | null;
  explanation: string[]; notes: string[]; decisionNote: string; analysedAt?: string;
}
export interface AiClaimAnalysisResponse { agent: string; answer: string; analysis: AiClaimAnalysis; disclaimer: string }
