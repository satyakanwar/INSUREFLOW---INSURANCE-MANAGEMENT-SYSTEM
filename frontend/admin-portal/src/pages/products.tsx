import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router";

import { Input, Select, Textarea } from "../components/ui/form";
import { Modal } from "../components/ui/overlay";
import { DataTable } from "../components/ui/table";
import { Alert, Badge, Button, Card, ErrorState, Loading, PageHeader, StatusBadge } from "../components/ui/ui";
import { useAction } from "../lib/actions";
import { errorMessage } from "../lib/api";
import { date, inr, label, lakhs } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { AgeBand, Category, Page, Plan, RatingTable, TaxSetting } from "../lib/types";

const TYPES = ["INDIVIDUAL", "FAMILY_FLOATER", "SENIOR_CITIZEN", "CRITICAL_ILLNESS"].map((v) => ({ value: v, label: label(v) }));

export function ProductsPage() {
  const navigate = useNavigate();
  const { data, isLoading } = useGet<Page<Plan>>(["plans", "admin"], "/plans", { includeInactive: true, pageSize: 100 });
  const tax = useGet<TaxSetting[]>(["tax"], "/tax-settings");
  const addTax = useAction("post", "Tax setting added");
  const [taxOpen, setTaxOpen] = useState(false);
  const [taxForm, setTaxForm] = useState({ code: "GST", line: "HEALTH", ratePercent: "0", effectiveFrom: "", note: "" });
  return (
    <>
      <PageHeader title="Products" subtitle="Plans, coverage, eligibility and pricing rules" actions={<Button onClick={() => navigate("/products/new")}>New plan</Button>} />
      {isLoading ? <Loading /> : (
        <DataTable<Plan> rows={data?.items ?? []} onRowClick={(p) => navigate(`/products/${p.id}`)} columns={[
          { header: "Plan", cell: (p) => <><p className="font-medium">{p.name}</p><p className="text-xs text-slate-500">{p.code}</p></> },
          { header: "Type", cell: (p) => label(p.planType) },
          { header: "Ages", cell: (p) => `${p.minEntryAge}-${p.maxEntryAge}` },
          { header: "Sum insured", cell: (p) => p.sumInsuredOptions.map((s) => lakhs(s)).join(", ") },
          { header: "Status", cell: (p) => <StatusBadge status={p.isActive ? "ACTIVE" : "DRAFT"} /> },
        ]} />
      )}
      <Card title="Tax settings" className="mt-6" actions={<Button variant="secondary" onClick={() => setTaxOpen(true)}>Add dated rate</Button>}>
        <p className="mb-3 text-sm text-slate-600">The rate in force on the quote date is applied. Add a new dated row instead of editing history.</p>
        <ul className="divide-y divide-slate-100 text-sm">{(tax.data ?? []).map((t) => <li key={t.id} className="py-2"><span className="font-medium">{t.code} {t.ratePercent}%</span> · {t.line} · from {date(t.effectiveFrom)}<p className="text-xs text-slate-500">{t.note}</p></li>)}</ul>
      </Card>
      <Modal open={taxOpen} title="Add tax rate" onClose={() => setTaxOpen(false)} footer={<Button loading={addTax.isPending} disabled={!taxForm.effectiveFrom}
        onClick={() => addTax.mutate({ path: "/tax-settings", body: { ...taxForm, note: taxForm.note || null } }, { onSuccess: () => setTaxOpen(false) })}>Save</Button>}>
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Code" value={taxForm.code} onChange={(e) => setTaxForm({ ...taxForm, code: e.target.value })} />
          <Input label="Rate %" type="number" step="0.01" value={taxForm.ratePercent} onChange={(e) => setTaxForm({ ...taxForm, ratePercent: e.target.value })} />
          <Input label="Effective from" type="date" value={taxForm.effectiveFrom} onChange={(e) => setTaxForm({ ...taxForm, effectiveFrom: e.target.value })} />
          <Select label="Line" value={taxForm.line} onChange={(e) => setTaxForm({ ...taxForm, line: e.target.value })} options={["HEALTH", "LIFE", "VEHICLE"].map((v) => ({ value: v, label: label(v) }))} />
          <div className="sm:col-span-2"><Textarea label="Source / note" value={taxForm.note} onChange={(e) => setTaxForm({ ...taxForm, note: e.target.value })} /></div>
        </div>
      </Modal>
    </>
  );
}

const lines = (s: string) => s.split("\n").map((x) => x.trim()).filter(Boolean);

export function PlanFormPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const isNew = !id;
  const cats = useGet<Category[]>(["categories"], "/categories");
  const plan = useGet<Plan>(["plan", id], `/plans/${id}`, undefined, { enabled: !isNew });
  const save = useAction<unknown, Plan>(isNew ? "post" : "put", "Plan saved");
  const [f, setF] = useState({ code: "", name: "", categoryId: "", planType: "INDIVIDUAL", tagline: "", description: "", minEntryAge: "18", maxEntryAge: "65", minMemberAge: "18",
    maxMembers: "1", policyTermYears: "1", sumInsured: "300000, 500000", features: "", exclusions: "", coverage: "", waiting: "" });
  useEffect(() => {
    const p = plan.data;
    if (!p) return;
    setF({ code: p.code, name: p.name, categoryId: p.categoryId, planType: p.planType, tagline: p.tagline ?? "", description: p.description,
      minEntryAge: String(p.minEntryAge), maxEntryAge: String(p.maxEntryAge), minMemberAge: String(p.minMemberAge), maxMembers: String(p.maxMembers),
      policyTermYears: String(p.policyTermYears), sumInsured: p.sumInsuredOptions.join(", "), features: p.keyFeatures.join("\n"), exclusions: p.exclusions.join("\n"),
      coverage: p.coverage.map((c) => `${c.name} | ${c.description} | ${c.limit ?? ""}`).join("\n"), waiting: p.waitingPeriods.map((w) => `${w.condition} | ${w.months}`).join("\n") });
  }, [plan.data]);
  if (!isNew && plan.isLoading) return <Loading />;
  const s = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const body = {
    code: f.code, name: f.name, categoryId: f.categoryId, planType: f.planType, tagline: f.tagline || null, description: f.description,
    minEntryAge: Number(f.minEntryAge), maxEntryAge: Number(f.maxEntryAge), minMemberAge: Number(f.minMemberAge), maxMembers: Number(f.maxMembers), policyTermYears: Number(f.policyTermYears),
    sumInsuredOptions: f.sumInsured.split(",").map((x) => Number(x.trim())).filter(Boolean), keyFeatures: lines(f.features), exclusions: lines(f.exclusions),
    coverage: lines(f.coverage).map((l) => { const [name, description = "", limit = ""] = l.split("|").map((x) => x.trim()); return { name, description, limit: limit || null }; }),
    waitingPeriods: lines(f.waiting).map((l) => { const [condition, months] = l.split("|").map((x) => x.trim()); return { condition, months: Number(months) }; }),
  };
  return (
    <>
      <PageHeader title={isNew ? "New plan" : `Edit ${f.name}`} subtitle="New plans start inactive. Add a rating table, then activate." />
      <Card>
        <div className="grid gap-4 sm:grid-cols-3">
          <Input label="Code" required value={f.code} onChange={s("code")} hint="Uppercase, e.g. TOPUP-01" />
          <Input label="Name" required value={f.name} onChange={s("name")} />
          <Select label="Category" required placeholder="Select" value={f.categoryId} onChange={s("categoryId")} options={(cats.data ?? []).map((c) => ({ value: c.id, label: c.name }))} />
          <Select label="Plan type" value={f.planType} onChange={s("planType")} options={TYPES} />
          <Input label="Tagline" value={f.tagline} onChange={s("tagline")} />
          <Input label="Sum insured options (₹, comma separated)" value={f.sumInsured} onChange={s("sumInsured")} />
          <Input label="Min entry age" type="number" value={f.minEntryAge} onChange={s("minEntryAge")} />
          <Input label="Max entry age" type="number" value={f.maxEntryAge} onChange={s("maxEntryAge")} />
          <Input label="Min member age" type="number" value={f.minMemberAge} onChange={s("minMemberAge")} />
          <Input label="Max members" type="number" value={f.maxMembers} onChange={s("maxMembers")} />
          <Input label="Policy term (years)" type="number" value={f.policyTermYears} onChange={s("policyTermYears")} />
        </div>
        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          <Textarea label="Description" required value={f.description} onChange={s("description")} />
          <Textarea label="Key features (one per line)" value={f.features} onChange={s("features")} />
          <Textarea label="Coverage (name | description | limit per line)" rows={5} value={f.coverage} onChange={s("coverage")} />
          <Textarea label="Waiting periods (condition | months per line)" rows={5} value={f.waiting} onChange={s("waiting")} />
          <Textarea label="Exclusions (one per line)" value={f.exclusions} onChange={s("exclusions")} />
        </div>
        <div className="mt-6 flex gap-2">
          <Button loading={save.isPending} onClick={() => save.mutate({ path: isNew ? "/plans" : `/plans/${id}`, body }, { onSuccess: (p) => navigate(`/products/${p.id}`) })}>Save plan</Button>
          <Button variant="secondary" onClick={() => navigate(-1)}>Cancel</Button>
        </div>
      </Card>
    </>
  );
}

export function PlanDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { data: p, isLoading, error } = useGet<Plan>(["plan", id], `/plans/${id}`);
  const tables = useGet<RatingTable[]>(["rating", id], `/plans/${id}/rating-tables`);
  const act = useAction("post", "Plan updated");
  const add = useAction("post", "New rating version published");
  const [open, setOpen] = useState(false);
  const [bands, setBands] = useState<AgeBand[]>([{ minAge: 18, maxAge: 35, ratePerLakh: "300" }, { minAge: 36, maxAge: 65, ratePerLakh: "600" }]);
  const [rt, setRt] = useState({ effectiveFrom: new Date().toISOString().slice(0, 10), memberFactors: '{"1": 1.0}', loadings: '{"smoker": 15, "preExisting": 20}', discounts: '{"online": 5}', minPremium: "2500", notes: "" });
  const [formError, setFormError] = useState<string | null>(null);
  const startNew = () => {
    const latest = tables.data?.[0];
    if (latest) {
      setBands(latest.ageBands);
      setRt({ effectiveFrom: new Date().toISOString().slice(0, 10), memberFactors: JSON.stringify(latest.memberFactors), loadings: JSON.stringify(latest.loadings),
        discounts: JSON.stringify(latest.discounts), minPremium: latest.minPremium, notes: "" });
    }
    setOpen(true);
  };
  const publish = () => {
    try {
      setFormError(null);
      add.mutate({ path: `/plans/${id}/rating-tables`, body: { effectiveFrom: rt.effectiveFrom, ageBands: bands, memberFactors: JSON.parse(rt.memberFactors),
        loadings: JSON.parse(rt.loadings), discounts: JSON.parse(rt.discounts), minPremium: rt.minPremium, notes: rt.notes || null } }, { onSuccess: () => setOpen(false) });
    } catch {
      setFormError("Member factors, loadings and discounts must be valid JSON objects.");
    }
  };
  if (isLoading) return <Loading />;
  if (!p) return <ErrorState message={errorMessage(error)} />;
  return (
    <>
      <PageHeader title={p.name} subtitle={`${p.code} · ${label(p.planType)}`} actions={<>
        <Button variant="secondary" onClick={() => navigate(`/products/${p.id}/edit`)}>Edit details</Button>
        <Button variant={p.isActive ? "danger" : "primary"} loading={act.isPending} onClick={() => act.mutate({ path: `/plans/${p.id}/${p.isActive ? "deactivate" : "activate"}` })}>
          {p.isActive ? "Deactivate" : "Activate"}</Button></>} />
      {p.isIllustrative && <div className="mb-4"><Alert tone="amber">Illustrative plan with synthetic rates.</Alert></div>}
      <div className="grid gap-6 lg:grid-cols-3">
        <Card title="Plan" className="lg:col-span-1">
          <div className="space-y-2 text-sm">
            <p>{p.description}</p>
            <p>Ages {p.minEntryAge}-{p.maxEntryAge} · up to {p.maxMembers} member(s)</p>
            <p>Sum insured: {p.sumInsuredOptions.map((s) => `₹${lakhs(s)}`).join(", ")}</p>
            <p>Status: <StatusBadge status={p.isActive ? "ACTIVE" : "DRAFT"} /></p>
          </div>
        </Card>
        <Card title="Rating tables (versioned)" className="lg:col-span-2" actions={<Button onClick={startNew}>New version</Button>}>
          {(tables.data ?? []).map((t) => (
            <div key={t.id} className="mb-4 rounded-lg ring-1 ring-slate-200">
              <div className="flex items-center justify-between bg-slate-50 px-3 py-2 text-sm">
                <span className="font-medium">Version {t.version} · effective {date(t.effectiveFrom)}</span>{t.isActive ? <Badge tone="green">In use</Badge> : <Badge>Superseded</Badge>}
              </div>
              <div className="grid gap-4 p-3 text-sm sm:grid-cols-2">
                <table className="text-left"><thead><tr className="text-slate-500"><th>Age band</th><th>Rate / ₹1 lakh</th></tr></thead>
                  <tbody>{t.ageBands.map((b) => <tr key={b.minAge}><td>{b.minAge}-{b.maxAge}</td><td>{inr(b.ratePerLakh)}</td></tr>)}</tbody></table>
                <div className="space-y-1 text-slate-700">
                  <p>Member factors: {Object.entries(t.memberFactors).map(([k, v]) => `${k}:${v}`).join(", ")}</p>
                  <p>Loadings: {Object.entries(t.loadings).map(([k, v]) => `${k} ${v}%`).join(", ") || "-"}</p>
                  <p>Discounts: {Object.entries(t.discounts).map(([k, v]) => `${k} ${v}%`).join(", ") || "-"}</p>
                  <p>Minimum premium: {inr(t.minPremium)}</p>
                  {t.notes && <p className="text-xs text-slate-500">{t.notes}</p>}
                </div>
              </div>
            </div>
          ))}
          {!tables.data?.length && <p className="text-sm text-slate-500">No rating table yet. Add one before activating the plan.</p>}
        </Card>
      </div>
      <Modal open={open} title="Publish new rating version" onClose={() => setOpen(false)} footer={<Button loading={add.isPending} onClick={publish}>Publish</Button>}>
        <p className="mb-3 text-sm text-slate-600">Publishing makes this version active immediately for new quotes. Existing quotes keep the version they used.</p>
        <Input label="Effective from" type="date" value={rt.effectiveFrom} onChange={(e) => setRt({ ...rt, effectiveFrom: e.target.value })} />
        <h3 className="mb-2 mt-4 text-sm font-semibold">Age bands</h3>
        {bands.map((b, i) => (
          <div key={i} className="mb-2 grid grid-cols-[1fr_1fr_1fr_auto] items-end gap-2">
            <Input label="Min age" type="number" value={b.minAge} onChange={(e) => setBands(bands.map((x, j) => (j === i ? { ...x, minAge: Number(e.target.value) } : x)))} />
            <Input label="Max age" type="number" value={b.maxAge} onChange={(e) => setBands(bands.map((x, j) => (j === i ? { ...x, maxAge: Number(e.target.value) } : x)))} />
            <Input label="Rate/lakh" type="number" value={b.ratePerLakh} onChange={(e) => setBands(bands.map((x, j) => (j === i ? { ...x, ratePerLakh: e.target.value } : x)))} />
            <Button variant="ghost" onClick={() => setBands(bands.filter((_, j) => j !== i))}>×</Button>
          </div>
        ))}
        <Button variant="secondary" onClick={() => setBands([...bands, { minAge: (bands.at(-1)?.maxAge ?? 17) + 1, maxAge: (bands.at(-1)?.maxAge ?? 17) + 10, ratePerLakh: "0" }])}>Add band</Button>
        <div className="mt-4 grid gap-3">
          <Input label='Member factors (JSON, e.g. {"1": 1, "2": 1.6})' value={rt.memberFactors} onChange={(e) => setRt({ ...rt, memberFactors: e.target.value })} />
          <Input label="Loadings % (JSON)" value={rt.loadings} onChange={(e) => setRt({ ...rt, loadings: e.target.value })} />
          <Input label="Discounts % (JSON)" value={rt.discounts} onChange={(e) => setRt({ ...rt, discounts: e.target.value })} />
          <Input label="Minimum premium (₹)" type="number" value={rt.minPremium} onChange={(e) => setRt({ ...rt, minPremium: e.target.value })} />
          <Textarea label="Notes / approval reference" value={rt.notes} onChange={(e) => setRt({ ...rt, notes: e.target.value })} />
        </div>
        {formError && <div className="mt-3"><Alert tone="red">{formError}</Alert></div>}
      </Modal>
    </>
  );
}
