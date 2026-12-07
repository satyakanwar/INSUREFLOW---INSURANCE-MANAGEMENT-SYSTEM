/** AI KYC check panel (ADR-020). Shows what the automatic check found and recommends; the underwriter decides. */
import { useAction } from "../lib/actions";
import { dateTime, label } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { AssessmentCheck, KycCheck, KycCheckView, KycRecommendation } from "../lib/types";
import { Alert, Badge, Button, Card, Spinner } from "./ui/ui";

export const KYC_REC_TONE = { VERIFY: "green", NEEDS_REVIEW: "amber", REJECT: "red", RESUBMIT: "violet" } as const;
const REC_TEXT: Record<KycRecommendation, string> = {
  VERIFY: "Verify", NEEDS_REVIEW: "Needs review", REJECT: "Reject", RESUBMIT: "Customer must re-upload",
};
const ICON: Record<AssessmentCheck["status"], [string, string]> = {
  PASS: ["✓", "text-emerald-600"], WARN: ["!", "text-amber-600"], FAIL: ["✕", "text-red-600"], NA: ["–", "text-slate-400"],
};
const OUTCOME = { AGREED: "Underwriter agreed with the AI check", REVIEWED: "Underwriter reviewed a flagged case",
  OVERRIDDEN: "Underwriter overruled the AI check", NO_AI: "Decided without an AI check" };

export type UseKycAi = (approve: boolean, note: string) => void;

function noteFor(k: KycCheck): string {
  const failed = k.checks.filter((c) => c.status === "FAIL").map((c) => `${c.label}: ${c.detail}`);
  if (k.recommendation === "VERIFY") return "";
  return (failed.length ? failed : k.reasons.map((r) => r.text)).join(". ").slice(0, 480);
}

function fieldText(f: KycCheck["documents"][number]["fields"]): string {
  const parts: string[] = [];
  if (f.name) parts.push(`Name: ${f.name}`);
  if (f.dateOfBirth) parts.push(`DOB: ${f.dateOfBirth}`);
  else if (f.yearOfBirth) parts.push(`Year of birth: ${f.yearOfBirth}`);
  if (f.idLast4) parts.push(`ID ****${f.idLast4}`);
  if (f.expiry) parts.push(`Expires ${f.expiry}`);
  if (f.aadhaarMasked !== null && f.aadhaarMasked !== undefined) parts.push(f.aadhaarMasked ? "Masked" : "Not masked");
  if (f.qualityIssues?.length) parts.push(`Quality: ${f.qualityIssues.map(label).join(", ")}`);
  if (f.notes) parts.push(`Note: ${f.notes}`);
  return parts.join(" · ");
}

export function KycCheckPanel({ customerId, canDecide, onUseAi }: { customerId: string; canDecide: boolean; onUseAi: UseKycAi }) {
  const { data: v, error } = useGet<KycCheckView>(["kyc-check", customerId], `/customers/${customerId}/kyc/check`, undefined, {
    refetchInterval: (q) => (["PENDING", "RUNNING"].includes(q.state.data?.latest?.status ?? "") ? 4000 : false),
  });
  const act = useAction("post", "KYC check queued");
  if (error) return null; // no kyc:verify, or an older customer-service
  if (!v) return <Card title="AI KYC check"><Spinner small /></Card>;
  const k = v.latestCompleted;
  const busy = v.latest && ["PENDING", "RUNNING"].includes(v.latest.status);
  const reviewable = ["PENDING", "RESUBMISSION_REQUIRED"].includes(v.kycStatus);
  const rerun = canDecide && v.aiEnabled && reviewable && !busy && (
    <Button variant="secondary" loading={act.isPending} onClick={() => act.mutate({ path: `/customers/${customerId}/kyc/check/rerun` })}>Re-run</Button>
  );
  return (
    <Card title={<span className="flex items-center gap-2">AI KYC check <Badge tone="slate">Advisory</Badge></span>} actions={rerun}>
      <div className="space-y-4 text-sm">
        {!v.aiEnabled && <Alert>The AI KYC check is turned off (KYC_AI_ENABLED=false).</Alert>}
        {v.aiEnabled && !v.modelConfigured && <Alert tone="amber">No AI model is configured for customer-service, so the check uses rules only (FOUNDRY_* in its .env).</Alert>}
        {busy && <p className="flex items-center gap-2 text-slate-600"><Spinner small /> Checking the documents{v.latest?.attempts ? ` (attempt ${v.latest.attempts})` : ""}...</p>}
        {v.latest?.status === "FAILED" && <Alert tone="red">The last check failed: {v.latest.errorMessage ?? "unknown error"}.</Alert>}
        {v.aiOutcome && <p className="text-slate-600">{OUTCOME[v.aiOutcome]}.</p>}
        {!k && !busy && v.aiEnabled && v.latest?.status !== "FAILED" && <p className="text-slate-500">No check yet.</p>}
        {k?.recommendation && (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={KYC_REC_TONE[k.recommendation]}>{REC_TEXT[k.recommendation]}</Badge>
              {k.fastTrack && <Badge tone="green">Fast track</Badge>}
              <span className="text-slate-600">Confidence: <strong>{label(k.confidence ?? "LOW")}</strong></span>
              <span className="text-xs text-slate-500">Run {k.runNo} · {k.mode === "AI" ? `AI (${k.model ?? "model"})` : "rules only"} · {dateTime(k.completedAt)}</span>
            </div>
            {canDecide && reviewable && ["VERIFY", "REJECT"].includes(k.recommendation) && (
              <Button variant="secondary" onClick={() => onUseAi(k.recommendation === "VERIFY", noteFor(k))}>Use AI recommendation</Button>
            )}
            <ul className="list-disc space-y-1 pl-5">{k.reasons.map((r, i) => <li key={i} className={r.code === "UNDERWRITER_CHECK" ? "text-amber-800" : ""}>{r.code === "UNDERWRITER_CHECK" ? "Check: " : ""}{r.text}</li>)}</ul>
            {k.customerMessage && <Alert tone="amber"><p className="font-medium">Sent to the customer automatically:</p><p className="whitespace-pre-line">{k.customerMessage}</p></Alert>}
            {k.riskFlags.length > 0 && (
              <div><h3 className="mb-1 font-semibold">Risk flags</h3>
                <ul className="space-y-1">{k.riskFlags.map((f, i) => <li key={i}><Badge tone={f.severity === "HIGH" ? "red" : "amber"}>{label(f.code)}</Badge> {f.detail}</li>)}</ul></div>
            )}
            <div><h3 className="mb-1 font-semibold">Checks</h3>
              <ul className="space-y-1">{k.checks.map((c) => (
                <li key={c.code} className="flex gap-2"><span className={`w-4 font-bold ${ICON[c.status][1]}`}>{ICON[c.status][0]}</span>
                  <span><span className="font-medium">{c.label}</span> <span className="text-slate-600">- {c.detail}</span></span></li>))}</ul></div>
            <div><h3 className="mb-1 font-semibold">Documents read</h3>
              <ul className="space-y-2">{k.documents.map((d) => (
                <li key={d.documentId} className="rounded-lg bg-slate-50 p-2">
                  <p><span className="font-medium">{d.filename}</span> <Badge tone={["IGNORED", "UNREADABLE", "NOT_AN_ID"].includes(d.docType) ? "red" : "slate"}>{label(d.docType)}</Badge>
                    <span className="ml-2 text-xs text-slate-500">{label(d.readMethod)}{d.ocrConfidence !== null ? ` · OCR ${Math.round(d.ocrConfidence * 100)}%` : ""}</span></p>
                  {(d.ignored || d.issueDetail) && <p className="text-xs text-red-700">{d.ignored ?? d.issueDetail}</p>}
                  {d.editedHint && <p className="text-xs text-amber-800">{d.editedHint}</p>}
                  {Object.keys(d.fields).length > 0 && <p className="text-xs text-slate-600">{fieldText(d.fields)}</p>}
                </li>))}</ul></div>
          </>
        )}
      </div>
    </Card>
  );
}
