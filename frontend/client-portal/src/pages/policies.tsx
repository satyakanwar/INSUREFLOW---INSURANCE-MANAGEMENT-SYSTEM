import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import { DocumentList } from "../components/documents";
import { Textarea } from "../components/ui/form";
import { Modal } from "../components/ui/overlay";
import { DataTable, Pagination } from "../components/ui/table";
import { useToast } from "../components/ui/toast";
import { Alert, Button, Card, DescriptionList, ErrorState, Loading, PageHeader, StatusBadge, Tabs, Timeline } from "../components/ui/ui";
import { api, errorMessage } from "../lib/api";
import { date, inr, label, lakhs } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { Page, Policy, PolicyHistory, Quote, Renewal } from "../lib/types";
import { Breakdown } from "./plans";

type Filter = "ACTIVE" | "EXPIRED" | "ALL";

export function PoliciesPage() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const filter = (params.get("f") as Filter) || "ACTIVE";
  const [page, setPage] = useState(1);
  const status = filter === "ACTIVE" ? "ACTIVE,PENDING_ACTIVATION,CANCELLATION_REQUESTED" : filter === "EXPIRED" ? "EXPIRED,CANCELLED" : undefined;
  const { data, isLoading } = useGet<Page<Policy>>(["policies", filter], "/policies", { status, page, pageSize: 20 });
  return (
    <>
      <PageHeader title="My policies" />
      <Tabs<Filter> value={filter} onChange={(f) => { setParams({ f }); setPage(1); }} tabs={[{ id: "ACTIVE", label: "Active" }, { id: "EXPIRED", label: "Expired & cancelled" }, { id: "ALL", label: "All" }]} />
      {isLoading ? <Loading /> : (
        <DataTable<Policy>
          rows={data?.items ?? []}
          onRowClick={(p) => navigate(`/policies/${p.id}`)}
          empty="No policies in this view."
          columns={[
            { header: "Policy", cell: (p) => <><p className="font-medium">{p.policyNo}</p><p className="text-xs text-slate-500">{p.planName}</p></> },
            { header: "Cover", cell: (p) => `₹${lakhs(p.sumInsured)}` },
            { header: "Period", cell: (p) => p.startDate ? `${date(p.startDate)} - ${date(p.endDate)}` : "Awaiting activation" },
            { header: "Status", cell: (p) => <StatusBadge status={p.status} /> },
          ]}
        />
      )}
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={setPage} />}
    </>
  );
}

export function PolicyDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const toast = useToast();
  const { data: p, isLoading, error } = useGet<Policy>(["policy", id], `/policies/${id}`);
  const history = useGet<PolicyHistory[]>(["policy-history", id], `/policies/${id}/history`);
  const [renewQuote, setRenewQuote] = useState<Quote | null>(null);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [reason, setReason] = useState("");
  const quoteRenewal = useMutation({
    mutationFn: async () => (await api.post<Quote>("/quotes/renewal", { policyId: id })).data,
    onSuccess: setRenewQuote,
    onError: (e) => toast(errorMessage(e), "error"),
  });
  const renew = useMutation({
    mutationFn: async () => (await api.post<Renewal>(`/policies/${id}/renew`, { quoteId: renewQuote?.id })).data,
    onSuccess: (r) => navigate(`/pay/RENEWAL/${r.id}`),
    onError: (e) => toast(errorMessage(e), "error"),
  });
  const cancel = useMutation({
    mutationFn: async () => (await api.post(`/policies/${id}/cancellation`, { reason })).data,
    onSuccess: () => { toast("Cancellation requested"); setCancelOpen(false); qc.invalidateQueries({ queryKey: ["policy", id] }); },
    onError: (e) => toast(errorMessage(e), "error"),
  });
  if (isLoading) return <Loading />;
  if (!p) return <ErrorState message={errorMessage(error)} />;
  return (
    <>
      <PageHeader title={p.policyNo} subtitle={p.planName}
        actions={<>
          {p.pendingRenewalId && <Button onClick={() => navigate(`/pay/RENEWAL/${p.pendingRenewalId}`)}>Complete renewal payment</Button>}
          {p.renewalOpen && !p.pendingRenewalId && <Button loading={quoteRenewal.isPending} onClick={() => quoteRenewal.mutate()}>Renew policy</Button>}
          {["ACTIVE", "PENDING_ACTIVATION"].includes(p.status) && <Button variant="secondary" onClick={() => setCancelOpen(true)}>Request cancellation</Button>}
        </>} />
      {p.status === "PENDING_ACTIVATION" && <div className="mb-4"><Alert tone="amber">Payment received. Your policy activates as soon as your KYC is verified.</Alert></div>}
      {p.cancellation && <div className="mb-4"><Alert tone={p.cancellation.status === "REJECTED" ? "blue" : "amber"}>Cancellation {p.cancellation.status.toLowerCase()}{p.cancellation.refundAmount ? ` · refund ${inr(p.cancellation.refundAmount)}` : ""}{p.cancellation.decisionNote ? ` · ${p.cancellation.decisionNote}` : ""}</Alert></div>}
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title="Coverage">
            <DescriptionList items={[["Status", <StatusBadge key="s" status={p.status} />], ["Sum insured", inr(p.sumInsured, true)], ["Remaining this year", inr(p.remainingSumInsured, true)],
              ["Policy period", p.startDate ? `${date(p.startDate)} - ${date(p.endDate)}` : "Starts on activation"], ["Term", String(p.currentTermNo)],
              ["Nominee", p.nominee ? `${p.nominee.fullName} (${label(p.nominee.relationship)})` : "-"]]} />
          </Card>
          <Card title="Insured members">
            <ul className="divide-y divide-slate-100 text-sm">{p.members.map((m) => <li key={m.memberId} className="py-2">{m.fullName} · {label(m.relationship)} · born {date(m.dateOfBirth)}</li>)}</ul>
          </Card>
          <Card title="Policy documents"><DocumentList relatedEntityId={p.id} category="POLICY" /></Card>
          <Card title="Premium history">
            <ul className="divide-y divide-slate-100 text-sm">{p.terms.map((t) => <li key={t.termNo} className="flex justify-between py-2"><span>Term {t.termNo}: {date(t.startDate)} - {date(t.endDate)}</span><span>{inr(t.premiumTotal)}</span></li>)}</ul>
          </Card>
        </div>
        <Card title="Policy history" className="h-fit">
          <Timeline items={(history.data ?? []).map((h) => ({ title: label(h.action), subtitle: h.actorRole ? label(h.actorRole) : undefined, at: h.at }))} />
        </Card>
      </div>
      <Modal open={Boolean(renewQuote)} title="Renewal premium" onClose={() => setRenewQuote(null)}
        footer={<><Button variant="secondary" onClick={() => setRenewQuote(null)}>Not now</Button><Button loading={renew.isPending} onClick={() => renew.mutate()}>Continue to payment</Button></>}>
        {renewQuote && <Breakdown quote={renewQuote} />}
      </Modal>
      <Modal open={cancelOpen} title="Request cancellation" onClose={() => setCancelOpen(false)}
        footer={<><Button variant="secondary" onClick={() => setCancelOpen(false)}>Keep policy</Button><Button variant="danger" disabled={reason.trim().length < 5} loading={cancel.isPending} onClick={() => cancel.mutate()}>Submit request</Button></>}>
        <p className="mb-3 text-sm text-slate-600">Within the free-look period you receive a full refund. After that, refunds are pro-rata for unexpired days if no claim was approved this term.</p>
        <Textarea label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} />
      </Modal>
    </>
  );
}
