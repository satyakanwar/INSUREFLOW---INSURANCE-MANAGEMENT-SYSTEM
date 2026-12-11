import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastProvider } from "../components/ui/toast";
import { api } from "../lib/api";
import type { AiChatResponse, AiConversationDetail, AiConversationSummary, DocumentInfo, Page } from "../lib/types";
import { AiAssistantPage, RichText, sourceLabels } from "../pages/ai-assistant";

const emptyPage: Page<AiConversationSummary> = { items: [], total: 0, page: 1, pageSize: 50 };
const doc: DocumentInfo = {
  id: "doc-1", ownerCustomerId: "me", category: "CLAIM", relatedEntityType: "CLAIM", relatedEntityId: "cl-1", originalFilename: "bill.pdf",
  contentType: "application/pdf", sizeBytes: 1200, status: "PENDING", rejectionReason: null, verifiedAt: null, createdAt: "2026-12-01T10:00:00Z",
};

function reply(overrides: Partial<AiChatResponse> = {}): AiChatResponse {
  return {
    conversationId: "c-1", messageId: "m-1", agent: "customer_support", route: ["customer_support"],
    answer: "Hospitalisation is covered up to the sum insured.", verified: true, degraded: false,
    sources: [
      { kind: "document", title: "Family Shield wording.pdf", documentId: "k1", page: 4 },
      { kind: "document", title: "Family Shield wording.pdf", documentId: "k1", page: 4 },
    ],
    data: { route: ["customer_support"], routedBy: "rules" }, disclaimer: "AI answers may be incomplete.", ...overrides,
  };
}

function mockGet(detail?: AiConversationDetail) {
  return vi.spyOn(api, "get").mockImplementation(async (url: string) => {
    if (url === "/ai/conversations") return { data: emptyPage };
    if (url === "/documents") return { data: { items: [doc], total: 1, page: 1, pageSize: 20 } };
    if (detail && url === `/ai/conversations/${detail.id}`) return { data: detail };
    throw new Error(`unexpected GET ${url}`);
  });
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter><ToastProvider><AiAssistantPage /></ToastProvider></MemoryRouter></QueryClientProvider>);
}

const empty = (id = "c-1"): AiConversationDetail => ({ id, title: "t", createdAt: "", updatedAt: "", messages: [] });

afterEach(() => vi.restoreAllMocks());

describe("AiAssistantPage", () => {
  it("asks a question and shows the answer, its sources and which agent handled it", async () => {
    mockGet(empty());
    const post = vi.spyOn(api, "post").mockResolvedValueOnce({ data: reply() });
    renderPage();
    await userEvent.type(screen.getByLabelText("Your message"), "What does my plan cover?{Enter}");
    expect(await screen.findByText("Hospitalisation is covered up to the sum insured.")).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith("/ai/chat", { message: "What does my plan cover?" }, { timeout: 120_000 });
    expect(within(screen.getByRole("list", { name: "Sources" })).getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByLabelText("Handled by")).toHaveTextContent("Support");
  });

  it("attaches one of the customer's own documents and shows the customer-safe check", async () => {
    mockGet(empty());
    const post = vi.spyOn(api, "post").mockResolvedValueOnce({
      data: reply({
        agent: "document_verification", route: ["document_verification"], answer: "We could read your document.", sources: [],
        data: {
          route: ["document_verification"],
          verification: {
            documentId: "doc-1", fileName: "bill.pdf", documentStatus: "under_review", documentTypeLabel: "Hospital bill", message: "m",
            missingFields: ["bill_date"], problems: ["The patient name does not match the claim"],
            missingDocuments: [{ key: "PAYMENT_RECEIPT", label: "Payment receipt" }], checkedAt: "2026-12-09T10:00:00Z",
          },
        },
      }),
    });
    renderPage();
    await userEvent.click(screen.getByRole("button", { name: "Check a document" }));
    await userEvent.click(await screen.findByRole("button", { name: /bill\.pdf/ }));
    await userEvent.type(screen.getByLabelText("Your message"), "Is this complete?{Enter}");
    expect(post).toHaveBeenCalledWith("/ai/chat", { message: "Is this complete?", documentId: "doc-1" }, { timeout: 120_000 });
    const card = await screen.findByLabelText("Document check");
    expect(within(card).getByText("Needs a closer look")).toBeInTheDocument();
    expect(within(card).getByText(/bill date/)).toBeInTheDocument();
    expect(within(card).getByRole("list", { name: "Missing documents" })).toHaveTextContent("Payment receipt");
  });

  it("offers the documents the supervisor listed when it needs to know which one to check", async () => {
    mockGet(empty());
    const post = vi.spyOn(api, "post")
      .mockResolvedValueOnce({
        data: reply({
          agent: "supervisor", route: [], answer: "Which document should I check?", verified: false, sources: [],
          data: { route: [], documentChoices: [{ documentId: "doc-1", fileName: "bill.pdf", category: "CLAIM", uploadedAt: null }] },
        }),
      })
      .mockResolvedValueOnce({ data: reply({ messageId: "m-2", answer: "Checked." }) });
    renderPage();
    await userEvent.type(screen.getByLabelText("Your message"), "check my bill{Enter}");
    await userEvent.click(await screen.findByRole("button", { name: "Check bill.pdf" }));
    expect(post).toHaveBeenLastCalledWith("/ai/chat", { message: "Please check bill.pdf", conversationId: "c-1", documentId: "doc-1" }, { timeout: 120_000 });
  });

  it("renders a plan comparison table from catalogue data", async () => {
    mockGet(empty());
    vi.spyOn(api, "post").mockResolvedValueOnce({
      data: reply({
        data: {
          route: ["customer_support"],
          planComparison: [
            { code: "A", name: "Plan A", planType: "INDIVIDUAL", categoryName: "Health", sumInsuredOptions: [300000], minEntryAge: 18, maxEntryAge: 60, maxMembers: 1,
              policyTermYears: 1, startingPremiumHint: "5200", coverage: ["Hospitalisation"], exclusions: [], waitingPeriods: [] },
            { code: "B", name: "Plan B", planType: "FAMILY_FLOATER", categoryName: "Health", sumInsuredOptions: [500000], minEntryAge: 18, maxEntryAge: 65, maxMembers: 6,
              policyTermYears: 1, startingPremiumHint: "8500", coverage: ["Maternity"], exclusions: ["Cosmetic surgery"], waitingPeriods: [{ condition: "PED", months: 36 }] },
          ],
        },
      }),
    });
    renderPage();
    await userEvent.type(screen.getByLabelText("Your message"), "compare A and B{Enter}");
    const table = await screen.findByRole("table", { name: "Plan comparison" });
    expect(within(table).getByText("Cosmetic surgery")).toBeInTheDocument();
    expect(within(table).getByText("PED: 36 mo")).toBeInTheDocument();
  });

  it("keeps the text and explains the error when sending fails", async () => {
    mockGet();
    vi.spyOn(api, "post").mockRejectedValueOnce(Object.assign(new Error("boom"), { isAxiosError: true, response: { status: 404, data: {} } }));
    renderPage();
    await userEvent.type(screen.getByLabelText("Your message"), "check document xyz{Enter}");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByLabelText("Your message")).toHaveValue("check document xyz");
  });
});

describe("helpers", () => {
  it("renders **bold** labels without interpreting HTML", () => {
    const { container } = render(<RichText text={"**Answer:** <b>not html</b>"} />);
    expect(container.querySelector("strong")?.textContent).toBe("Answer:");
    expect(container.querySelector("b")).toBeNull();
  });

  it("labels and de-duplicates sources", () => {
    expect(sourceLabels([
      { kind: "document", title: "W.pdf", page: 2 },
      { kind: "document", title: "W.pdf", page: 2 },
      { kind: "product", title: "Plan catalogue: Gold", planCode: "G" },
    ])).toEqual(["W.pdf · p. 2", "Plan catalogue: Gold"]);
  });
});

describe("AiAssistantPage upload", () => {
  it("uploads a new file from Check a document and attaches it to the next message", async () => {
    mockGet(empty());
    const uploaded = { ...doc, id: "doc-new", originalFilename: "04-lab-report.pdf", category: "MEDICAL" };
    const post = vi.spyOn(api, "post").mockImplementation(async (url: string, body?: unknown) => {
      if (url === "/documents") {
        expect((body as FormData).get("category")).toBe("MEDICAL");
        return { data: uploaded };
      }
      return { data: reply({ messageId: "m-9", answer: "Checked." }) };
    });
    renderPage();
    await userEvent.click(screen.getByRole("button", { name: "Check a document" }));
    const file = new File(["%PDF-1.4"], "04-lab-report.pdf", { type: "application/pdf" });
    await userEvent.upload(screen.getByLabelText("Upload and check"), file);
    expect(await screen.findByText("Document: 04-lab-report.pdf")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Your message"), "Is this complete?{Enter}");
    expect(post).toHaveBeenLastCalledWith("/ai/chat", { message: "Is this complete?", documentId: "doc-new" }, { timeout: 120_000 });
  });
});
