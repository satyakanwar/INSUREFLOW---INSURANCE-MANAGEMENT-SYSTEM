import { useMutation } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { Input, Select } from "../components/ui/form";
import { DataTable, Pagination } from "../components/ui/table";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Loading, PageHeader, StatusBadge } from "../components/ui/ui";
import { api, errorMessage } from "../lib/api";
import { useAuth } from "../lib/auth";
import { date, inr, label, lakhs } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { Estimate, Page, Plan, Quote, QuoteMember } from "../lib/types";

const PLAN_TYPES = [
  { value: "INDIVIDUAL", label: "Individual" }, { value: "FAMILY_FLOATER", label: "Family floater" },
  { value: "SENIOR_CITIZEN", label: "Senior citizen" }, { value: "CRITICAL_ILLNESS", label: "Critical illness" },
];

function PlanCard({ plan, selected, onToggle }: { plan: Plan; selected: boolean; onToggle: () => void }) {
  return (
    <article className="flex flex-col rounded-xl bg-white p-5 shadow-sm ring-1 ring-slate-200">
      <div className="flex items-start justify-between gap-2">
        <div>
          <Badge tone="blue">{label(plan.planType)}</Badge>
          <h3 className="mt-2 text-lg font-semibold"><Link to={`/plans/${plan.id}`} className="hover:text-brand-700">{plan.name}</Link></h3>
          <p className="text-sm text-slate-600">{plan.tagline}</p>
        </div>
      </div>
      <ul className="mt-4 space-y-1 text-sm text-slate-700">
        {plan.keyFeatures.slice(0, 3).map((f) => <li key={f} className="flex gap-2"><span aria-hidden className="text-brand-600">✓</span>{f}</li>)}
      </ul>
      <dl className="mt-4 grid grid-cols-2 gap-2 text-sm">
        <div><dt className="text-slate-500">Cover</dt><dd className="font-medium">₹{lakhs(plan.sumInsuredOptions[0])} - ₹{lakhs(plan.sumInsuredOptions.at(-1) ?? 0)}</dd></div>
        <div><dt className="text-slate-500">Entry age</dt><dd className="font-medium">{plan.minEntryAge}-{plan.maxEntryAge} yrs</dd></div>
      </dl>
      {plan.startingPremiumHint && <p className="mt-3 text-sm text-slate-600">From <span className="font-semibold text-slate-900">{inr(plan.startingPremiumHint, true)}</span>/year*</p>}
      <div className="mt-auto flex flex-wrap items-center gap-2 pt-4">
        <Link to={`/calculator?planId=${plan.id}`} className="inline-flex min-h-10 items-center rounded-lg bg-brand-700 px-4 text-sm font-medium text-white hover:bg-brand-800">Get a quote</Link>
        <Link to={`/plans/${plan.id}`} className="inline-flex min-h-10 items-center rounded-lg px-3 text-sm font-medium text-brand-700 hover:bg-brand-50">Details</Link>
        <label className="ml-auto flex items-center gap-2 text-sm text-slate-600">
          <input type="checkbox" checked={selected} onChange={onToggle} className="h-4 w-4 rounded border-slate-300" /> Compare
        </label>
      </div>
    </article>
  );
}

export function PlansPage() {
  const [params, setParams] = useSearchParams();
  const [q, setQ] = useState(params.get("q") ?? "");
  const [compare, setCompare] = useState<string[]>([]);
  const navigate = useNavigate();
  const planType = params.get("planType") ?? "";
  const page = Number(params.get("page") ?? 1);
  const { data, isLoading, error, refetch } = useGet<Page<Plan>>(["plans"], "/plans", { q: params.get("q") || undefined, planType: planType || undefined, page, pageSize: 12 });
  const update = (patch: Record<string, string>) => setParams({ ...Object.fromEntries(params), ...patch });
  return (
    <>
      <PageHeader title="Health insurance plans" subtitle="Compare cover, waiting periods and eligibility. Premiums shown are illustrative." />
      <form className="mb-6 grid gap-3 sm:grid-cols-[1fr_14rem_auto]" onSubmit={(e) => { e.preventDefault(); update({ q, page: "1" }); }}>
        <Input label="Search plans" placeholder="e.g. family, senior, critical" value={q} onChange={(e) => setQ(e.target.value)} />
        <Select label="Plan type" value={planType} placeholder="All types" options={PLAN_TYPES} onChange={(e) => update({ planType: e.target.value, page: "1" })} />
        <div className="flex items-end"><Button type="submit" variant="secondary">Search</Button></div>
      </form>
      {compare.length >= 2 && (
        <div className="mb-4 flex items-center justify-between rounded-lg bg-brand-50 p-3 text-sm ring-1 ring-brand-200">
          <span>{compare.length} plans selected</span>
          <Button onClick={() => navigate(`/plans/compare?ids=${compare.join(",")}`)}>Compare plans</Button>
        </div>
      )}
      {isLoading && <Loading />}
      {error && <ErrorState message={errorMessage(error)} onRetry={() => refetch()} />}
      {data && data.items.length === 0 && <EmptyState title="No plans match your search" description="Try a different keyword or clear the filters." />}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {data?.items.map((p) => (
          <PlanCard key={p.id} plan={p} selected={compare.includes(p.id)}
            onToggle={() => setCompare((c) => c.includes(p.id) ? c.filter((x) => x !== p.id) : c.length >= 4 ? c : [...c, p.id])} />
        ))}
      </div>
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={(p) => update({ page: String(p) })} />}
      <p className="mt-6 text-xs text-slate-500">*Illustrative starting premium for the youngest age band and lowest sum insured, before taxes. Not an insurer-approved rate.</p>
    </>
  );
}

export function PlanDetailPage() {
  const { id } = useParams();
  const { data: plan, isLoading, error } = useGet<Plan>(["plan", id], `/plans/${id}`);
  if (isLoading) return <Loading />;
  if (error || !plan) return <ErrorState message={errorMessage(error)} />;
  return (
    <>
      <PageHeader title={plan.name} subtitle={plan.tagline ?? undefined}
        actions={<Link to={`/calculator?planId=${plan.id}`} className="inline-flex min-h-10 items-center rounded-lg bg-brand-700 px-4 text-sm font-medium text-white">Calculate premium</Link>} />
      {plan.isIllustrative && <div className="mb-4"><Alert tone="amber">This plan uses synthetic, illustrative rates for development. It is not an insurer-approved product.</Alert></div>}
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title="About this plan"><p className="text-sm leading-6 text-slate-700">{plan.description}</p></Card>
          <Card title="What's covered">
            <ul className="divide-y divide-slate-100">
              {plan.coverage.map((c) => (
                <li key={c.name} className="flex justify-between gap-4 py-3 text-sm">
                  <div><p className="font-medium text-slate-900">{c.name}</p><p className="text-slate-600">{c.description}</p></div>
                  <span className="shrink-0 text-slate-700">{c.limit}</span>
                </li>
              ))}
            </ul>
          </Card>
          <Card title="Not covered">
            <ul className="list-disc space-y-1 pl-5 text-sm text-slate-700">{plan.exclusions.map((e) => <li key={e}>{e}</li>)}</ul>
          </Card>
        </div>
        <div className="space-y-6">
          <Card title="Eligibility">
            <ul className="space-y-2 text-sm text-slate-700">
              <li>Proposer age: {plan.minEntryAge}-{plan.maxEntryAge} years</li>
              <li>Members: up to {plan.maxMembers}{plan.maxMembers > 1 ? ` (from age ${plan.minMemberAge})` : ""}</li>
              <li>Policy term: {plan.policyTermYears} year</li>
              <li>Sum insured: {plan.sumInsuredOptions.map((s) => `₹${lakhs(s)}`).join(", ")}</li>
            </ul>
          </Card>
          <Card title="Waiting periods">
            <ul className="space-y-2 text-sm text-slate-700">{plan.waitingPeriods.map((w) => <li key={w.condition} className="flex justify-between gap-2"><span>{w.condition}</span><span className="font-medium">{w.months} mo</span></li>)}</ul>
          </Card>
        </div>
      </div>
    </>
  );
}

export function ComparePage() {
  const [params] = useSearchParams();
  const ids = params.get("ids") ?? "";
  const { data, isLoading, error } = useGet<Plan[]>(["compare", ids], "/plans/compare", { ids });
  if (isLoading) return <Loading />;
  if (error || !data) return <ErrorState message={errorMessage(error)} />;
  const rows: [string, (p: Plan) => string][] = [
    ["Plan type", (p) => label(p.planType)], ["Entry age", (p) => `${p.minEntryAge}-${p.maxEntryAge}`], ["Members", (p) => String(p.maxMembers)],
    ["Sum insured", (p) => p.sumInsuredOptions.map((s) => `₹${lakhs(s)}`).join(", ")], ["From (illustrative)", (p) => inr(p.startingPremiumHint, true)],
    ["Key features", (p) => p.keyFeatures.join(" · ")], ["Waiting periods", (p) => p.waitingPeriods.map((w) => `${w.condition}: ${w.months} mo`).join(" · ")],
    ["Covers", (p) => p.coverage.map((c) => c.name).join(", ")],
  ];
  return (
    <>
      <PageHeader title="Compare plans" />
      <div className="overflow-x-auto rounded-xl bg-white shadow-sm ring-1 ring-slate-200">
        <table className="min-w-full text-sm">
          <thead className="bg-slate-50"><tr><th className="px-4 py-3 text-left text-slate-600"> </th>{data.map((p) => <th key={p.id} className="px-4 py-3 text-left">{p.name}</th>)}</tr></thead>
          <tbody className="divide-y divide-slate-100">
            {rows.map(([name, fn]) => <tr key={name}><th scope="row" className="px-4 py-3 text-left font-medium text-slate-600">{name}</th>{data.map((p) => <td key={p.id} className="px-4 py-3 align-top">{fn(p)}</td>)}</tr>)}
            <tr><td />{data.map((p) => <td key={p.id} className="px-4 py-3"><Link to={`/calculator?planId=${p.id}`} className="font-medium text-brand-700">Get a quote</Link></td>)}</tr>
          </tbody>
        </table>
      </div>
    </>
  );
}

const RELATIONS = ["SELF", "SPOUSE", "SON", "DAUGHTER", "FATHER", "MOTHER"].map((r) => ({ value: r, label: label(r) }));

export function Breakdown({ quote }: { quote: Estimate }) {
  return (
    <div>
      <ul className="divide-y divide-slate-100 text-sm">
        {quote.breakdown.map((b, i) => <li key={i} className="flex justify-between gap-4 py-2"><span className="text-slate-700">{b.label}</span><span className={Number(b.amount) < 0 ? "text-emerald-700" : ""}>{inr(b.amount)}</span></li>)}
      </ul>
      <div className="mt-3 flex items-center justify-between border-t border-slate-200 pt-3">
        <span className="font-medium">Total annual premium</span><span className="text-2xl font-semibold text-brand-800">{inr(quote.totalPremium)}</span>
      </div>
      <p className="mt-2 text-xs text-slate-500">Rating table v{quote.ratingVersion}. Illustrative premium, not an insurer-approved rate.</p>
    </div>
  );
}

export function CalculatorPage() {
  const [params] = useSearchParams();
  const { status } = useAuth();
  const navigate = useNavigate();
  const plans = useGet<Page<Plan>>(["plans", "all"], "/plans", { pageSize: 100 });
  const [planId, setPlanId] = useState(params.get("planId") ?? "");
  const plan = useMemo(() => plans.data?.items.find((p) => p.id === planId), [plans.data, planId]);
  const [sumInsured, setSumInsured] = useState<number>(0);
  const [members, setMembers] = useState<QuoteMember[]>([{ relationship: "SELF", age: 30, smoker: false, preExisting: false }]);
  const [result, setResult] = useState<Estimate | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (plan) {
      setSumInsured((s) => (plan.sumInsuredOptions.includes(s) ? s : plan.sumInsuredOptions[0]));
      if (plan.planType === "SENIOR_CITIZEN") setMembers((m) => m.map((x) => ({ ...x, age: Math.max(x.age, plan.minEntryAge) })));
    }
    setResult(null);
  }, [plan]);
  const estimate = useMutation({
    mutationFn: async () => (await api.post<Estimate>("/quotes/estimate", { planId, sumInsured, members })).data,
    onSuccess: (r) => { setResult(r); setError(null); },
    onError: (e) => { setResult(null); setError(errorMessage(e)); },
  });
  const save = useMutation({
    mutationFn: async () => (await api.post<Quote>("/quotes", { planId, sumInsured, members })).data,
    onSuccess: (q) => navigate(`/apply/${q.id}`),
    onError: (e) => setError(errorMessage(e)),
  });
  const setMember = (i: number, patch: Partial<QuoteMember>) => { setMembers((m) => m.map((x, j) => (j === i ? { ...x, ...patch } : x))); setResult(null); };
  return (
    <>
      <PageHeader title="Premium calculator" subtitle="Premiums are calculated by the Quotation Service using the plan's current rating table." />
      <div className="grid gap-6 lg:grid-cols-5">
        <Card className="lg:col-span-3" title="Your details">
          <div className="grid gap-4 sm:grid-cols-2">
            <Select label="Plan" value={planId} placeholder="Choose a plan" onChange={(e) => setPlanId(e.target.value)}
              options={(plans.data?.items ?? []).map((p) => ({ value: p.id, label: p.name }))} />
            <Select label="Sum insured" value={String(sumInsured || "")} disabled={!plan} placeholder={plan ? undefined : "Choose a plan first"}
              onChange={(e) => { setSumInsured(Number(e.target.value)); setResult(null); }}
              options={(plan?.sumInsuredOptions ?? []).map((s) => ({ value: String(s), label: `₹${lakhs(s)}` }))} />
          </div>
          <h3 className="mb-2 mt-6 text-sm font-semibold">People to cover {plan && <span className="font-normal text-slate-500">(max {plan.maxMembers})</span>}</h3>
          <div className="space-y-3">
            {members.map((m, i) => (
              <div key={i} className="grid items-end gap-3 rounded-lg bg-slate-50 p-3 sm:grid-cols-[1fr_6rem_auto_auto_auto]">
                <Select label="Relationship" value={m.relationship} disabled={i === 0} options={RELATIONS} onChange={(e) => setMember(i, { relationship: e.target.value })} />
                <Input label="Age" type="number" min={0} max={100} value={m.age} onChange={(e) => setMember(i, { age: Number(e.target.value) })} />
                <label className="flex items-center gap-2 pb-2 text-sm"><input type="checkbox" checked={Boolean(m.smoker)} onChange={(e) => setMember(i, { smoker: e.target.checked })} /> Smoker</label>
                <label className="flex items-center gap-2 pb-2 text-sm"><input type="checkbox" checked={Boolean(m.preExisting)} onChange={(e) => setMember(i, { preExisting: e.target.checked })} /> Pre-existing condition</label>
                {i > 0 ? <Button variant="ghost" onClick={() => setMembers((x) => x.filter((_, j) => j !== i))}>Remove</Button> : <span />}
              </div>
            ))}
          </div>
          <div className="mt-4 flex flex-wrap gap-2">
            <Button variant="secondary" disabled={!plan || members.length >= plan.maxMembers} onClick={() => setMembers((m) => [...m, { relationship: plan?.planType === "SENIOR_CITIZEN" ? "SPOUSE" : "SPOUSE", age: 30 }])}>
              Add member
            </Button>
            <Button disabled={!plan || !sumInsured} loading={estimate.isPending} onClick={() => estimate.mutate()}>Calculate premium</Button>
          </div>
          {error && <div className="mt-4"><Alert tone="red">{error}</Alert></div>}
        </Card>
        <Card className="lg:col-span-2" title="Quotation breakdown">
          {!result ? <p className="text-sm text-slate-500">Choose a plan and members, then calculate.</p> : (
            <>
              <Breakdown quote={result} />
              <div className="mt-4">
                {status === "authenticated"
                  ? <Button className="w-full" loading={save.isPending} onClick={() => save.mutate()}>Save quote and apply</Button>
                  : <Link to="/login" className="block rounded-lg bg-brand-700 px-4 py-2 text-center text-sm font-medium text-white">Sign in to save this quote</Link>}
              </div>
            </>
          )}
        </Card>
      </div>
    </>
  );
}

export function QuotesPage() {
  const navigate = useNavigate();
  const [page, setPage] = useState(1);
  const { data, isLoading } = useGet<Page<Quote>>(["quotes"], "/quotes", { page, pageSize: 20 });
  if (isLoading) return <Loading />;
  return (
    <>
      <PageHeader title="My quotations" actions={<Link to="/calculator" className="inline-flex min-h-10 items-center rounded-lg bg-brand-700 px-4 text-sm font-medium text-white">New quote</Link>} />
      <DataTable<Quote>
        rows={data?.items ?? []}
        empty="No saved quotes yet."
        columns={[
          { header: "Quote", cell: (q) => <><p className="font-medium">{q.quoteNo}</p><p className="text-xs text-slate-500">{label(q.purpose)}</p></> },
          { header: "Plan", cell: (q) => q.planName },
          { header: "Cover", cell: (q) => `₹${lakhs(q.sumInsured)}` },
          { header: "Premium", cell: (q) => inr(q.totalPremium) },
          { header: "Valid until", cell: (q) => date(q.validUntil) },
          { header: "Status", cell: (q) => <StatusBadge status={q.status} /> },
          { header: "", cell: (q) => q.status === "ACTIVE" && q.purpose === "NEW" ? <Button variant="ghost" onClick={() => navigate(`/apply/${q.id}`)}>Apply</Button> : null },
        ]}
      />
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={setPage} />}
    </>
  );
}
