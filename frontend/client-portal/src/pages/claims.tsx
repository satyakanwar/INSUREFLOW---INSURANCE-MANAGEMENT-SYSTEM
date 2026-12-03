import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { DocumentList, DocumentUploader } from "../components/documents";
import { Input, Select, Textarea } from "../components/ui/form";
import { DataTable, Pagination } from "../components/ui/table";
import { useToast } from "../components/ui/toast";
import { Alert, Button, Card, DescriptionList, EmptyState, ErrorState, Loading, PageHeader, StatusBadge, Timeline } from "../components/ui/ui";
import { api, errorMessage } from "../lib/api";
import { date, inr, label } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { Claim, ClaimSummary, DocumentInfo, Page, Policy } from "../lib/types";

export function ClaimsPage() {
  const navigate = useNavigate();
  const [page, setPage] = useState(1);
  const { data, isLoading } = useGet<Page<ClaimSummary>>(["claims", "list"], "/claims", { page, pageSize: 20 });
  if (isLoading) return <Loading />;
  return (
    <>
      <PageHeader title="Claims" actions={<Link to="/claims/new" className="inline-flex min-h-10 items-center rounded-lg bg-brand-700 px-4 text-sm font-medium text-white">New claim</Link>} />
      <DataTable<ClaimSummary>
        rows={data?.items ?? []}
        onRowClick={(c) => navigate(`/claims/${c.id}`)}
        empty="No claims yet."
        columns={[
          { header: "Claim", cell: (c) => <><p className="font-medium">{c.claimNo}</p><p className="text-xs text-slate-500">{c.policyNo}</p></> },
          { header: "Patient", cell: (c) => c.memberName },
          { header: "Incident", cell: (c) => date(c.incidentDate) },
          { header: "Claimed", cell: (c) => inr(c.claimedAmount) },
          { header: "Approved", cell: (c) => inr(c.approvedAmount) },
          { header: "Status", cell: (c) => <StatusBadge status={c.status} /> },
        ]}
      />
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={setPage} />}
    </>
  );
}

interface DocumentChecklist { claimType: string; required: { key: string; label: string; hint: string }[]; optional: { key: string; label: string }[] }

/** Documents to upload for the chosen claim type (BR-CL-07). Missing or unreadable ones delay the claim. */
function ClaimChecklist({ claimType }: { claimType: string }) {
  const { data } = useGet<DocumentChecklist>(["claim-checklist", claimType], "/claims/document-checklist", { claimType }, { staleTime: 3_600_000 });
  if (!data) return null;
  return (
    <div className="mt-4 rounded-lg bg-slate-50 p-3 text-sm">
      <p className="font-medium">Documents needed for a {label(claimType).toLowerCase()} claim</p>
      <ul className="mt-1 list-disc pl-5">{data.required.map((r) => <li key={r.key}><span className="font-medium">{r.label}</span> <span className="text-slate-600">- {r.hint}</span></li>)}</ul>
      {data.optional.length > 0 && <p className="mt-1 text-slate-600">Helpful if you have them: {data.optional.map((o) => o.label).join(", ")}.</p>}
      <p className="mt-1 text-slate-600">Upload clear PDFs or photos (one document per file). We check them automatically and will ask if anything is missing or unreadable.</p>
    </div>
  );
}

export function NewClaimPage() {
  const navigate = useNavigate();
  const policies = useGet<Page<Policy>>(["policies", "active"], "/policies", { status: "ACTIVE", pageSize: 50 });
  const [policyId, setPolicyId] = useState("");
  const [form, setForm] = useState({ memberId: "", claimType: "HOSPITALISATION", incidentDate: "", admissionDate: "", dischargeDate: "", hospitalName: "", diagnosisSummary: "", claimedAmount: "" });
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  const policy = policies.data?.items.find((p) => p.id === policyId);
  const submit = useMutation({
    mutationFn: async () => (await api.post<Claim>("/claims", { ...form, policyId, admissionDate: form.admissionDate || null, dischargeDate: form.dischargeDate || null, documentIds: docs.map((d) => d.id) })).data,
    onSuccess: (c) => navigate(`/claims/${c.id}`),
    onError: (e) => setError(errorMessage(e)),
  });
  if (policies.isLoading) return <Loading />;
  if (!policies.data?.items.length) return <EmptyState title="No active policy" description="You can submit a claim on an active policy." action={<Link to="/plans" className="text-brand-700">Browse plans</Link>} />;
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  const valid = policyId && form.memberId && form.incidentDate && form.hospitalName.length >= 2 && form.diagnosisSummary.length >= 5 && Number(form.claimedAmount) > 0 && docs.length > 0;
  return (
    <>
      <PageHeader title="Submit a claim" subtitle="Reimbursement claim. Keep your hospital bills, discharge summary and prescriptions ready." />
      <Card>
        <div className="grid gap-4 sm:grid-cols-2">
          <Select label="Policy" required placeholder="Select an active policy" value={policyId} onChange={(e) => { setPolicyId(e.target.value); setForm({ ...form, memberId: "" }); }}
            options={policies.data.items.map((p) => ({ value: p.id, label: `${p.policyNo} · ${p.planName}` }))} />
          <Select label="Patient" required placeholder={policy ? "Select member" : "Choose a policy first"} value={form.memberId} onChange={set("memberId")}
            options={(policy?.members ?? []).map((m) => ({ value: m.memberId, label: `${m.fullName} (${label(m.relationship)})` }))} />
          <Select label="Claim type" value={form.claimType} onChange={set("claimType")} options={["HOSPITALISATION", "DAY_CARE", "CRITICAL_ILLNESS", "OTHER"].map((v) => ({ value: v, label: label(v) }))} />
          <Input label="Incident date" type="date" required value={form.incidentDate} onChange={set("incidentDate")} />
          <Input label="Admission date" type="date" value={form.admissionDate} onChange={set("admissionDate")} />
          <Input label="Discharge date" type="date" value={form.dischargeDate} onChange={set("dischargeDate")} />
          <Input label="Hospital name and city" required value={form.hospitalName} onChange={set("hospitalName")} />
          <Input label="Claimed amount (₹)" type="number" min={1} required value={form.claimedAmount} onChange={set("claimedAmount")}
            hint={policy ? `Remaining cover: ${inr(policy.remainingSumInsured, true)}` : undefined} />
          <div className="sm:col-span-2"><Textarea label="Diagnosis and treatment summary" required value={form.diagnosisSummary} onChange={set("diagnosisSummary")} /></div>
        </div>
        <ClaimChecklist claimType={form.claimType} />
        <div className="mt-4">
          <DocumentUploader category="CLAIM" label="Upload bills / discharge summary" onUploaded={(d) => setDocs((x) => [...x, d])} />
          {docs.length > 0 && <ul className="mt-2 text-sm">{docs.map((d) => <li key={d.id}>✓ {d.originalFilename}</li>)}</ul>}
        </div>
        {error && <div className="mt-4"><Alert tone="red">{error}</Alert></div>}
        <Button className="mt-4" disabled={!valid} loading={submit.isPending} onClick={() => submit.mutate()}>Submit claim</Button>
      </Card>
    </>
  );
}

export function ClaimDetailPage() {
  const { id } = useParams();
  const qc = useQueryClient();
  const toast = useToast();
  const { data: c, isLoading, error } = useGet<Claim>(["claim", id], `/claims/${id}`);
  const [response, setResponse] = useState("");
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const respond = useMutation({
    mutationFn: async () => (await api.post(`/claims/${id}/respond`, { response, documentIds: docs.map((d) => d.id) })).data,
    onSuccess: () => { toast("Response sent"); setResponse(""); setDocs([]); qc.invalidateQueries({ queryKey: ["claim", id] }); },
    onError: (e) => toast(errorMessage(e), "error"),
  });
  if (isLoading) return <Loading />;
  if (!c) return <ErrorState message={errorMessage(error)} />;
  const open = c.infoRequests.find((r) => r.status === "OPEN");
  return (
    <>
      <PageHeader title={`Claim ${c.claimNo}`} subtitle={`${c.policyNo} · ${c.memberName}`} />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          {open && (
            <Card title="Information requested">
              <p className="mb-3 rounded-lg bg-violet-50 p-3 text-sm text-violet-900">{open.message}</p>
              <Textarea label="Your response" value={response} onChange={(e) => setResponse(e.target.value)} />
              <div className="mt-3"><DocumentUploader category="CLAIM" relatedEntityType="CLAIM" relatedEntityId={c.id} onUploaded={(d) => setDocs((x) => [...x, d])} /></div>
              <Button className="mt-3" disabled={response.trim().length < 2} loading={respond.isPending} onClick={() => respond.mutate()}>Send response</Button>
            </Card>
          )}
          <Card title="Claim details">
            <DescriptionList items={[["Status", <StatusBadge key="s" status={c.status} />], ["Type", label(c.claimType)], ["Incident", date(c.incidentDate)],
              ["Hospital", c.hospitalName], ["Claimed", inr(c.claimedAmount)], ["Approved", inr(c.approvedAmount)],
              ["Decision note", c.decisionReason ?? "-"], ["Settlement", c.settlementReference ? `${inr(c.settledAmount)} on ${date(c.settledOn)} (ref ${c.settlementReference})` : "-"]]} />
          </Card>
          <Card title="Documents"><DocumentList ids={c.documentIds} /></Card>
        </div>
        <Card title="Progress" className="h-fit">
          <Timeline items={c.history.map((h) => ({ title: label(h.toStatus), subtitle: h.actorRole ? label(h.actorRole) : undefined, at: h.at, note: h.note }))} />
        </Card>
      </div>
    </>
  );
}
