import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import { Fragment, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { z } from "zod";

import { DocumentUploader } from "../components/documents";
import { ConfirmDialog } from "../components/ui/overlay";
import { useToast } from "../components/ui/toast";
import { Badge, Button, EmptyState, ErrorState, PageHeader, Spinner } from "../components/ui/ui";
import { api, errorMessage, toApiError } from "../lib/api";
import { date, inr, timeAgo } from "../lib/format";
import type {
  AiAgent, AiChatRequest, AiChatResponse, AiConversationDetail, AiConversationSummary, AiData, AiMessage, AiPlanComparisonRow, AiSource,
  CustomerVerification, DocumentInfo, Page,
} from "../lib/types";

// Multi-agent AI assistant (ADR-021): the Supervisor sends each message to the agents it needs (knowledge-base answers,
// checks of the customer's own documents). Customers never see internal analysis, review flags or other customers' data.
const MAX_MESSAGE = 2000;
const messageSchema = z.string().trim().min(2, "Type at least 2 characters").max(MAX_MESSAGE, `Keep your message under ${MAX_MESSAGE} characters`);
export const AI_EXAMPLES = [
  "What does my health insurance cover?",
  "What documents do I need to file a hospitalisation claim?",
  "Compare Family Shield Floater and Individual Health Secure",
  "Please check my uploaded hospital bill",
];
const DEFAULT_DISCLAIMER =
  "AI answers are based on InsureFlow documents and the plan catalogue and may be incomplete. They are not advice and do not change any policy, claim or application; decisions are always made by InsureFlow staff.";
const AGENT_LABEL: Record<AiAgent, string> = {
  supervisor: "Supervisor",
  customer_support: "Support",
  document_verification: "Document check",
  claims_analysis: "Claim analysis",
};
const STATUS: Record<CustomerVerification["documentStatus"], { text: string; tone: "green" | "amber" | "red" }> = {
  looks_complete: { text: "Looks complete", tone: "green" },
  under_review: { text: "Needs a closer look", tone: "amber" },
  unreadable: { text: "Could not be read", tone: "red" },
};

// Uploading here stores the file in the customer's documents (like any upload) and attaches it to the next message.
const UPLOAD_CATEGORIES = [
  { value: "MEDICAL", label: "Medical report" },
  { value: "CLAIM", label: "Hospital bill / claim document" },
  { value: "KYC", label: "ID proof (KYC)" },
];

const LIST_KEY = ["ai", "conversations"];
const detailKey = (id: string) => ["ai", "conversation", id];

/** Renders **bold** segments as <strong>; everything else stays plain text (never HTML). */
export function RichText({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*\n]{1,80}\*\*)/g);
  return (
    <p className="whitespace-pre-wrap break-words">
      {parts.map((p, i) => (p.startsWith("**") && p.endsWith("**") && p.length > 4 ? <strong key={i}>{p.slice(2, -2)}</strong> : <Fragment key={i}>{p}</Fragment>))}
    </p>
  );
}

/** "Policy wording.pdf · p. 4" for knowledge-base pages, "Plan catalogue: Gold" for catalogue rows; duplicates removed. */
export function sourceLabels(sources: AiSource[]): string[] {
  const out: string[] = [];
  for (const s of sources) {
    const text = s.kind === "document" && s.page ? `${s.title} · p. ${s.page}` : s.title;
    if (!out.includes(text)) out.push(text);
  }
  return out;
}

function chatErrorMessage(e: unknown): string {
  const err = toApiError(e);
  if (err.status === 429) {
    const retry = axios.isAxiosError(e) ? Number(e.response?.headers?.["retry-after"]) : NaN;
    const wait = Number.isFinite(retry) && retry > 0 ? ` (about ${Math.ceil(retry)} s)` : "";
    return `You're sending messages too quickly. Please wait a moment${wait} and try again.`;
  }
  if (err.status === 404) return "That document or conversation could not be found in your account.";
  return errorMessage(e);
}

function VerificationCard({ v }: { v: CustomerVerification }) {
  const s = STATUS[v.documentStatus];
  return (
    <div className="mt-2 rounded-lg bg-white p-3 ring-1 ring-slate-200" aria-label="Document check">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium text-slate-900">{v.fileName ?? "Your document"}</span>
        <Badge tone={s.tone}>{s.text}</Badge>
        {v.documentTypeLabel && <span className="text-xs text-slate-500">{v.documentTypeLabel}</span>}
      </div>
      {v.missingFields.length > 0 && (
        <p className="mt-2 text-xs text-slate-700"><span className="font-medium">Details we couldn't find:</span> {v.missingFields.map((f) => f.replace(/_/g, " ")).join(", ")}</p>
      )}
      {v.problems.length > 0 && (
        <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-slate-700" aria-label="Problems">
          {v.problems.map((p) => <li key={p}>{p}</li>)}
        </ul>
      )}
      {v.missingDocuments.length > 0 && (
        <div className="mt-2 text-xs text-slate-700">
          <p className="font-medium">Still needed for this claim:</p>
          <ul className="list-disc pl-5" aria-label="Missing documents">{v.missingDocuments.map((d) => <li key={d.key}>{d.label}</li>)}</ul>
        </div>
      )}
      <p className="mt-2 text-[11px] text-slate-500">Checked {timeAgo(v.checkedAt)}. Our team still reviews every document.</p>
    </div>
  );
}

function ComparisonTable({ rows }: { rows: AiPlanComparisonRow[] }) {
  const lines: [string, (r: AiPlanComparisonRow) => ReactNode][] = [
    ["Type", (r) => r.planType?.replace(/_/g, " ").toLowerCase() ?? "-"],
    ["Sum insured", (r) => (r.sumInsuredOptions ?? []).map((v) => inr(v, true)).join(", ") || "-"],
    ["Entry age", (r) => (r.minEntryAge != null ? `${r.minEntryAge}–${r.maxEntryAge}` : "-")],
    ["Members", (r) => r.maxMembers ?? "-"],
    ["Premium from", (r) => (r.startingPremiumHint ? inr(r.startingPremiumHint, true) : "-")],
    ["Covers", (r) => r.coverage.join(", ") || "-"],
    ["Exclusions", (r) => r.exclusions.join(", ") || "None listed"],
    ["Waiting periods", (r) => r.waitingPeriods.map((w) => `${w.condition}: ${w.months} mo`).join(", ") || "None listed"],
  ];
  return (
    <div className="mt-2 overflow-x-auto rounded-lg bg-white ring-1 ring-slate-200">
      <table className="min-w-full text-left text-xs" aria-label="Plan comparison">
        <thead><tr className="bg-slate-50"><th className="p-2" />{rows.map((r) => <th key={r.code} className="p-2 font-semibold">{r.name}</th>)}</tr></thead>
        <tbody>
          {lines.map(([name, get]) => (
            <tr key={name} className="border-t border-slate-100"><th className="p-2 font-medium text-slate-600">{name}</th>{rows.map((r) => <td key={r.code} className="p-2 align-top">{get(r)}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function AssistantBubble({ m, onPick, busy }: { m: AiMessage; onPick: (documentId: string, name: string) => void; busy: boolean }) {
  const d: AiData = m.data ?? {};
  const labels = sourceLabels(m.sources);
  const route = d.route ?? [];
  return (
    <div className="flex justify-start">
      <div className="max-w-[95%] rounded-2xl bg-slate-100 px-4 py-2.5 text-sm text-slate-900 sm:max-w-[85%]">
        <RichText text={m.content} />
        {d.verification && <VerificationCard v={d.verification} />}
        {d.planComparison && d.planComparison.length > 0 && <ComparisonTable rows={d.planComparison} />}
        {d.documentChoices && d.documentChoices.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-2" aria-label="Choose a document">
            {d.documentChoices.map((c) => (
              <button key={c.documentId} type="button" disabled={busy} onClick={() => onPick(c.documentId, c.fileName ?? "document")}
                className="rounded-full border border-brand-200 bg-white px-3 py-1 text-xs text-brand-800 hover:bg-brand-50 disabled:opacity-50">
                Check {c.fileName ?? "document"}{c.uploadedAt ? ` (${date(c.uploadedAt)})` : ""}
              </button>
            ))}
          </div>
        )}
        {m.verified === false && !d.documentChoices && <p className="mt-2 text-xs italic text-slate-500">Not verified in InsureFlow documents</p>}
        {labels.length > 0 && (
          <div className="mt-2 border-t border-slate-200 pt-2">
            <p className="text-[11px] font-medium uppercase tracking-wide text-slate-500">Sources</p>
            <ul className="mt-1 space-y-0.5" aria-label="Sources">{labels.map((l) => <li key={l} className="text-xs text-slate-700">{l}</li>)}</ul>
          </div>
        )}
        {route.length > 0 && (
          <p className="mt-2 text-[11px] text-slate-500" aria-label="Handled by">Handled by: {route.map((a) => AGENT_LABEL[a] ?? a).join(" → ")}</p>
        )}
      </div>
    </div>
  );
}

function UserBubble({ text }: { text: string }) {
  return (
    <div className="flex justify-end">
      <div className="max-w-[90%] rounded-2xl bg-brand-700 px-4 py-2.5 text-sm text-white sm:max-w-[80%]"><p className="whitespace-pre-wrap break-words">{text}</p></div>
    </div>
  );
}

export function AiAssistantPage() {
  const qc = useQueryClient();
  const toast = useToast();
  const [activeId, setActiveId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [attached, setAttached] = useState<{ id: string; name: string } | null>(null);
  const [showPicker, setShowPicker] = useState(false);
  const [uploadCategory, setUploadCategory] = useState("MEDICAL");
  const [pendingText, setPendingText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [disclaimer, setDisclaimer] = useState(DEFAULT_DISCLAIMER);
  const [confirmDelete, setConfirmDelete] = useState<AiConversationSummary | null>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const conversations = useQuery({
    queryKey: LIST_KEY,
    queryFn: async () => (await api.get<Page<AiConversationSummary>>("/ai/conversations", { params: { page: 1, pageSize: 50 } })).data,
  });
  const detail = useQuery({
    queryKey: detailKey(activeId ?? ""),
    queryFn: async () => (await api.get<AiConversationDetail>(`/ai/conversations/${activeId}`)).data,
    enabled: Boolean(activeId),
    staleTime: 60_000,
  });
  const myDocuments = useQuery({
    queryKey: ["ai", "my-documents"],
    queryFn: async () => (await api.get<Page<DocumentInfo>>("/documents", { params: { pageSize: 20 } })).data.items,
    enabled: showPicker,
  });

  const send = useMutation({
    // The agents may read several documents; allow more time than ordinary API calls.
    mutationFn: async (body: AiChatRequest) => (await api.post<AiChatResponse>("/ai/chat", body, { timeout: 120_000 })).data,
    onSuccess: (res, body) => {
      const now = new Date().toISOString();
      const userMsg: AiMessage = { id: `local-${res.messageId}`, role: "user", content: body.message, agent: null, verified: null, sources: [], data: {}, createdAt: now };
      const botMsg: AiMessage = { id: res.messageId, role: "assistant", content: res.answer, agent: res.agent, verified: res.verified, sources: res.sources, data: res.data, createdAt: now };
      qc.setQueryData<AiConversationDetail>(detailKey(res.conversationId), (old) => ({
        id: res.conversationId,
        title: old?.title ?? body.message.slice(0, 80),
        createdAt: old?.createdAt ?? now,
        updatedAt: now,
        messages: [...(old?.messages ?? []), userMsg, botMsg],
      }));
      if (res.disclaimer) setDisclaimer(res.disclaimer);
      setActiveId(res.conversationId);
      setPendingText(null);
      setAttached(null);
      void qc.invalidateQueries({ queryKey: LIST_KEY });
    },
    onError: (e, body) => {
      setPendingText(null);
      setInput(body.message);
      setError(chatErrorMessage(e));
    },
  });

  const remove = useMutation({
    mutationFn: async (id: string) => { await api.delete(`/ai/conversations/${id}`); return id; },
    onSuccess: (id) => {
      if (id === activeId) setActiveId(null);
      qc.removeQueries({ queryKey: detailKey(id) });
      void qc.invalidateQueries({ queryKey: LIST_KEY });
      setConfirmDelete(null);
      toast("Conversation deleted");
    },
    onError: (e) => toast(errorMessage(e), "error"),
  });

  const messages = activeId ? detail.data?.messages ?? [] : [];
  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages.length, pendingText]);

  function submit(text: string, documentId?: string) {
    if (send.isPending) return;
    const parsed = messageSchema.safeParse(text);
    if (!parsed.success) {
      setError(parsed.error.issues[0]?.message ?? "Enter a message");
      return;
    }
    setError(null);
    setInput("");
    setPendingText(parsed.data);
    const doc = documentId ?? attached?.id;
    send.mutate({ message: parsed.data, ...(activeId ? { conversationId: activeId } : {}), ...(doc ? { documentId: doc } : {}) });
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    submit(input);
  }

  function startNew() {
    setActiveId(null);
    setError(null);
    setInput("");
    setAttached(null);
  }

  const items = conversations.data?.items ?? [];
  return (
    <>
      <PageHeader title="AI Assistant"
        subtitle="Ask about plans, cover and claims, or have one of your uploaded documents checked. Answers show where they come from." />
      <div className="grid gap-4 md:grid-cols-[16rem_1fr]">
        <aside aria-label="Conversations" className="hidden md:block">
          <Button className="mb-3 w-full" onClick={startNew} disabled={send.isPending}>New chat</Button>
          {conversations.isLoading ? (
            <div className="flex justify-center py-6 text-slate-500"><Spinner /></div>
          ) : conversations.isError ? (
            <ErrorState message={errorMessage(conversations.error)} onRetry={() => void conversations.refetch()} />
          ) : items.length === 0 ? (
            <p className="rounded-lg border border-dashed border-slate-300 px-3 py-6 text-center text-sm text-slate-500">No conversations yet.</p>
          ) : (
            <ul className="space-y-1">
              {items.map((c) => (
                <li key={c.id} className={`flex items-center gap-1 rounded-lg ${c.id === activeId ? "bg-brand-50 ring-1 ring-brand-200" : "hover:bg-slate-100"}`}>
                  <button type="button" onClick={() => { setActiveId(c.id); setError(null); }} disabled={send.isPending}
                    aria-current={c.id === activeId ? "true" : undefined} className="min-w-0 flex-1 px-3 py-2 text-left">
                    <span className="block truncate text-sm font-medium text-slate-900">{c.title}</span>
                    <span className="block text-xs text-slate-500">{timeAgo(c.updatedAt)}</span>
                  </button>
                  <button type="button" onClick={() => setConfirmDelete(c)} aria-label={`Delete conversation ${c.title}`}
                    className="mr-1 rounded-md p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-700">✕</button>
                </li>
              ))}
            </ul>
          )}
        </aside>

        <section aria-label="Chat" className="flex h-[calc(100dvh-17rem)] min-h-[26rem] flex-col overflow-hidden rounded-xl bg-white shadow-sm ring-1 ring-slate-200">
          <div ref={listRef} className="flex-1 space-y-3 overflow-y-auto p-4" aria-live="polite">
            {activeId && detail.isLoading ? (
              <div className="flex justify-center py-10 text-slate-500"><Spinner /></div>
            ) : activeId && detail.isError ? (
              <ErrorState message={errorMessage(detail.error)} onRetry={() => void detail.refetch()} />
            ) : messages.length === 0 && !pendingText ? (
              <EmptyState title="How can I help?" description="Try one of these:"
                action={<div className="flex flex-wrap justify-center gap-2">
                  {AI_EXAMPLES.map((q) => (
                    <button key={q} type="button" onClick={() => submit(q)} disabled={send.isPending}
                      className="rounded-full border border-brand-200 bg-brand-50 px-3 py-1.5 text-left text-xs text-brand-800 hover:bg-brand-100 disabled:opacity-50">{q}</button>
                  ))}
                </div>} />
            ) : (
              messages.map((m) => (m.role === "user"
                ? <UserBubble key={m.id} text={m.content} />
                : <AssistantBubble key={m.id} m={m} busy={send.isPending} onPick={(id, name) => submit(`Please check ${name}`, id)} />))
            )}
            {pendingText && (
              <>
                <UserBubble text={pendingText} />
                <div className="flex justify-start">
                  <div role="status" className="flex items-center gap-2 rounded-2xl bg-slate-100 px-4 py-2.5 text-sm text-slate-500"><Spinner small /> Working on it...</div>
                </div>
              </>
            )}
          </div>

          <form onSubmit={onSubmit} className="border-t border-slate-200 p-3">
            {error && <p role="alert" className="mb-2 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 ring-1 ring-red-200">{error}</p>}
            {attached && (
              <p className="mb-2 flex items-center gap-2 text-xs text-slate-700">
                <Badge tone="blue">Document: {attached.name}</Badge>
                <button type="button" onClick={() => setAttached(null)} className="text-slate-500 underline">remove</button>
              </p>
            )}
            {showPicker && (
              <div className="mb-2 rounded-lg bg-slate-50 p-2 ring-1 ring-slate-200" aria-label="Your documents">
                <div className="mb-2 flex flex-wrap items-end gap-2 border-b border-slate-200 pb-2">
                  <label className="text-xs text-slate-700">
                    <span className="mb-0.5 block font-medium">Upload a new file as</span>
                    <select value={uploadCategory} onChange={(e) => setUploadCategory(e.target.value)} aria-label="Document type"
                      className="rounded-md border-0 py-1 pl-2 pr-7 text-xs ring-1 ring-inset ring-slate-300">
                      {UPLOAD_CATEGORIES.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
                    </select>
                  </label>
                  <DocumentUploader category={uploadCategory} label="Upload and check"
                    onUploaded={(d) => {
                      setAttached({ id: d.id, name: d.originalFilename });
                      setShowPicker(false);
                      void qc.invalidateQueries({ queryKey: ["ai", "my-documents"] });
                    }} />
                </div>
                <p className="mb-1 text-xs font-medium text-slate-700">Or choose one you uploaded before</p>
                {myDocuments.isLoading ? <Spinner small /> : (myDocuments.data ?? []).length === 0 ? (
                  <p className="text-xs text-slate-500">You haven't uploaded any documents yet.</p>
                ) : (
                  <ul className="max-h-36 space-y-1 overflow-y-auto">
                    {(myDocuments.data ?? []).map((d) => (
                      <li key={d.id}>
                        <button type="button" className="w-full rounded px-2 py-1 text-left text-xs hover:bg-white"
                          onClick={() => { setAttached({ id: d.id, name: d.originalFilename }); setShowPicker(false); }}>
                          {d.originalFilename} <span className="text-slate-500">· {d.category} · {date(d.createdAt)}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
            <label htmlFor="ai-input" className="sr-only">Your message</label>
            <div className="flex items-end gap-2">
              <Button variant="secondary" onClick={() => setShowPicker((s) => !s)} aria-expanded={showPicker} disabled={send.isPending}>Check a document</Button>
              <textarea id="ai-input" rows={2} maxLength={MAX_MESSAGE} value={input} disabled={send.isPending}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(input); } }}
                placeholder={attached ? "e.g. Is this bill complete?" : "Ask about cover, exclusions, claims..."}
                className="min-h-10 flex-1 resize-none rounded-lg border-0 px-3 py-2 text-sm ring-1 ring-inset ring-slate-300 placeholder:text-slate-400 focus:ring-2 focus:ring-brand-600 disabled:bg-slate-50" />
              <Button type="submit" loading={send.isPending} disabled={input.trim().length < 2}>Send</Button>
            </div>
            <p className="mt-1.5 text-xs text-slate-500">Please don't type health or ID details here; attach the document instead. Enter to send, Shift+Enter for a new line.</p>
          </form>
        </section>
      </div>
      <p className="mt-3 text-xs leading-snug text-slate-500">{disclaimer}</p>

      <ConfirmDialog open={Boolean(confirmDelete)} title="Delete conversation" danger confirmLabel="Delete" loading={remove.isPending}
        message={<>Delete <strong>{confirmDelete?.title || "this conversation"}</strong>? This cannot be undone.</>}
        onConfirm={() => confirmDelete && remove.mutate(confirmDelete.id)} onClose={() => setConfirmDelete(null)} />
    </>
  );
}
