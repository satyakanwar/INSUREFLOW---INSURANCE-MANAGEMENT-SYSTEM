import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ClaimAiAnalysisPanel } from "../components/claim-ai-analysis";
import { ToastProvider } from "../components/ui/toast";
import { api } from "../lib/api";
import type { AiClaimAnalysis, AiClaimAnalysisResponse, ClaimSummary, Page } from "../lib/types";
import { AiClaimsPage } from "../pages/ai-claims";

const analysis: AiClaimAnalysis = {
  claimId: "cl-1", claimNo: "CLM-2026-000042", claimStatus: "SUBMITTED",
  claimSummary: "Hospitalisation claim CLM-2026-000042 for Ravi Kumar at Sunrise Hospital.",
  coverageStatus: "requires_verification",
  coverageChecks: [{ code: "POLICY_ACTIVE", result: "pass", detail: "Policy POL-1 is ACTIVE" }, { code: "PLAN_EXCLUSION", result: "verify", detail: "Diagnosis may match an exclusion" }],
  documentsStatus: "missing_documents",
  documents: [{ documentId: "d1", fileName: "bill.pdf", documentType: "Hospital bill", status: "review_required", missingFields: ["bill_date"], findings: ["Patient name differs from the claim"] }],
  missingDocuments: [{ key: "PAYMENT_RECEIPT", label: "Payment receipt" }],
  identifiedIssues: [{ code: "NAME_MISMATCH", message: "Patient name differs from the claim", source: "documents", severity: "high" }],
  recommendation: "request_additional_information", recommendationText: "Request additional information", confidence: 0.55,
  confidenceNote: "How complete the evidence is, not the probability that the claim is valid.",
  assessmentReference: { recommendation: "APPROVE", recommendedAmount: "84500.00", confidence: 0.8, officerOutcome: null, note: "Advisory only." },
  explanation: ["Read the claim (claims-service)."], notes: [], decisionNote: "This analysis does not approve or reject the claim. The officer decides.",
  analysedAt: "2026-12-09T10:00:00Z",
};
const response: AiClaimAnalysisResponse = { agent: "claims_analysis", answer: "Request additional information", analysis, disclaimer: "AI" };
const claims: Page<ClaimSummary> = {
  items: [{ id: "cl-1", claimNo: "CLM-2026-000042", policyNo: "POL-1", customerId: "c", memberName: "Ravi Kumar", claimType: "HOSPITALISATION",
    incidentDate: "2026-11-02", claimedAmount: "84500.00", approvedAmount: null, status: "SUBMITTED", assignedOfficerId: null, createdAt: "" }],
  total: 1, page: 1, pageSize: 50,
};
const notFound = Object.assign(new Error("nf"), { isAxiosError: true, response: { status: 404, data: { error: { code: "NOT_FOUND", message: "not analysed" } } } });

function wrap(ui: React.ReactNode, path = "/") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}><ToastProvider>{ui}</ToastProvider></MemoryRouter></QueryClientProvider>);
}

afterEach(() => vi.restoreAllMocks());

describe("ClaimAiAnalysisPanel", () => {
  it("runs an analysis and shows summary, coverage, documents, issues and the advisory next step", async () => {
    vi.spyOn(api, "get").mockRejectedValue(notFound);
    const post = vi.spyOn(api, "post").mockResolvedValueOnce({ data: response });
    wrap(<ClaimAiAnalysisPanel claimId="cl-1" />);
    expect(await screen.findByText(/has not been analysed yet/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Run AI analysis" }));
    expect(post).toHaveBeenCalledWith("/ai/claims/analyze", { claimId: "cl-1" }, { timeout: 120_000 });

    expect(await screen.findByText(analysis.claimSummary)).toBeInTheDocument();
    expect(screen.getByText("Request additional information")).toBeInTheDocument();
    expect(screen.getByText("Requires verification")).toBeInTheDocument();
    expect(screen.getByText(/does not approve or reject/)).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Document findings" })).getByText("Review required")).toBeInTheDocument();
    expect(screen.getByText(/Payment receipt/)).toBeInTheDocument();
    expect(screen.getByText("Confidence: 55%")).toBeInTheDocument();
    expect(screen.getByText(/not the probability/)).toBeInTheDocument();
    // no decision controls in the AI panel
    expect(screen.queryByRole("button", { name: /approve|reject/i })).toBeNull();
  });

  it("lets the officer tick issues as reviewed locally", async () => {
    vi.spyOn(api, "get").mockResolvedValue({ data: response });
    const post = vi.spyOn(api, "post");
    wrap(<ClaimAiAnalysisPanel claimId="cl-1" />);
    const box = await screen.findByRole("checkbox", { name: /Reviewed: Patient name differs/ });
    await userEvent.click(box);
    expect(box).toBeChecked();
    expect(post).not.toHaveBeenCalled(); // nothing is sent anywhere
  });

  it("shows an error from the agent service", async () => {
    vi.spyOn(api, "get").mockRejectedValue(notFound);
    vi.spyOn(api, "post").mockRejectedValueOnce(Object.assign(new Error("x"), { isAxiosError: true, response: { status: 503, data: { error: { code: "DEPENDENCY_UNAVAILABLE", message: "Claim analysis is temporarily unavailable." } } } }));
    wrap(<ClaimAiAnalysisPanel claimId="cl-1" />);
    await userEvent.click(await screen.findByRole("button", { name: "Run AI analysis" }));
    expect(await screen.findByText(/temporarily unavailable/)).toBeInTheDocument();
  });
});

describe("AiClaimsPage", () => {
  it("lists claims and shows the analysis of the selected one with a link to decide", async () => {
    vi.spyOn(api, "get").mockImplementation(async (url: string) => {
      if (url === "/claims") return { data: claims };
      if (url === "/ai/claims/cl-1/analysis") return { data: response };
      throw new Error(`unexpected GET ${url}`);
    });
    wrap(<AiClaimsPage />, "/ai-claims");
    await userEvent.click(await screen.findByRole("button", { name: /CLM-2026-000042/ }));
    expect(await screen.findByText(analysis.claimSummary)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open claim to decide" })).toHaveAttribute("href", "/claims/cl-1");
  });
});
