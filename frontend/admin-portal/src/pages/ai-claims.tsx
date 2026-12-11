import { useState } from "react";
import { Link, useSearchParams } from "react-router";

import { ClaimAiAnalysisPanel } from "../components/claim-ai-analysis";
import { Input, Select } from "../components/ui/form";
import { Alert, Loading, PageHeader, StatusBadge } from "../components/ui/ui";
import { inr, label } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { ClaimSummary, Page } from "../lib/types";

const OPEN = "SUBMITTED,UNDER_REVIEW,ADDITIONAL_INFO_REQUIRED";

/** AI Claims Assistant (ADR-021): pick a claim, read the AI analysis, then decide on the claim page as usual. */
export function AiClaimsPage() {
  const [params, setParams] = useSearchParams();
  const selected = params.get("claim");
  const [status, setStatus] = useState(OPEN);
  const [q, setQ] = useState("");
  const { data, isLoading } = useGet<Page<ClaimSummary>>(["claims", "ai-picker"], "/claims", { status: status || undefined, q: q || undefined, pageSize: 50 });
  const claims = data?.items ?? [];
  const current = claims.find((c) => c.id === selected);

  return (
    <>
      <PageHeader title="AI Claims Assistant"
        subtitle="Select a claim to see an AI summary, coverage checks, document findings and a suggested next step. Decisions stay with you on the claim page." />
      <div className="grid gap-4 lg:grid-cols-[22rem_1fr]">
        <section aria-label="Claims" className="space-y-3">
          <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value)} options={[
            { value: OPEN, label: "Open" }, { value: "SUBMITTED", label: "New" }, { value: "UNDER_REVIEW", label: "Under review" },
            { value: "ADDITIONAL_INFO_REQUIRED", label: "Waiting for customer" }, { value: "", label: "All" }]} />
          <Input label="Search" placeholder="Claim no., policy no. or patient" defaultValue={q}
            onKeyDown={(e) => e.key === "Enter" && setQ((e.target as HTMLInputElement).value)} />
          {isLoading ? <Loading /> : claims.length === 0 ? <p className="text-sm text-slate-500">No claims found.</p> : (
            <ul className="max-h-[60vh] space-y-1 overflow-y-auto" aria-label="Claim list">
              {claims.map((c) => (
                <li key={c.id}>
                  <button type="button" onClick={() => setParams({ claim: c.id })} aria-current={c.id === selected ? "true" : undefined}
                    className={`w-full rounded-lg px-3 py-2 text-left text-sm ${c.id === selected ? "bg-brand-50 ring-1 ring-brand-200" : "hover:bg-slate-100"}`}>
                    <span className="flex items-center justify-between gap-2"><span className="font-medium">{c.claimNo}</span><StatusBadge status={c.status} /></span>
                    <span className="block text-xs text-slate-500">{c.memberName} · {label(c.claimType)} · {inr(c.claimedAmount)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
        <section aria-label="Analysis">
          {selected ? (
            <>
              <p className="mb-2 text-sm">
                {current ? <><span className="font-medium">{current.claimNo}</span> · {current.memberName} · </> : null}
                <Link to={`/claims/${selected}`} className="text-brand-700 underline">Open claim to decide</Link>
              </p>
              <ClaimAiAnalysisPanel key={selected} claimId={selected} />
            </>
          ) : (
            <Alert tone="blue">Select a claim on the left. The AI reads the claim, its policy and plan terms and every claim document; it never approves, rejects or changes a claim.</Alert>
          )}
        </section>
      </div>
    </>
  );
}
