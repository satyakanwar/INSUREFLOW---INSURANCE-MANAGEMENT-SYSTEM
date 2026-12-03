/** AI claim assessment panel (ADR-019). Shows what the AI found and proposes; the officer makes the decision. */
import { useAction } from "../lib/actions";
import { date, dateTime, inr, label } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { AssessmentCheck, ClaimAssessment, ClaimAssessmentView } from "../lib/types";
import { Alert, Badge, Button, Card, Spinner } from "./ui/ui";

const REC_TONE = { APPROVE: "green", PARTIAL: "blue", REJECT: "red", NEED_INFO: "violet" } as const;
const CHECK_ICON: Record<AssessmentCheck["status"], [string, string]> = {
  PASS: ["✓", "text-emerald-600"], WARN: ["!", "text-amber-600"], FAIL: ["✕", "text-red-600"], NA: ["–", "text-slate-400"],
};
const OUTCOME_TEXT = { AGREED: "Officer agreed with the AI", CHANGED: "Officer changed the AI amount", OVERRIDDEN: "Officer overruled the AI", NO_AI: "Decided without an AI assessment" };

export type UseAi = (decision: "APPROVE" | "REJECT", amount: string | null, note: string) => void;

function fieldText(f: Record<string, unknown>): string {
  const parts: string[] = [];
  if (f.patient_name) parts.push(`Patient: ${f.patient_name}`);
  if (f.hospital_name) parts.push(`Hospital: ${f.hospital_name}`);
  if (f.admission_date || f.discharge_date) parts.push(`Stay: ${date(String(f.admission_date ?? ""))} - ${date(String(f.discharge_date ?? ""))}`);
  if (f.diagnosis) parts.push(`Diagnosis: ${f.diagnosis}`);
  if (f.bill_number) parts.push(`Bill no.: ${f.bill_number}`);
  if (f.bill_total) parts.push(`Bill total: ${inr(String(f.bill_total))}`);
  if (f.amount_paid) parts.push(`Paid: ${inr(String(f.amount_paid))}`);
  if (Array.isArray(f.line_items) && f.line_items.length) parts.push(`${f.line_items.length} bill item(s)`);
  if (f.notes) parts.push(`Note: ${f.notes}`);
  return parts.join(" · ");
}

function noteFor(a: ClaimAssessment): string {
  if (a.recommendation === "REJECT") {
    // shared with the claimant: the failed checks in plain words, no AI wording; the officer edits before sending
    const failed = a.checks.filter((c) => c.status === "FAIL").map((c) => `${c.label}: ${c.detail}`);
    return (failed.length ? failed : a.reasons.map((r) => r.text)).join(". ").slice(0, 1900);
  }
  const summary = a.reasons.find((r) => r.code === "SUMMARY")?.text ?? a.reasons[0]?.text ?? "";
  const ded = a.deductions.map((d) => `${d.label} ${inr(d.amount)}`).join("; ");
  return [summary, ded && `Deductions: ${ded}`].filter(Boolean).join(" ").slice(0, 1900);
}

export function ClaimAssessmentPanel({ claimId, canDecide, canRerun, onUseAi }: { claimId: string; canDecide: boolean; canRerun: boolean; onUseAi: UseAi }) {
  const { data: v, error } = useGet<ClaimAssessmentView>(["claim-assessment", claimId], `/claims/${claimId}/assessment`, undefined, {
    refetchInterval: (q) => (["PENDING", "RUNNING"].includes(q.state.data?.latest?.status ?? "") ? 4000 : false),
  });
  const act = useAction("post", "Re-assessment queued");
  if (error) return null; // no claims:read, or the service is older than ADR-019
  if (!v) return <Card title="AI assessment"><Spinner small /></Card>;
  const a = v.latestCompleted;
  const busy = v.latest && ["PENDING", "RUNNING"].includes(v.latest.status);
  const rerun = canRerun && v.aiEnabled && !busy && (
    <Button variant="secondary" loading={act.isPending} onClick={() => act.mutate({ path: `/claims/${claimId}/assessment/rerun` })}>Re-run</Button>
  );
  return (
    <Card title={<span className="flex items-center gap-2">AI assessment <Badge tone="slate">Advisory - the officer decides</Badge></span>} actions={rerun}>
      {!v.aiEnabled && <Alert>AI claim assessment is turned off (CLAIM_AI_ENABLED=false).</Alert>}
      {v.aiEnabled && !v.modelConfigured && <div className="mb-3"><Alert tone="amber">No AI model is configured for claims-service, so this assessment uses rules only (FOUNDRY_* in its .env).</Alert></div>}
      {busy && <div className="mb-3 flex items-center gap-2 text-sm text-slate-600"><Spinner small /> Reading the documents{v.latest?.attempts ? ` (attempt ${v.latest.attempts})` : ""}...</div>}
      {v.latest?.status === "FAILED" && <div className="mb-3"><Alert tone="red">The last assessment failed: {v.latest.errorMessage ?? "unknown error"}. Re-run it when the services are back.</Alert></div>}
      {v.aiOutcome && <p className="mb-3 text-sm text-slate-600">{OUTCOME_TEXT[v.aiOutcome]}{v.aiRecommendation ? ` (AI: ${label(v.aiRecommendation)}${v.aiRecommendedAmount ? ` ${inr(v.aiRecommendedAmount)}` : ""})` : ""}.</p>}
      {!a && !busy && v.aiEnabled && v.latest?.status !== "FAILED" && <p className="text-sm text-slate-500">No assessment yet.</p>}
      {a && a.recommendation && (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center gap-3">
            <Badge tone={REC_TONE[a.recommendation]}>{label(a.recommendation)}</Badge>
            {a.recommendedAmount && <span className="text-lg font-semibold">{inr(a.recommendedAmount)}</span>}
            <span className="text-sm text-slate-600">Confidence: <strong>{label(a.confidence ?? "LOW")}</strong></span>
            <span className="text-xs text-slate-500">Run {a.runNo} · {a.mode === "AI" ? `AI (${a.model ?? "model"})` : "rules only"} · {dateTime(a.completedAt)}</span>
          </div>
          {canDecide && a.recommendation !== "NEED_INFO" && (
            <Button variant="secondary" onClick={() => onUseAi(a.recommendation === "REJECT" ? "REJECT" : "APPROVE", a.recommendedAmount, noteFor(a))}>
              Use AI recommendation
            </Button>
          )}
          <ul className="list-disc space-y-1 pl-5 text-sm">{a.reasons.map((r, i) => <li key={i} className={r.code === "OFFICER_CHECK" ? "text-amber-800" : ""}>{r.code === "OFFICER_CHECK" ? "Check: " : ""}{r.text}</li>)}</ul>
          {a.customerRequest && <Alert tone="amber"><p className="font-medium">Sent to the customer automatically:</p><p className="whitespace-pre-line">{a.customerRequest}</p></Alert>}
          {a.riskFlags.length > 0 && (
            <div><h3 className="mb-1 text-sm font-semibold">Risk flags</h3>
              <ul className="space-y-1 text-sm">{a.riskFlags.map((f, i) => <li key={i}><Badge tone={f.severity === "HIGH" ? "red" : "amber"}>{label(f.code)}</Badge> {f.detail}</li>)}</ul></div>
          )}
          <div><h3 className="mb-1 text-sm font-semibold">Checks</h3>
            <ul className="space-y-1 text-sm">{a.checks.map((c) => (
              <li key={c.code} className="flex gap-2"><span className={`w-4 font-bold ${CHECK_ICON[c.status][1]}`}>{CHECK_ICON[c.status][0]}</span>
                <span><span className="font-medium">{c.label}</span> <span className="text-slate-600">- {c.detail}</span></span></li>))}</ul></div>
          {a.deductions.length > 0 && (
            <div><h3 className="mb-1 text-sm font-semibold">Deductions</h3>
              <table className="w-full text-sm"><tbody>{a.deductions.map((d, i) => (
                <tr key={i} className="border-t border-slate-100"><td className="py-1">{d.label}</td><td className="py-1 text-slate-500">{d.reason}</td><td className="py-1 text-right">{inr(d.amount)}</td></tr>))}</tbody></table></div>
          )}
          <div><h3 className="mb-1 text-sm font-semibold">Documents read</h3>
            <ul className="space-y-2 text-sm">{a.documents.map((d) => (
              <li key={d.documentId} className="rounded-lg bg-slate-50 p-2">
                <p><span className="font-medium">{d.filename}</span> <Badge tone={d.docType === "IGNORED" || d.docType === "UNREADABLE" ? "red" : "slate"}>{label(d.docType)}</Badge>
                  <span className="ml-2 text-xs text-slate-500">{label(d.readMethod)}{d.extractMethod ? ` · ${d.extractMethod === "AI" ? "AI extraction" : "rule extraction"}` : ""}</span></p>
                {(d.ignored || d.issueDetail) && <p className="text-xs text-red-700">{d.ignored ?? d.issueDetail}</p>}
                {d.duplicateOf.length > 0 && <p className="text-xs text-red-700">Also used in {d.duplicateOf.join(", ")}</p>}
                {Object.keys(d.fields).length > 0 && <p className="text-xs text-slate-600">{fieldText(d.fields)}</p>}
              </li>))}</ul></div>
        </div>
      )}
    </Card>
  );
}
