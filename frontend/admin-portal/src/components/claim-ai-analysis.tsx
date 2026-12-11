/** AI Claims Assistant panel (ADR-021, Claims Analysis Agent). It explains a claim and suggests a next step; it never
 * approves or rejects. The officer still decides with the existing buttons on the claim page. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, errorMessage, toApiError } from "../lib/api";
import { dateTime, inr, label } from "../lib/format";
import type { AiClaimAnalysis, AiClaimAnalysisResponse, AiClaimIssue, AiNextStep } from "../lib/types";
import { Alert, Badge, Button, Card, Spinner } from "./ui/ui";

const NEXT_STEP: Record<AiNextStep, { text: string; tone: "violet" | "red" | "blue" }> = {
  request_additional_information: { text: "Request additional information", tone: "violet" },
  further_investigation: { text: "Further investigation", tone: "red" },
  human_review: { text: "Ready for human review", tone: "blue" },
};
const COVERAGE: Record<AiClaimAnalysis["coverageStatus"], { text: string; tone: "green" | "amber" | "red" }> = {
  within_policy_terms: { text: "Within policy terms", tone: "green" },
  requires_verification: { text: "Requires verification", tone: "amber" },
  outside_policy_terms: { text: "Outside policy terms", tone: "red" },
};
const DOC_STATUS = { no_issues_found: ["No issues found", "green"], review_required: ["Review required", "amber"], unreadable: ["Unreadable", "red"] } as const;
const RESULT_ICON = { pass: ["✓", "text-emerald-600"], fail: ["✕", "text-red-600"], verify: ["?", "text-amber-600"] } as const;
const SEVERITY_TONE = { high: "red", medium: "amber", low: "slate" } as const;

export const analysisKey = (claimId: string) => ["ai-claim-analysis", claimId];

function Issues({ issues, reviewed, toggle }: { issues: AiClaimIssue[]; reviewed: Set<string>; toggle: (code: string) => void }) {
  if (issues.length === 0) return <p className="text-sm text-slate-600">No issues identified.</p>;
  return (
    <ul className="space-y-2" aria-label="Identified issues">
      {issues.map((i) => (
        <li key={i.code + i.message} className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-1" aria-label={`Reviewed: ${i.message}`} checked={reviewed.has(i.code + i.message)} onChange={() => toggle(i.code + i.message)} />
          <div className={reviewed.has(i.code + i.message) ? "text-slate-400 line-through" : ""}>
            <Badge tone={SEVERITY_TONE[i.severity] ?? "slate"}>{i.severity}</Badge> {i.message}
            <span className="ml-1 text-xs text-slate-500">(source: {i.source})</span>
          </div>
        </li>
      ))}
    </ul>
  );
}

export function AnalysisView({ a }: { a: AiClaimAnalysis }) {
  const [reviewed, setReviewed] = useState<Set<string>>(new Set());
  const toggle = (k: string) => setReviewed((s) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n; });
  const step = NEXT_STEP[a.recommendation];
  const cov = COVERAGE[a.coverageStatus];
  return (
    <div className="space-y-4">
      <Alert tone="amber">{a.decisionNote}</Alert>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium">Suggested next step:</span><Badge tone={step.tone}>{step.text}</Badge>
        <span className="text-sm text-slate-600">Coverage:</span><Badge tone={cov.tone}>{cov.text}</Badge>
        <span className="text-sm text-slate-600">Documents:</span><Badge tone="slate">{label(a.documentsStatus)}</Badge>
      </div>
      <div>
        <h3 className="text-sm font-semibold">Claim summary</h3>
        <p className="mt-1 text-sm text-slate-700">{a.claimSummary}</p>
      </div>
      <div>
        <h3 className="text-sm font-semibold">Coverage checks</h3>
        <ul className="mt-1 space-y-1" aria-label="Coverage checks">
          {a.coverageChecks.map((c) => (
            <li key={c.code} className="flex gap-2 text-sm"><span className={`w-4 font-bold ${RESULT_ICON[c.result][1]}`} aria-label={c.result}>{RESULT_ICON[c.result][0]}</span>{c.detail}</li>
          ))}
        </ul>
      </div>
      <div>
        <h3 className="text-sm font-semibold">Identified issues</h3>
        <p className="mb-1 text-xs text-slate-500">Tick an issue once you have checked it yourself (only on this screen; nothing is saved or sent).</p>
        <Issues issues={a.identifiedIssues} reviewed={reviewed} toggle={toggle} />
      </div>
      <div>
        <h3 className="text-sm font-semibold">Document verification</h3>
        {a.documents.length === 0 ? <p className="text-sm text-slate-600">No documents were checked.</p> : (
          <ul className="mt-1 divide-y divide-slate-100" aria-label="Document findings">
            {a.documents.map((d) => (
              <li key={d.documentId} className="py-2 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{d.fileName ?? d.documentId}</span>
                  {d.documentType && <span className="text-xs text-slate-500">{d.documentType}</span>}
                  <Badge tone={DOC_STATUS[d.status][1]}>{DOC_STATUS[d.status][0]}</Badge>
                </div>
                {d.missingFields.length > 0 && <p className="text-xs text-slate-600">Missing: {d.missingFields.map((f) => f.replace(/_/g, " ")).join(", ")}</p>}
                {d.findings.length > 0 && <ul className="list-disc pl-5 text-xs text-slate-700">{d.findings.map((f) => <li key={f}>{f}</li>)}</ul>}
              </li>
            ))}
          </ul>
        )}
        {a.missingDocuments.length > 0 && (
          <p className="mt-2 text-sm"><span className="font-medium">Missing documents:</span> {a.missingDocuments.map((m) => m.label).join(", ")}</p>
        )}
      </div>
      {a.assessmentReference && (
        <div className="rounded-lg bg-slate-50 p-3 text-sm ring-1 ring-slate-200">
          <p className="font-medium">Existing claim assessment (reference)</p>
          <p className="text-slate-700">
            {label(a.assessmentReference.recommendation)}
            {a.assessmentReference.recommendedAmount ? ` · ${inr(a.assessmentReference.recommendedAmount)}` : ""}
          </p>
          <p className="text-xs text-slate-500">{a.assessmentReference.note}</p>
        </div>
      )}
      <div>
        <h3 className="text-sm font-semibold">Confidence: {Math.round(a.confidence * 100)}%</h3>
        <p className="text-xs text-slate-500">{a.confidenceNote}</p>
      </div>
      <details className="text-sm">
        <summary className="cursor-pointer font-medium">How this was worked out</summary>
        <ol className="mt-1 list-decimal pl-5 text-slate-700">{a.explanation.map((e) => <li key={e}>{e}</li>)}</ol>
        {a.notes.length > 0 && <ul className="mt-2 list-disc pl-5 text-xs text-amber-700">{a.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
      </details>
    </div>
  );
}

/** Loads the latest analysis of a claim and lets a claims officer run a new one. */
export function ClaimAiAnalysisPanel({ claimId }: { claimId: string }) {
  const qc = useQueryClient();
  const latest = useQuery({
    queryKey: analysisKey(claimId),
    queryFn: async () => {
      try {
        return (await api.get<AiClaimAnalysisResponse>(`/ai/claims/${claimId}/analysis`)).data;
      } catch (e) {
        if (toApiError(e).status === 404) return null; // not analysed yet
        throw e;
      }
    },
    retry: false,
  });
  const run = useMutation({
    mutationFn: async () => (await api.post<AiClaimAnalysisResponse>("/ai/claims/analyze", { claimId }, { timeout: 120_000 })).data,
    onSuccess: (data) => qc.setQueryData(analysisKey(claimId), data),
  });
  const a = latest.data?.analysis;
  return (
    <Card title="AI claim analysis" actions={<Button variant="secondary" loading={run.isPending} onClick={() => run.mutate()}>{a ? "Re-run analysis" : "Run AI analysis"}</Button>}>
      {run.isError && <Alert tone="red">{errorMessage(run.error)}</Alert>}
      {latest.isLoading ? (
        <div className="flex justify-center py-6 text-slate-500"><Spinner /></div>
      ) : latest.isError ? (
        <Alert tone="red">{errorMessage(latest.error)}</Alert>
      ) : !a ? (
        <p className="text-sm text-slate-600">This claim has not been analysed yet. The analysis reads the claim, policy, plan terms and documents, and suggests what to check next. It does not decide the claim.</p>
      ) : (
        <>
          {a.analysedAt && <p className="mb-3 text-xs text-slate-500">Analysed {dateTime(a.analysedAt)}</p>}
          <AnalysisView a={a} />
        </>
      )}
    </Card>
  );
}
