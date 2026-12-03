import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { z } from "zod";

import { ConfirmDialog } from "../components/ui/overlay";
import { Button, EmptyState, ErrorState, PageHeader, Spinner } from "../components/ui/ui";
import { useToast } from "../components/ui/toast";
import { api, errorMessage, toApiError } from "../lib/api";
import { timeAgo } from "../lib/format";
import type { ChatRequest, ChatResponse, ChatSource, ConversationDetail, ConversationMessage, ConversationSummary, Page } from "../lib/types";

// AI Knowledge Assistant for staff (RAG_IMPLEMENTATION.md, "API contract"; same API as the client portal's assistant).
// The server decides what each signed-in user may retrieve: STAFF/ALL documents, limited by allowed staff roles (BR-KB-13).
const MAX_MESSAGE = 2000;
const messageSchema = z.string().trim().min(2, "Type at least 2 characters").max(MAX_MESSAGE, `Keep your question under ${MAX_MESSAGE} characters`);
export const EXAMPLE_QUESTIONS = [
  "What does the underwriting guideline say about pre-existing diseases?",
  "Which documents must a reimbursement claim include?",
  "What are the room rent limits in the policy wording?",
  "What is the KYC verification procedure?",
];
const DEFAULT_DISCLAIMER =
  "Answers are generated automatically from InsureFlow documents and may be incomplete. They are not advice, do not approve claims or cover, and plans and premiums are illustrative, not insurer-approved.";

const LIST_KEY = ["staff-assistant", "conversations"];
const detailKey = (id: string) => ["staff-assistant", "conversation", id];

/** One entry per document version + page, in the order the sources were returned. */
export function uniqueCitations(sources: ChatSource[]): { key: string; name: string; page: number; version?: number }[] {
  const seen = new Set<string>();
  const out: { key: string; name: string; page: number; version?: number }[] = [];
  for (const s of sources) {
    const key = `${s.documentId}#${s.version ?? ""}#${s.page}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ key, name: s.documentName, page: s.page, version: s.version });
  }
  return out;
}

/** "Gold Policy Wording · p. 4 · v2" (the version is shown when the server sent it). */
export function citationLabel(c: { name: string; page: number; version?: number }): string {
  return `${c.name} · p. ${c.page}${c.version ? ` · v${c.version}` : ""}`;
}

function chatErrorMessage(e: unknown): string {
  const err = toApiError(e);
  if (err.status === 429) {
    const retry = axios.isAxiosError(e) ? Number(e.response?.headers?.["retry-after"]) : NaN;
    const wait = Number.isFinite(retry) && retry > 0 ? ` (about ${Math.ceil(retry)} s)` : "";
    return `You're sending messages too quickly. Please wait a moment${wait} and try again.`;
  }
  return errorMessage(e);
}

function MessageBubble({ m }: { m: ConversationMessage }) {
  const user = m.role === "user";
  const citations = user ? [] : uniqueCitations(m.sources);
  return (
    <div className={user ? "flex justify-end" : "flex justify-start"}>
      <div className={`max-w-[90%] rounded-2xl px-4 py-2.5 text-sm sm:max-w-[80%] ${user ? "bg-brand-700 text-white" : "bg-slate-100 text-slate-900"}`}>
        {/* Plain text only: never render answer text as HTML. */}
        <p className="whitespace-pre-wrap break-words">{m.content}</p>
        {!user && m.grounded === false && (
          <p className="mt-2 text-xs italic text-slate-500">No matching document found</p>
        )}
        {citations.length > 0 && (
          <div className="mt-2 border-t border-slate-200 pt-2">
            <p className="text-[11px] font-medium uppercase tracking-wide text-slate-500">Sources</p>
            <ul className="mt-1 space-y-0.5" aria-label="Sources">
              {citations.map((c) => (
                <li key={c.key} className="text-xs text-slate-700">{citationLabel(c)}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}

export function KnowledgeAssistantPage() {
  const qc = useQueryClient();
  const toast = useToast();
  const [activeId, setActiveId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [pendingText, setPendingText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [disclaimer, setDisclaimer] = useState(DEFAULT_DISCLAIMER);
  const [confirmDelete, setConfirmDelete] = useState<ConversationSummary | null>(null);
  const [showList, setShowList] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);

  const conversations = useQuery({
    queryKey: LIST_KEY,
    queryFn: async () => (await api.get<Page<ConversationSummary>>("/assistant/conversations", { params: { page: 1, pageSize: 50 } })).data,
  });
  const detail = useQuery({
    queryKey: detailKey(activeId ?? ""),
    queryFn: async () => (await api.get<ConversationDetail>(`/assistant/conversations/${activeId}`)).data,
    enabled: Boolean(activeId),
    staleTime: 60_000, // the cache is updated locally after each reply; avoid an immediate refetch that would race it
  });

  const send = useMutation({
    mutationFn: async (body: ChatRequest) => (await api.post<ChatResponse>("/assistant/chat", body)).data,
    onSuccess: (res, body) => {
      const now = new Date().toISOString();
      const userMsg: ConversationMessage = { id: `local-${res.messageId}`, role: "user", content: body.message, sources: [], grounded: null, createdAt: now };
      const botMsg: ConversationMessage = { id: res.messageId, role: "assistant", content: res.answer, sources: res.sources, grounded: res.grounded, createdAt: now };
      qc.setQueryData<ConversationDetail>(detailKey(res.conversationId), (old) => ({
        id: res.conversationId,
        title: old?.title ?? body.message.slice(0, 80),
        createdAt: old?.createdAt ?? now,
        updatedAt: now,
        messages: [...(old?.messages ?? []), userMsg, botMsg],
      }));
      if (res.disclaimer) setDisclaimer(res.disclaimer);
      setActiveId(res.conversationId);
      setPendingText(null);
      void qc.invalidateQueries({ queryKey: LIST_KEY });
    },
    onError: (e, body) => {
      setPendingText(null);
      setInput(body.message); // keep the text so the user can retry
      setError(chatErrorMessage(e));
    },
  });

  const remove = useMutation({
    mutationFn: async (id: string) => { await api.delete(`/assistant/conversations/${id}`); return id; },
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

  function submit(text: string) {
    if (send.isPending) return;
    const parsed = messageSchema.safeParse(text);
    if (!parsed.success) {
      setError(parsed.error.issues[0]?.message ?? "Enter a question");
      return;
    }
    setError(null);
    setInput("");
    setPendingText(parsed.data);
    send.mutate({ message: parsed.data, ...(activeId ? { conversationId: activeId } : {}) });
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    submit(input);
  }

  function startNew() {
    setActiveId(null);
    setError(null);
    setInput("");
    setShowList(false);
  }

  const items = conversations.data?.items ?? [];
  const sidebar = (
    <aside className={`${showList ? "block" : "hidden"} md:block`} aria-label="Conversations">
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
            <li key={c.id} className={`group flex items-center gap-1 rounded-lg ${c.id === activeId ? "bg-brand-50 ring-1 ring-brand-200" : "hover:bg-slate-100"}`}>
              <button type="button" onClick={() => { setActiveId(c.id); setError(null); setShowList(false); }} disabled={send.isPending}
                aria-current={c.id === activeId ? "true" : undefined}
                className="min-w-0 flex-1 px-3 py-2 text-left disabled:cursor-not-allowed">
                <span className="block truncate text-sm font-medium text-slate-900">{c.title || "Untitled conversation"}</span>
                <span className="block text-xs text-slate-500">{c.messageCount} messages · {timeAgo(c.updatedAt)}</span>
              </button>
              <button type="button" onClick={() => setConfirmDelete(c)} aria-label={`Delete conversation ${c.title}`}
                className="mr-1 rounded-md p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-700">
                <svg aria-hidden="true" viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round">
                  <path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" />
                </svg>
              </button>
            </li>
          ))}
        </ul>
      )}
    </aside>
  );

  return (
    <>
      <PageHeader title="AI Knowledge Assistant" subtitle="Ask about policy wordings, underwriting guidelines, claim procedures and internal manuals. Answers cite document, page and version."
        actions={<Button variant="secondary" className="md:hidden" aria-expanded={showList} onClick={() => setShowList((s) => !s)}>
          {showList ? "Hide conversations" : "Conversations"}</Button>} />
      <div className="grid gap-4 md:grid-cols-[16rem_1fr]">
        {sidebar}
        <section aria-label="Chat" className="flex h-[calc(100dvh-17rem)] min-h-[26rem] flex-col overflow-hidden rounded-xl bg-white shadow-sm ring-1 ring-slate-200">
          <div ref={listRef} className="flex-1 space-y-3 overflow-y-auto p-4" aria-live="polite">
            {activeId && detail.isLoading ? (
              <div className="flex justify-center py-10 text-slate-500"><Spinner /></div>
            ) : activeId && detail.isError ? (
              <ErrorState message={errorMessage(detail.error)} onRetry={() => void detail.refetch()} />
            ) : messages.length === 0 && !pendingText ? (
              <EmptyState title="Ask the InsureFlow knowledge assistant"
                description="Answers come only from knowledge-base documents you are allowed to see. It cannot see customer records or make decisions. Try one of these:"
                action={<div className="flex flex-wrap justify-center gap-2">
                  {EXAMPLE_QUESTIONS.map((q) => (
                    <button key={q} type="button" onClick={() => submit(q)} disabled={send.isPending}
                      className="rounded-full border border-brand-200 bg-brand-50 px-3 py-1.5 text-left text-xs text-brand-800 hover:bg-brand-100 disabled:opacity-50">
                      {q}
                    </button>
                  ))}
                </div>} />
            ) : (
              messages.map((m) => <MessageBubble key={m.id} m={m} />)
            )}
            {pendingText && (
              <>
                <MessageBubble m={{ id: "pending", role: "user", content: pendingText, sources: [], grounded: null, createdAt: "" }} />
                <div className="flex justify-start">
                  <div role="status" className="flex items-center gap-2 rounded-2xl bg-slate-100 px-4 py-2.5 text-sm text-slate-500"><Spinner small /> Searching documents...</div>
                </div>
              </>
            )}
          </div>

          <form onSubmit={onSubmit} className="border-t border-slate-200 p-3">
            {error && <p role="alert" className="mb-2 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 ring-1 ring-red-200">{error}</p>}
            <label htmlFor="chat-input" className="sr-only">Your question</label>
            <div className="flex items-end gap-2">
              <textarea id="chat-input" rows={2} maxLength={MAX_MESSAGE} value={input} disabled={send.isPending}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    submit(input);
                  }
                }}
                placeholder="Ask about guidelines, procedures, cover, exclusions..."
                className="min-h-10 flex-1 resize-none rounded-lg border-0 px-3 py-2 text-sm ring-1 ring-inset ring-slate-300 placeholder:text-slate-400 focus:ring-2 focus:ring-brand-600 disabled:bg-slate-50" />
              <Button type="submit" loading={send.isPending} disabled={input.trim().length < 2}>Send</Button>
            </div>
            <p className="mt-1.5 text-xs text-slate-500">Don't paste customer names, health details or ID numbers. Enter to send, Shift+Enter for a new line.</p>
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
