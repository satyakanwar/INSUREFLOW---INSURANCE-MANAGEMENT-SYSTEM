import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastProvider } from "../components/ui/toast";
import { api } from "../lib/api";
import type { ChatResponse } from "../lib/types";
import { KnowledgeAssistantPage, citationLabel, uniqueCitations } from "../pages/assistant";

function wrap(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter><ToastProvider>{ui}</ToastProvider></MemoryRouter></QueryClientProvider>);
}

afterEach(() => vi.restoreAllMocks());

describe("KnowledgeAssistantPage (staff)", () => {
  it("asks a question and shows document, page and version citations as plain text", async () => {
    vi.spyOn(api, "get").mockImplementation(async (url: string) => {
      if (url === "/assistant/conversations") return { data: { items: [], total: 0, page: 1, pageSize: 50 } };
      throw new Error(`unexpected GET ${url}`);
    });
    const reply: ChatResponse = {
      conversationId: "c-1", messageId: "m-1", answer: "Diabetes applicants get a loading review. <b>bold</b>", grounded: true,
      provider: "microsoft_foundry", disclaimer: "Generated from documents.",
      sources: [{ documentId: "d-1", documentName: "UW manual.docx", documentType: "PROCEDURE", planCode: null, page: 3, version: 2, chunkId: "x" }],
    };
    const post = vi.spyOn(api, "post").mockResolvedValueOnce({ data: reply });
    wrap(<KnowledgeAssistantPage />);
    expect(screen.getByRole("heading", { name: "AI Knowledge Assistant" })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Your question"), "What is the diabetes loading rule?");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(post).toHaveBeenCalledWith("/assistant/chat", { message: "What is the diabetes loading rule?" });
    const sources = await screen.findByRole("list", { name: "Sources" });
    expect(within(sources).getByText("UW manual.docx · p. 3 · v2")).toBeInTheDocument();
    expect(screen.getByText(/<b>bold<\/b>/)).toBeInTheDocument(); // rendered as text, never HTML
  });
});

describe("citations", () => {
  it("keeps one entry per document version and page", () => {
    const base = { documentId: "d-1", documentName: "Wording", documentType: "POLICY_WORDING" as const, planCode: null, chunkId: "c" };
    const out = uniqueCitations([{ ...base, page: 4, version: 1 }, { ...base, page: 4, version: 1 }, { ...base, page: 4, version: 2 }]);
    expect(out.map(citationLabel)).toEqual(["Wording · p. 4 · v1", "Wording · p. 4 · v2"]);
    expect(citationLabel({ name: "Old", page: 1 })).toBe("Old · p. 1");
  });
});
