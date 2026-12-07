import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { DocumentList } from "../components/documents";
import { KYC_REC_TONE, KycCheckPanel } from "../components/kyc-check";
import { Input, Select, Textarea } from "../components/ui/form";
import { ConfirmDialog, Modal } from "../components/ui/overlay";
import { DataTable, Pagination } from "../components/ui/table";
import { Badge, Button, Card, DescriptionList, ErrorState, Loading, PageHeader, StatusBadge } from "../components/ui/ui";
import { useAction } from "../lib/actions";
import { errorMessage } from "../lib/api";
import { useAuth } from "../lib/auth";
import { date, dateTime, label, lakhs } from "../lib/format";
import { useGet } from "../lib/hooks";
import { can } from "../lib/permissions";
import type { ApplicationSummary, Customer, CustomerSummary, Page, Policy } from "../lib/types";

export function CustomersPage() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [q, setQ] = useState(params.get("q") ?? "");
  const page = Number(params.get("page") ?? 1);
  const kyc = params.get("kycStatus") ?? "";
  const { data, isLoading } = useGet<Page<CustomerSummary>>(["customers"], "/customers", { q: params.get("q") || undefined, kycStatus: kyc || undefined, page, pageSize: 20 });
  const set = (patch: Record<string, string>) => setParams({ ...Object.fromEntries(params), page: "1", ...patch });
  return (
    <>
      <PageHeader title="Customers" />
      <form className="mb-4 grid gap-3 sm:grid-cols-[1fr_14rem_auto]" onSubmit={(e) => { e.preventDefault(); set({ q }); }}>
        <Input label="Search" placeholder="Name, email or phone" value={q} onChange={(e) => setQ(e.target.value)} />
        <Select label="KYC status" value={kyc} placeholder="Any" onChange={(e) => set({ kycStatus: e.target.value })}
          options={["NOT_SUBMITTED", "PENDING", "RESUBMISSION_REQUIRED", "VERIFIED", "REJECTED"].map((v) => ({ value: v, label: label(v) }))} />
        <div className="flex items-end"><Button type="submit" variant="secondary">Search</Button></div>
      </form>
      {isLoading ? <Loading /> : (
        <DataTable<CustomerSummary> rows={data?.items ?? []} onRowClick={(c) => navigate(`/customers/${c.id}`)} columns={[
          { header: "Customer", cell: (c) => <><p className="font-medium">{c.fullName}</p><p className="text-xs text-slate-500">{c.email}</p></> },
          { header: "Phone", cell: (c) => c.phone ?? "-" },
          { header: "KYC", cell: (c) => <StatusBadge status={c.kycStatus} /> },
          { header: "AI check", cell: (c) => c.kycAiRecommendation ? (
            <span className="flex flex-wrap gap-1"><Badge tone={KYC_REC_TONE[c.kycAiRecommendation]}>{label(c.kycAiRecommendation)}</Badge>
              {c.kycAiFastTrack && <Badge tone="green">Fast track</Badge>}</span>) : "-" },
          { header: "Account", cell: (c) => <StatusBadge status={c.isActive ? "ACTIVE" : "CANCELLED"} /> },
          { header: "Joined", cell: (c) => date(c.createdAt) },
        ]} />
      )}
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={(p) => set({ page: String(p) })} />}
    </>
  );
}

export function CustomerDetailPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const { data: c, isLoading, error } = useGet<Customer>(["customer", id], `/customers/${id}`);
  const policies = useGet<Page<Policy>>(["policies", "customer", id], "/policies", { customerId: id, pageSize: 50 }, { enabled: can(user?.roles, "policies:read") });
  const apps = useGet<Page<ApplicationSummary>>(["applications", "customer", id], "/applications", { customerId: id, pageSize: 50 }, { enabled: can(user?.roles, "applications:read") });
  const action = useAction("post", "Updated");
  const [reject, setReject] = useState(false);
  const [verify, setVerify] = useState(false);
  const [reason, setReason] = useState("");
  const [verifyNote, setVerifyNote] = useState("");
  const [toggle, setToggle] = useState(false);
  if (isLoading) return <Loading />;
  if (!c) return <ErrorState message={errorMessage(error)} />;
  return (
    <>
      <PageHeader title={c.fullName} subtitle={c.email} actions={can(user?.roles, "customers:manage") &&
        <Button variant={c.isActive ? "danger" : "primary"} onClick={() => setToggle(true)}>{c.isActive ? "Deactivate account" : "Activate account"}</Button>} />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title="Profile">
            <DescriptionList items={[["Phone", c.phone], ["Date of birth", date(c.dateOfBirth)], ["Gender", label(c.gender)], ["Occupation", c.occupation ?? "-"],
              ["Account", <StatusBadge key="a" status={c.isActive ? "ACTIVE" : "CANCELLED"} />], ["Joined", date(c.createdAt)],
              ["Address", c.addresses[0] ? `${c.addresses[0].line1}, ${c.addresses[0].city}, ${c.addresses[0].state} ${c.addresses[0].pincode}` : "-"],
              ["Nominees", c.nominees.map((n) => `${n.fullName} (${n.sharePercent}%)`).join(", ") || "-"]]} />
          </Card>
          <Card title="Policies">
            <ul className="divide-y divide-slate-100 text-sm">
              {(policies.data?.items ?? []).map((p) => <li key={p.id} className="flex justify-between py-2"><Link className="text-brand-700" to={`/policies/${p.id}`}>{p.policyNo} · {p.planName} · ₹{lakhs(p.sumInsured)}</Link><StatusBadge status={p.status} /></li>)}
              {!policies.data?.items.length && <p className="text-slate-500">No policies.</p>}
            </ul>
          </Card>
          <Card title="Applications">
            <ul className="divide-y divide-slate-100 text-sm">
              {(apps.data?.items ?? []).map((a) => <li key={a.id} className="flex justify-between py-2"><Link className="text-brand-700" to={`/applications/${a.id}`}>{a.applicationNo} · {a.planName}</Link><StatusBadge status={a.status} /></li>)}
              {!apps.data?.items.length && <p className="text-slate-500">No applications.</p>}
            </ul>
          </Card>
        </div>
        <Card title="KYC" className="h-fit">
          <div className="space-y-3 text-sm">
            <p className="flex items-center gap-2">Status <StatusBadge status={c.kycStatus} /></p>
            {c.kycIdType && <p>{label(c.kycIdType)} ending {c.kycIdLast4} · submitted {dateTime(c.kycSubmittedAt)}</p>}
            {c.kycRejectionReason && <p className="text-red-700">Rejected: {c.kycRejectionReason}</p>}
            {c.kycResubmitMessage && <p className="whitespace-pre-line text-violet-800">{c.kycResubmitMessage}</p>}
            {c.kycDocumentIds.length > 0 && <DocumentList ids={c.kycDocumentIds} />}
            {["PENDING", "RESUBMISSION_REQUIRED"].includes(c.kycStatus) && can(user?.roles, "kyc:verify") && (
              <div className="flex gap-2">
                <Button onClick={() => { setVerifyNote(""); setVerify(true); }}>Verify KYC</Button>
                <Button variant="secondary" onClick={() => { setReason(""); setReject(true); }}>Reject</Button>
              </div>
            )}
          </div>
        </Card>
      </div>
      {can(user?.roles, "kyc:verify") && (
        <div className="mt-6">
          <KycCheckPanel customerId={c.id} canDecide={can(user?.roles, "kyc:verify")}
            onUseAi={(approve, note) => { if (approve) { setVerifyNote(note); setVerify(true); } else { setReason(note); setReject(true); } }} />
        </div>
      )}
      <Modal open={verify} title="Verify KYC" onClose={() => setVerify(false)} footer={<><Button variant="secondary" onClick={() => setVerify(false)}>Cancel</Button>
        <Button loading={action.isPending} onClick={() => action.mutate({ path: `/customers/${c.id}/kyc/verify`, body: verifyNote.trim() ? { reason: verifyNote.trim() } : {} }, { onSuccess: () => setVerify(false) })}>Verify KYC</Button></>}>
        <Textarea label="Note (required if you disagree with the AI check)" value={verifyNote} onChange={(e) => setVerifyNote(e.target.value)} />
      </Modal>
      <Modal open={reject} title="Reject KYC" onClose={() => setReject(false)} footer={<><Button variant="secondary" onClick={() => setReject(false)}>Cancel</Button>
        <Button variant="danger" disabled={reason.trim().length < 5} loading={action.isPending} onClick={() => action.mutate({ path: `/customers/${c.id}/kyc/reject`, body: { reason } }, { onSuccess: () => setReject(false) })}>Reject KYC</Button></>}>
        <Textarea label="Reason shown to the customer" value={reason} onChange={(e) => setReason(e.target.value)} />
      </Modal>
      <ConfirmDialog open={toggle} title={c.isActive ? "Deactivate account?" : "Activate account?"} danger={c.isActive}
        message={c.isActive ? "The customer will be signed out and unable to log in until reactivated." : "The customer will be able to sign in again."}
        loading={action.isPending} onClose={() => setToggle(false)}
        onConfirm={() => action.mutate({ path: `/users/${c.id}/${c.isActive ? "deactivate" : "activate"}` }, { onSuccess: () => setToggle(false) })} />
    </>
  );
}
