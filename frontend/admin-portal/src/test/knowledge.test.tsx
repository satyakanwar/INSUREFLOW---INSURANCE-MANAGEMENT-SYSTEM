import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AxiosError, AxiosHeaders } from "axios";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Shell } from "../components/layout/Shell";
import { ToastProvider } from "../components/ui/toast";
import { api } from "../lib/api";
import { can } from "../lib/permissions";
import type { KnowledgeDocument, Page } from "../lib/types";
import { KnowledgeBasePage, pdfFileError } from "../pages/knowledge";

const auth = vi.hoisted(() => ({ roles: ["ADMIN"] as string[] }));
vi.mock("../lib/auth", () => ({
  useAuth: () => ({ user: { fullName: "Test User", roles: auth.roles }, logout: vi.fn(), mfaSetupRequired: false }),
}));

function doc(overrides: Partial<KnowledgeDocument>): KnowledgeDocument {
  return {
    id: "d-1", title: "Gold Policy Wording", filename: "gold.pdf", documentType: "POLICY_WORDING", audience: "CUSTOMER", planCode: "GOLD",
    version: 1, status: "INDEXED", errorMessage: null, sizeBytes: 2048, sha256: "ab".repeat(32), pageCount: 12, chunkCount: 40,
    embeddingModel: "text-embedding-3-small", uploadedBy: "u-1", createdAt: "2026-11-01T10:00:00Z", updatedAt: "2026-11-01T10:05:00Z",
    indexedAt: "2026-11-01T10:05:00Z", ...overrides,
  };
}

function wrap(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter><ToastProvider>{ui}</ToastProvider></MemoryRouter></QueryClientProvider>);
}

function mockList(items: KnowledgeDocument[]) {
  const page: Page<KnowledgeDocument> = { items, total: items.length, page: 1, pageSize: 20 };
  return vi.spyOn(api, "get").mockImplementation(async (url: string) => {
    if (url === "/assistant/documents") return { data: page };
    const found = items.find((d) => url === `/assistant/documents/${d.id}`);
    if (found) return { data: found };
    throw new Error(`unexpected GET ${url}`);
  });
}

function pdf(name = "brochure.pdf", size?: number): File {
  const f = new File(["%PDF-1.7 test"], name, { type: "application/pdf" });
  if (size !== undefined) Object.defineProperty(f, "size", { value: size });
  return f;
}

afterEach(() => { vi.restoreAllMocks(); auth.roles = ["ADMIN"]; });

describe("knowledge:manage permission", () => {
  it("is granted to ADMIN and SUPER_ADMIN only", () => {
    expect(can(["ADMIN"], "knowledge:manage")).toBe(true);
    expect(can(["SUPER_ADMIN"], "knowledge:manage")).toBe(true);
    expect(can(["UNDERWRITER"], "knowledge:manage")).toBe(false);
    expect(can(["CLAIMS_OFFICER"], "knowledge:manage")).toBe(false);
    expect(can(["CUSTOMER"], "knowledge:manage")).toBe(false);
  });

  it("hides the nav entry without the permission", () => {
    auth.roles = ["UNDERWRITER"];
    wrap(<Shell />);
    expect(screen.queryByRole("link", { name: /AI Knowledge Base/ })).not.toBeInTheDocument();
  });

  it("shows the nav entry to admins", () => {
    wrap(<Shell />);
    expect(screen.getAllByRole("link", { name: /AI Knowledge Base/ })[0]).toHaveAttribute("href", "/knowledge-base");
  });
});

describe("pdfFileError", () => {
  it("checks presence, type and size", () => {
    expect(pdfFileError(undefined)).toBe("Choose a PDF or Word file");
    expect(pdfFileError(new File(["x"], "a.txt", { type: "text/plain" }))).toBe("Only PDF and Word (.docx) files can be uploaded");
    expect(pdfFileError(new File(["x"], "guide.docx", { type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document" }))).toBeNull();
    expect(pdfFileError(pdf("big.pdf", 21 * 1024 * 1024))).toBe("The file must be 20 MB or smaller");
    expect(pdfFileError(pdf())).toBeNull();
  });
});

describe("KnowledgeBasePage", () => {
  it("lists documents with their status badges", async () => {
    mockList([
      doc({ id: "d-1", status: "INDEXED" }),
      doc({ id: "d-2", title: "Claim guide", status: "FAILED", errorMessage: "The PDF has no extractable text." }),
      doc({ id: "d-3", title: "FAQ", status: "PROCESSING", chunkCount: null }),
    ]);
    wrap(<KnowledgeBasePage />);
    const table = await screen.findByRole("table");
    expect(within(table).getByText("Gold Policy Wording")).toBeInTheDocument();
    expect(within(table).getByText("Indexed")).toBeInTheDocument();
    expect(within(table).getByText("Failed")).toBeInTheDocument();
    expect(within(table).getByText("Processing")).toBeInTheDocument();
  });

  it("shows the failure reason prominently in the detail view", async () => {
    mockList([doc({ id: "d-2", title: "Claim guide", status: "FAILED", errorMessage: "The PDF has no extractable text." })]);
    wrap(<KnowledgeBasePage />);
    await userEvent.click(within(await screen.findByRole("table")).getByText("Claim guide"));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("Indexing failed")).toBeInTheDocument();
    expect(within(dialog).getByText("The PDF has no extractable text.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Re-index" })).toBeEnabled();
  });

  it("validates the upload form before calling the API", async () => {
    mockList([]);
    const post = vi.spyOn(api, "post");
    wrap(<KnowledgeBasePage />);
    await userEvent.click(screen.getByRole("button", { name: "Upload" }));
    expect(await screen.findByText("Choose a PDF or Word file")).toBeInTheDocument();

    await userEvent.upload(screen.getByLabelText(/^File/), pdf("huge.pdf", 25 * 1024 * 1024));
    await userEvent.click(screen.getByRole("button", { name: "Upload" }));
    expect(await screen.findByText("The file must be 20 MB or smaller")).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });

  it("uploads a PDF as multipart with the chosen metadata", async () => {
    mockList([]);
    const post = vi.spyOn(api, "post").mockResolvedValueOnce({ data: doc({ status: "PENDING" }) });
    wrap(<KnowledgeBasePage />);
    const form = within(screen.getByRole("form", { name: "Upload a document" }));
    await userEvent.upload(form.getByLabelText(/^File/), pdf());
    await userEvent.selectOptions(form.getByLabelText(/Audience/), "STAFF");
    await userEvent.type(form.getByLabelText("Plan code"), "GOLD");
    await userEvent.click(screen.getByRole("button", { name: "Upload" }));
    expect(post).toHaveBeenCalledTimes(1);
    const [url, body] = post.mock.calls[0] as [string, FormData];
    expect(url).toBe("/assistant/documents");
    expect(body.get("audience")).toBe("STAFF");
    expect(body.get("documentType")).toBe("POLICY_WORDING");
    expect(body.get("planCode")).toBe("GOLD");
    expect(body.has("title")).toBe(false);
    expect((body.get("file") as File).name).toBe("brochure.pdf");
  });

  it("explains a duplicate upload and links to the existing document", async () => {
    mockList([]);
    vi.spyOn(api, "post").mockRejectedValueOnce(new AxiosError("Conflict", "ERR", undefined, undefined, {
      status: 409, statusText: "", headers: {}, config: { headers: new AxiosHeaders() },
      data: { error: { code: "DUPLICATE_DOCUMENT", message: "Duplicate", details: { documentId: "d-9" } } },
    }));
    wrap(<KnowledgeBasePage />);
    await userEvent.upload(screen.getByLabelText(/^File/), pdf());
    await userEvent.click(screen.getByRole("button", { name: "Upload" }));
    expect(await screen.findByText("This file is already uploaded.")).toBeInTheDocument();
    expect(screen.getByText("d-9")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open it" })).toBeInTheDocument();
  });
});

describe("role-restricted STAFF documents (BR-KB-13)", () => {
  it("shows role checkboxes only for STAFF documents and sends the ticked roles", async () => {
    mockList([]);
    const post = vi.spyOn(api, "post").mockResolvedValueOnce({ data: doc({ status: "PENDING", audience: "STAFF", allowedRoles: ["UNDERWRITER"] }) });
    wrap(<KnowledgeBasePage />);
    const form = within(screen.getByRole("form", { name: "Upload a document" }));
    expect(form.queryByText("Limit to staff roles (optional)")).not.toBeInTheDocument();
    await userEvent.upload(form.getByLabelText(/^File/), new File(["PK"], "manual.docx", { type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document" }));
    await userEvent.selectOptions(form.getByLabelText(/Audience/), "STAFF");
    await userEvent.click(form.getByLabelText("Underwriter"));
    await userEvent.click(form.getByLabelText("Claims officer"));
    await userEvent.click(screen.getByRole("button", { name: "Upload" }));
    const [, body] = post.mock.calls[0] as [string, FormData];
    expect(body.get("allowedRoles")).toBe("UNDERWRITER,CLAIMS_OFFICER");
    expect((body.get("file") as File).name).toBe("manual.docx");
  });

  it("does not send roles for customer documents", async () => {
    mockList([]);
    const post = vi.spyOn(api, "post").mockResolvedValueOnce({ data: doc({ status: "PENDING" }) });
    wrap(<KnowledgeBasePage />);
    await userEvent.upload(screen.getByLabelText(/^File/), pdf());
    await userEvent.click(screen.getByRole("button", { name: "Upload" }));
    const [, body] = post.mock.calls[0] as [string, FormData];
    expect(body.has("allowedRoles")).toBe(false);
  });

  it("shows the restriction and format in the detail view", async () => {
    mockList([doc({ id: "d-5", title: "UW manual", audience: "STAFF", allowedRoles: ["UNDERWRITER"], contentType: "application/vnd.openxmlformats-officedocument.wordprocessingml.document" })]);
    wrap(<KnowledgeBasePage />);
    await userEvent.click(within(await screen.findByRole("table")).getByText("UW manual"));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("Underwriter")).toBeInTheDocument();
    expect(within(dialog).getByText("Word (.docx)")).toBeInTheDocument();
  });

  it("re-indexes every document after confirmation", async () => {
    mockList([]);
    const post = vi.spyOn(api, "post").mockResolvedValueOnce({ data: { queued: 3 } });
    wrap(<KnowledgeBasePage />);
    await userEvent.click(screen.getByRole("button", { name: "Re-index all" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Re-index all" }));
    expect(post).toHaveBeenCalledWith("/assistant/documents/reindex-all");
    expect(await screen.findByText("Re-indexing 3 document(s)")).toBeInTheDocument();
  });
});

describe("AI Knowledge Assistant nav entry", () => {
  it("is shown to every staff role", () => {
    auth.roles = ["UNDERWRITER"];
    wrap(<Shell />);
    expect(screen.getAllByRole("link", { name: /AI Knowledge Assistant/ })[0]).toHaveAttribute("href", "/assistant");
  });
});
