import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";

import { api, errorMessage } from "../../lib/api";

/** Response of POST /api/v1/assistant/ask (assistant-service, via the gateway). */
export interface AssistantAnswer {
  answer: string;
  sources: { title: string; url: string | null }[];
  provider: string;
  disclaimer: string;
}

interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  sources?: AssistantAnswer["sources"];
  error?: boolean;
}

const MAX_QUESTION = 500;
const MAX_HISTORY = 6; // BR-AS-02: the service accepts at most 6 prior turns
const SUGGESTIONS = ["How do I file a claim?", "When can I renew my policy?", "Why is my policy pending activation?", "How long is a quote valid?"];

export async function askAssistant(question: string, history: { role: "user" | "assistant"; content: string }[]): Promise<AssistantAnswer> {
  return (await api.post<AssistantAnswer>("/assistant/ask", { question, history })).data;
}

function ChatIcon({ open }: { open: boolean }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round">
      <path d={open ? "M6 6l12 12M18 6L6 18" : "M21 12a8 8 0 01-11.6 7.1L4 20l1-4.6A8 8 0 1121 12zM8.5 12h.01M12 12h.01M15.5 12h.01"} />
    </svg>
  );
}

export function AssistantWidget() {
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [pending, setPending] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (open) inputRef.current?.focus();
  }, [open]);

  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, pending]);

  async function send(text: string) {
    const question = text.trim();
    if (question.length < 2 || pending) return;
    const history = messages.filter((m) => !m.error).slice(-MAX_HISTORY).map(({ role, content }) => ({ role, content }));
    setMessages((m) => [...m, { role: "user", content: question }]);
    setInput("");
    setPending(true);
    try {
      const res = await askAssistant(question, history);
      setMessages((m) => [...m, { role: "assistant", content: res.answer, sources: res.sources }]);
    } catch (e) {
      setMessages((m) => [...m, { role: "assistant", content: errorMessage(e), error: true }]);
    } finally {
      setPending(false);
    }
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void send(input);
  }

  return (
    <div className="fixed bottom-4 right-4 z-50 flex flex-col items-end gap-3 print:hidden">
      {open && (
        <section
          role="dialog"
          aria-label="InsureFlow assistant"
          onKeyDown={(e) => e.key === "Escape" && setOpen(false)}
          className="flex h-[32rem] max-h-[calc(100vh-6rem)] w-[22rem] max-w-[calc(100vw-2rem)] flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        >
          <header className="flex items-center justify-between bg-brand-700 px-4 py-3 text-white">
            <div>
              <h2 className="text-sm font-semibold text-white">InsureFlow assistant</h2>
              <p className="text-xs text-brand-100">Answers from our help articles and plan catalogue</p>
            </div>
            <button type="button" onClick={() => setOpen(false)} className="rounded-lg p-1 hover:bg-brand-800" aria-label="Close assistant">
              <ChatIcon open />
            </button>
          </header>

          <div ref={listRef} className="flex-1 space-y-3 overflow-y-auto px-4 py-3" aria-live="polite">
            {messages.length === 0 && (
              <div className="space-y-3">
                <p className="text-sm text-slate-700">Hi! Ask me about plans, quotes, KYC, payments, renewals or claims.</p>
                <div className="flex flex-wrap gap-2">
                  {SUGGESTIONS.map((s) => (
                    <button key={s} type="button" onClick={() => void send(s)}
                      className="rounded-full border border-brand-200 bg-brand-50 px-3 py-1 text-xs text-brand-800 hover:bg-brand-100">
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {messages.map((m, i) => (
              <div key={i} className={m.role === "user" ? "flex justify-end" : "flex justify-start"}>
                <div className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm ${
                  m.role === "user" ? "bg-brand-600 text-white" : m.error ? "bg-red-50 text-red-800" : "bg-slate-100 text-slate-800"}`}>
                  <p className="whitespace-pre-line">{m.content}</p>
                  {m.sources && m.sources.length > 0 && (
                    <div className="mt-2 border-t border-slate-200 pt-2">
                      <p className="text-[11px] font-medium uppercase tracking-wide text-slate-500">Sources</p>
                      <ul className="mt-1 space-y-0.5">
                        {m.sources.map((s) => (
                          <li key={s.title} className="text-xs">
                            {s.url ? <Link to={s.url} className="text-brand-700 underline hover:text-brand-900">{s.title}</Link> : <span className="text-slate-600">{s.title}</span>}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              </div>
            ))}
            {pending && (
              <div className="flex justify-start">
                <div className="rounded-2xl bg-slate-100 px-3 py-2 text-sm text-slate-500" role="status">Thinking...</div>
              </div>
            )}
          </div>

          <form onSubmit={onSubmit} className="border-t border-slate-200 p-3">
            <label htmlFor="assistant-input" className="sr-only">Your question</label>
            <div className="flex items-end gap-2">
              <textarea
                id="assistant-input"
                ref={inputRef}
                rows={2}
                maxLength={MAX_QUESTION}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    void send(input);
                  }
                }}
                placeholder="Ask a question..."
                className="min-h-10 flex-1 resize-none rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-brand-500 focus:outline-none"
              />
              <button type="submit" disabled={pending || input.trim().length < 2}
                className="rounded-lg bg-brand-600 px-3 py-2 text-sm font-medium text-white hover:bg-brand-700 disabled:cursor-not-allowed disabled:opacity-50">
                Send
              </button>
            </div>
            <p className="mt-2 text-[11px] leading-snug text-slate-500">
              Automated help, not advice. Plans and premiums are illustrative. Please don't share health or personal details here.
            </p>
          </form>
        </section>
      )}
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-label={open ? "Close assistant" : "Open assistant"}
        className="flex h-14 w-14 items-center justify-center rounded-full bg-brand-600 text-white shadow-lg hover:bg-brand-700"
      >
        <ChatIcon open={open} />
      </button>
    </div>
  );
}
