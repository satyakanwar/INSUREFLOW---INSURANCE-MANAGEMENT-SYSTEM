import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AxiosError, AxiosHeaders } from "axios";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastProvider } from "../components/ui/toast";
import { api } from "../lib/api";
import type { ChatResponse, ConversationDetail, Page, ConversationSummary } from "../lib/types";
import { AssistantPage, uniqueCitations } from "../pages/assistant";

const ABSTAIN = "I could not find sufficient information in the available insurance documents to answer this question.";
const emptyPage: Page<ConversationSummary> = { items: [], total: 0, page: 1, pageSize: 50 };

function chatOut(overrides: Partial<ChatResponse> = {}): ChatResponse {
  return {
    conversationId: "c-1", messageId: "m-2", answer: "Pre-existing diseases are covered after 36 months.\nSee section 4.",
    sources: [
      { documentId: "d-1", documentName: "Gold Policy Wording", documentType: "POLICY_WORDING", planCode: "GOLD", page: 4, chunkId: "k1" },
      { documentId: "d-1", documentName: "Gold Policy Wording", documentType: "POLICY_WORDING", planCode: "GOLD", page: 4, chunkId: "k2" },
      { documentId: "d-2", documentName: "Claim Guide", documentType: "CLAIM_GUIDE", planCode: null, page: 2, chunkId: "k3" },
    ],
    grounded: true, provider: "extractive", disclaimer: "Automated answer from documents; not advice.", ...overrides,
  };
}

function mockGet(detail?: ConversationDetail) {
  return vi.spyOn(api, "get").mockImplementation(async (url: string) => {
    if (url === "/assistant/conversations") return { data: emptyPage };
    if (detail && url === `/assistant/conversations/${detail.id}`) return { data: detail };
    throw new Error(`unexpected GET ${url}`);
  });
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter><ToastProvider><AssistantPage /></ToastProvider></MemoryRouter></QueryClientProvider>);
}

afterEach(() => vi.restoreAllMocks());

describe("AssistantPage", () => {
  it("shows example questions when there is no conversation", async () => {
    mockGet();
    renderPage();
    expect(screen.getByRole("button", { name: "What is the waiting period for pre-existing diseases?" })).toBeInTheDocument();
    expect(await screen.findByText("No conversations yet.")).toBeInTheDocument();
  });

  it("sends a message and renders the answer with de-duplicated citations", async () => {
    mockGet({ id: "c-1", title: "Waiting period", createdAt: "", updatedAt: "", messages: [] });
    const post = vi.spyOn(api, "post").mockResolvedValueOnce({ data: chatOut() });
    renderPage();
    await userEvent.type(screen.getByLabelText("Your question"), "What is the waiting period?{Enter}");

    expect(await screen.findByText(/Pre-existing diseases are covered after 36 months/)).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith("/assistant/chat", { message: "What is the waiting period?" });
    const sources = screen.getByRole("list", { name: "Sources" });
    expect(within(sources).getAllByRole("listitem")).toHaveLength(2);
    expect(within(sources).getByText("Gold Policy Wording · p. 4")).toBeInTheDocument();
    expect(within(sources).getByText("Claim Guide · p. 2")).toBeInTheDocument();
    expect(screen.getByText("Automated answer from documents; not advice.")).toBeInTheDocument();
    expect(screen.queryByText("No matching document found")).not.toBeInTheDocument();
  });

  it("continues the conversation with the returned conversationId", async () => {
    mockGet({ id: "c-1", title: "Waiting period", createdAt: "", updatedAt: "", messages: [] });
    const post = vi.spyOn(api, "post")
      .mockResolvedValueOnce({ data: chatOut() })
      .mockResolvedValueOnce({ data: chatOut({ messageId: "m-4", answer: "Yes, 30 days for illness." }) });
    renderPage();
    await userEvent.type(screen.getByLabelText("Your question"), "First question{Enter}");
    await screen.findByText(/covered after 36 months/);
    await userEvent.type(screen.getByLabelText("Your question"), "Second question{Enter}");
    expect(await screen.findByText("Yes, 30 days for illness.")).toBeInTheDocument();
    expect(post).toHaveBeenLastCalledWith("/assistant/chat", { message: "Second question", conversationId: "c-1" });
  });

  it("shows the abstention note when the answer is not grounded", async () => {
    mockGet({ id: "c-1", title: "x", createdAt: "", updatedAt: "", messages: [] });
    vi.spyOn(api, "post").mockResolvedValueOnce({ data: chatOut({ answer: ABSTAIN, sources: [], grounded: false }) });
    renderPage();
    await userEvent.click(screen.getByRole("button", { name: "What documents are required to file a claim?" }));
    expect(await screen.findByText(ABSTAIN)).toBeInTheDocument();
    expect(screen.getByText("No matching document found")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Sources" })).not.toBeInTheDocument();
  });

  it("renders answer text as plain text, never HTML", async () => {
    mockGet({ id: "c-1", title: "x", createdAt: "", updatedAt: "", messages: [] });
    vi.spyOn(api, "post").mockResolvedValueOnce({ data: chatOut({ answer: "<img src=x onerror=alert(1)><b>bold</b>", sources: [] }) });
    const { container } = renderPage();
    await userEvent.type(screen.getByLabelText("Your question"), "Hello there{Enter}");
    expect(await screen.findByText("<img src=x onerror=alert(1)><b>bold</b>")).toBeInTheDocument();
    expect(container.querySelector("img[src=x]")).toBeNull();
  });

  it("asks the user to wait on 429 and keeps the typed text", async () => {
    mockGet();
    const err = new AxiosError("Too Many Requests", "ERR", undefined, undefined, {
      status: 429, statusText: "", headers: { "retry-after": "12" }, config: { headers: new AxiosHeaders() },
      data: { error: { code: "RATE_LIMITED", message: "Too many requests" } },
    });
    vi.spyOn(api, "post").mockRejectedValueOnce(err);
    renderPage();
    await userEvent.type(screen.getByLabelText("Your question"), "Any question{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("Please wait a moment (about 12 s) and try again.");
    expect(screen.getByLabelText("Your question")).toHaveValue("Any question");
  });

  it("shows the server error envelope message", async () => {
    mockGet();
    const err = new AxiosError("fail", "ERR", undefined, undefined, {
      status: 404, statusText: "", headers: {}, config: { headers: new AxiosHeaders() },
      data: { error: { code: "NOT_FOUND", message: "Conversation not found" } },
    });
    vi.spyOn(api, "post").mockRejectedValueOnce(err);
    renderPage();
    await userEvent.type(screen.getByLabelText("Your question"), "Any question{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("Conversation not found");
  });

  it("validates the message length before calling the API", async () => {
    mockGet();
    const post = vi.spyOn(api, "post");
    renderPage();
    await userEvent.type(screen.getByLabelText("Your question"), "a{Enter}");
    expect(post).not.toHaveBeenCalled();
  });

  it("keeps a newline on Shift+Enter instead of sending", async () => {
    mockGet();
    const post = vi.spyOn(api, "post");
    renderPage();
    await userEvent.type(screen.getByLabelText("Your question"), "Line one{Shift>}{Enter}{/Shift}Line two");
    expect(screen.getByLabelText("Your question")).toHaveValue("Line one\nLine two");
    expect(post).not.toHaveBeenCalled();
  });
});

describe("uniqueCitations", () => {
  it("keeps one entry per document and page", () => {
    const s = chatOut().sources;
    expect(uniqueCitations([...s, { ...s[0], page: 5 }]).map((c) => `${c.name} p${c.page}`)).toEqual(["Gold Policy Wording p4", "Claim Guide p2", "Gold Policy Wording p5"]);
  });
});

describe("citation versions", () => {
  it("shows the document version when the server sends it", async () => {
    const { citationLabel } = await import("../pages/assistant");
    expect(citationLabel({ name: "Gold Policy Wording", page: 4, version: 3 })).toBe("Gold Policy Wording · p. 4 · v3");
    expect(uniqueCitations([
      { documentId: "d", documentName: "W", documentType: "POLICY_WORDING", planCode: null, page: 1, version: 1, chunkId: "a" },
      { documentId: "d", documentName: "W", documentType: "POLICY_WORDING", planCode: null, page: 1, version: 2, chunkId: "b" },
    ])).toHaveLength(2);
  });
});
