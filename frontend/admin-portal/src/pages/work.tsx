import { useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { ClaimAiAnalysisPanel } from "../components/claim-ai-analysis";
import { ClaimAssessmentPanel } from "../components/claim-assessment";
import { DocumentList } from "../components/documents";
import { Checkbox, Input, Select, Textarea } from "../components/ui/form";
import { Modal } from "../components/ui/overlay";
import { DataTable, Pagination } from "../components/ui/table";
import { Alert, Button, Card, DescriptionList, ErrorState, Loading, PageHeader, StatusBadge, Tabs, Timeline } from "../components/ui/ui";
import { useAction } from "../lib/actions";
import { downloadFile, errorMessage } from "../lib/api";
import { useAuth } from "../lib/auth";
import { date, dateTime, inr, label, lakhs } from "../lib/format";
import { useGet } from "../lib/hooks";
import { can } from "../lib/permissions";
import { useStaff } from "../lib/staff";
import type { Application, ApplicationSummary, Claim, ClaimSummary, Page, Payment, Policy, PolicyHistory, Refund } from "../lib/types";

function useListParams() {
  const [params, setParams] = useSearchParams();
  const set = (patch: Record<string, string>) => setParams({ ...Object.fromEntries(params), page: "1", ...patch });
  return { params, set, page: Number(params.get("page") ?? 1) };
}

function ReasonModal({ open, title, label: l, confirm, danger, onClose, onSubmit, loading, extra, initial }:
  { open: boolean; title: string; label: string; confirm: string; danger?: boolean; loading?: boolean; onClose: () => void; onSubmit: (text: string) => void; extra?: React.ReactNode; initial?: string }) {
  const [text, setText] = useState("");
  useEffect(() => { if (open) setText(initial ?? ""); }, [open, initial]);
  return (
    <Modal open={open} title={title} onClose={onClose} footer={<><Button variant="secondary" onClick={onClose}>Cancel</Button>
      <Button variant={danger ? "danger" : "primary"} disabled={text.trim().length < 5} loading={loading} onClick={() => onSubmit(text)}>{confirm}</Button></>}>
      {extra}
      <Textarea label={l} value={text} onChange={(e) => setText(e.target.value)} />
    </Modal>
  );
}

// ---------------------------------------------------------------- applications
export function ApplicationsPage() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { name } = useStaff();
  const { params, set, page } = useListParams();
  const status = params.get("status") ?? "SUBMITTED,UNDER_REVIEW,INFO_REQUESTED";
  const mine = params.get("mine") === "1";
  const { data, isLoading } = useGet<Page<ApplicationSummary>>(["applications"], "/applications",
    { status: status || undefined, assignedTo: mine ? user?.id : undefined, q: params.get("q") || undefined, page, pageSize: 20 });
  return (
    <>
      <PageHeader title="Applications" subtitle="Underwriting queue" />
      <div className="mb-4 grid gap-3 sm:grid-cols-[16rem_1fr_auto]">
        <Select label="Status" value={status} onChange={(e) => set({ status: e.target.value })} options={[
          { value: "SUBMITTED,UNDER_REVIEW,INFO_REQUESTED", label: "Open (needs action)" }, { value: "SUBMITTED", label: "New" }, { value: "UNDER_REVIEW", label: "Under review" },
          { value: "INFO_REQUESTED", label: "Waiting for customer" }, { value: "APPROVED", label: "Approved (unpaid)" }, { value: "CONVERTED", label: "Converted to policy" },
          { value: "REJECTED", label: "Rejected" }, { value: "", label: "All" }]} />
        <Input label="Search" placeholder="Application no. or plan" defaultValue={params.get("q") ?? ""} onKeyDown={(e) => e.key === "Enter" && set({ q: (e.target as HTMLInputElement).value })} />
        <div className="flex items-end pb-2"><Checkbox label="Assigned to me" checked={mine} onChange={(e) => set({ mine: e.target.checked ? "1" : "" })} /></div>
      </div>
      {isLoading ? <Loading /> : (
        <DataTable<ApplicationSummary> rows={data?.items ?? []} onRowClick={(a) => navigate(`/applications/${a.id}`)} columns={[
          { header: "Application", cell: (a) => <><p className="font-medium">{a.applicationNo}</p><p className="text-xs text-slate-500">{a.proposer.fullName}</p></> },
          { header: "Plan", cell: (a) => a.planName },
          { header: "Cover", cell: (a) => `₹${lakhs(a.sumInsured)}` },
          { header: "Premium", cell: (a) => inr(a.premiumTotal) },
          { header: "Submitted", cell: (a) => dateTime(a.submittedAt) },
          { header: "Underwriter", cell: (a) => name(a.assignedUnderwriterId) },
          { header: "Status", cell: (a) => <StatusBadge status={a.status} /> },
        ]} />
      )}
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={(p) => set({ page: String(p) })} />}
    </>
  );
}

export function ApplicationDetailPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const { staff, name } = useStaff();
  const { data: a, isLoading, error } = useGet<Application>(["application", id], `/applications/${id}`);
  const act = useAction("post", "Application updated");
  const [modal, setModal] = useState<"" | "info" | "reject" | "approve" | "assign">("");
  const [assignee, setAssignee] = useState("");
  if (isLoading) return <Loading />;
  if (!a) return <ErrorState message={errorMessage(error)} />;
  const isMine = a.assignedUnderwriterId === user?.id;
  const isAdmin = user?.roles.some((r) => r === "ADMIN" || r === "SUPER_ADMIN");
  const canDecide = can(user?.roles, "applications:decide") && (isMine || isAdmin);
  const open = ["SUBMITTED", "UNDER_REVIEW", "INFO_REQUESTED"].includes(a.status);
  const post = (path: string, body?: unknown) => act.mutate({ path: `/applications/${a.id}/${path}`, body }, { onSuccess: () => setModal("") });
  return (
    <>
      <PageHeader title={`Application ${a.applicationNo}`} subtitle={`${a.proposer.fullName} · ${a.planName}`} actions={<>
        {open && can(user?.roles, "applications:decide") && !isMine && <Button variant="secondary" loading={act.isPending} onClick={() => post("assign", {})}>Assign to me</Button>}
        {open && can(user?.roles, "applications:assign") && <Button variant="secondary" onClick={() => setModal("assign")}>Assign...</Button>}
        {a.status === "UNDER_REVIEW" && canDecide && <>
          <Button variant="secondary" onClick={() => setModal("info")}>Request information</Button>
          <Button variant="danger" onClick={() => setModal("reject")}>Reject</Button>
          <Button onClick={() => setModal("approve")}>Approve</Button>
        </>}
      </>} />
      {a.status === "UNDER_REVIEW" && !canDecide && <div className="mb-4"><Alert tone="amber">Assigned to {name(a.assignedUnderwriterId)}. Only the assigned underwriter or an admin can decide.</Alert></div>}
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title="Summary">
            <DescriptionList items={[["Status", <StatusBadge key="s" status={a.status} />], ["Underwriter", name(a.assignedUnderwriterId)], ["Sum insured", `₹${lakhs(a.sumInsured)}`],
              ["Premium", inr(a.premiumTotal)], ["Proposer", `${a.proposer.fullName} · ${a.proposer.email}`], ["Customer", <Link key="c" to={`/customers/${a.customerId}`} className="text-brand-700">View profile</Link>],
              ["Nominee", a.nominee ? `${a.nominee.fullName} (${label(a.nominee.relationship)})` : "-"], ["Decision", a.decisionReason ?? "-"]]} />
          </Card>
          <Card title="Members and health declarations">
            <div className="space-y-3">
              {a.members.map((m) => (
                <div key={m.memberId} className="rounded-lg bg-slate-50 p-3 text-sm">
                  <p className="font-medium">{m.fullName} · {label(m.relationship)} · {label(m.gender)} · born {date(m.dateOfBirth)}</p>
                  <p className="text-slate-600">Height {m.heightCm ?? "-"} cm · weight {m.weightKg ?? "-"} kg · smoker {m.smoker ? "yes" : "no"} · pre-existing {m.preExisting ? "yes" : "no"}</p>
                  {m.medicalHistory && <p className="mt-1 text-slate-800">Declared: {m.medicalHistory}</p>}
                </div>
              ))}
            </div>
          </Card>
          <Card title="Quotation">
            <ul className="divide-y divide-slate-100 text-sm">{a.quoteSnapshot.breakdown.map((b, i) => <li key={i} className="flex justify-between py-1.5"><span>{b.label}</span><span>{inr(b.amount)}</span></li>)}</ul>
            <p className="mt-2 text-xs text-slate-500">{a.quoteSnapshot.quoteNo} · rating v{a.quoteSnapshot.ratingVersion}</p>
          </Card>
          {a.infoRequests.length > 0 && (
            <Card title="Information requests">
              {a.infoRequests.map((r) => <div key={r.id} className="mb-3 text-sm"><p className="font-medium">Q: {r.message}</p><p className="text-slate-700">A: {r.response ?? <em>waiting for customer</em>}</p></div>)}
            </Card>
          )}
          <Card title="Documents"><DocumentList ids={a.documentIds} /></Card>
        </div>
        <Card title="Timeline" className="h-fit"><Timeline items={a.timeline.map((t) => ({ title: label(t.action), subtitle: t.actorRole ? label(t.actorRole) : undefined, at: t.at, note: t.note }))} /></Card>
      </div>
      <ReasonModal open={modal === "info"} title="Request more information" label="Message to the customer" confirm="Send request" loading={act.isPending} onClose={() => setModal("")} onSubmit={(t) => post("request-info", { message: t })} />
      <ReasonModal open={modal === "reject"} title="Reject application" label="Reason (shared with the customer)" confirm="Reject" danger loading={act.isPending} onClose={() => setModal("")} onSubmit={(t) => post("decision", { decision: "REJECT", reason: t })} />
      <ReasonModal open={modal === "approve"} title="Approve application" label="Underwriting note" confirm="Approve" loading={act.isPending} onClose={() => setModal("")} onSubmit={(t) => post("decision", { decision: "APPROVE", reason: t })}
        extra={<p className="mb-3 text-sm text-slate-600">The customer gets 15 days to pay {inr(a.premiumTotal)}. The policy activates after payment and KYC verification.</p>} />
      <Modal open={modal === "assign"} title="Assign underwriter" onClose={() => setModal("")} footer={<Button disabled={!assignee} loading={act.isPending} onClick={() => post("assign", { underwriterId: assignee })}>Assign</Button>}>
        <Select label="Underwriter" placeholder="Select" value={assignee} onChange={(e) => setAssignee(e.target.value)}
          options={staff.filter((s) => s.roles.some((r) => ["UNDERWRITER", "ADMIN", "SUPER_ADMIN"].includes(r)) && s.isActive).map((s) => ({ value: s.id, label: `${s.fullName} (${s.roles.map(label).join(", ")})` }))} />
      </Modal>
    </>
  );
}

// ---------------------------------------------------------------- policies
export function PoliciesPage() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { params, set, page } = useListParams();
  const job = useAction("post", "Daily job completed");
  const { data, isLoading } = useGet<Page<Policy>>(["policies"], "/policies", { status: params.get("status") || undefined, q: params.get("q") || undefined, page, pageSize: 20 });
  return (
    <>
      <PageHeader title="Policies" actions={can(user?.roles, "policies:manage") && <Button variant="secondary" loading={job.isPending} onClick={() => job.mutate({ path: "/policies/jobs/run-daily" })}>Run expiry & renewal reminders now</Button>} />
      <div className="mb-4 grid gap-3 sm:grid-cols-[16rem_1fr]">
        <Select label="Status" value={params.get("status") ?? ""} placeholder="All" onChange={(e) => set({ status: e.target.value })}
          options={["ACTIVE", "PENDING_ACTIVATION", "CANCELLATION_REQUESTED", "CANCELLED", "EXPIRED"].map((v) => ({ value: v, label: label(v) }))} />
        <Input label="Search" placeholder="Policy no. or plan" defaultValue={params.get("q") ?? ""} onKeyDown={(e) => e.key === "Enter" && set({ q: (e.target as HTMLInputElement).value })} />
      </div>
      {isLoading ? <Loading /> : (
        <DataTable<Policy> rows={data?.items ?? []} onRowClick={(p) => navigate(`/policies/${p.id}`)} columns={[
          { header: "Policy", cell: (p) => <><p className="font-medium">{p.policyNo}</p><p className="text-xs text-slate-500">{p.proposer.fullName}</p></> },
          { header: "Plan", cell: (p) => p.planName },
          { header: "Cover", cell: (p) => `₹${lakhs(p.sumInsured)}` },
          { header: "Period", cell: (p) => p.startDate ? `${date(p.startDate)} - ${date(p.endDate)}` : "-" },
          { header: "Status", cell: (p) => <StatusBadge status={p.status} /> },
        ]} />
      )}
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={(p) => set({ page: String(p) })} />}
    </>
  );
}

export function PolicyDetailPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const { data: p, isLoading, error } = useGet<Policy>(["policy", id], `/policies/${id}`);
  const history = useGet<PolicyHistory[]>(["policy-history", id], `/policies/${id}/history`);
  const act = useAction("post", "Cancellation decided");
  const [modal, setModal] = useState<"" | "approve" | "reject">("");
  if (isLoading) return <Loading />;
  if (!p) return <ErrorState message={errorMessage(error)} />;
  const decide = (approve: boolean, note: string) => act.mutate({ path: `/policies/${p.id}/cancellation/decision`, body: { approve, note } }, { onSuccess: () => setModal("") });
  return (
    <>
      <PageHeader title={p.policyNo} subtitle={`${p.proposer.fullName} · ${p.planName}`} actions={p.status === "CANCELLATION_REQUESTED" && can(user?.roles, "policies:manage") && <>
        <Button variant="secondary" onClick={() => setModal("reject")}>Reject cancellation</Button><Button variant="danger" onClick={() => setModal("approve")}>Approve cancellation</Button></>} />
      {p.cancellation && <div className="mb-4"><Alert tone="amber">Cancellation {p.cancellation.status.toLowerCase()}: "{p.cancellation.reason}"{p.cancellation.refundAmount ? ` · refund ${inr(p.cancellation.refundAmount)}` : ""}</Alert></div>}
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title="Policy">
            <DescriptionList items={[["Status", <StatusBadge key="s" status={p.status} />], ["Customer", <Link key="c" className="text-brand-700" to={`/customers/${p.customerId}`}>{p.proposer.fullName}</Link>],
              ["Sum insured", inr(p.sumInsured, true)], ["Remaining", inr(p.remainingSumInsured, true)], ["Claims approved (term)", inr(p.claimsApprovedTotal)],
              ["Period", p.startDate ? `${date(p.startDate)} - ${date(p.endDate)}` : "Awaiting activation"], ["Term", String(p.currentTermNo)], ["Application", <Link key="a" className="text-brand-700" to={`/applications/${p.applicationId}`}>View</Link>]]} />
          </Card>
          <Card title="Members"><ul className="divide-y divide-slate-100 text-sm">{p.members.map((m) => <li key={m.memberId} className="py-2">{m.fullName} · {label(m.relationship)} · born {date(m.dateOfBirth)}</li>)}</ul></Card>
          <Card title="Terms"><ul className="divide-y divide-slate-100 text-sm">{p.terms.map((t) => <li key={t.termNo} className="flex justify-between py-2"><span>Term {t.termNo}: {date(t.startDate)} - {date(t.endDate)}</span><span>{inr(t.premiumTotal)}</span></li>)}</ul></Card>
          <Card title="Documents"><DocumentList relatedEntityId={p.id} category="POLICY" /></Card>
        </div>
        <Card title="History" className="h-fit"><Timeline items={(history.data ?? []).map((h) => ({ title: label(h.action), subtitle: h.actorRole ? label(h.actorRole) : undefined, at: h.at,
          note: Object.entries(h.details).map(([k, v]) => `${k}: ${String(v)}`).join(" · ") || null }))} /></Card>
      </div>
      <ReasonModal open={modal === "approve"} title="Approve cancellation" label="Decision note" confirm="Cancel policy" danger loading={act.isPending} onClose={() => setModal("")} onSubmit={(t) => decide(true, t)}
        extra={<p className="mb-3 text-sm text-slate-600">The refund is calculated automatically (free-look or pro-rata) and issued by the Payment Service.</p>} />
      <ReasonModal open={modal === "reject"} title="Reject cancellation" label="Reason for the customer" confirm="Reject request" loading={act.isPending} onClose={() => setModal("")} onSubmit={(t) => decide(false, t)} />
    </>
  );
}

// ---------------------------------------------------------------- payments
export function PaymentsPage() {
  const { user } = useAuth();
  const { params, set, page } = useListParams();
  const tab = (params.get("tab") as "payments" | "refunds") || "payments";
  const payments = useGet<Page<Payment>>(["payments"], "/payments", { status: params.get("status") || undefined, q: params.get("q") || undefined, page, pageSize: 20 }, { enabled: tab === "payments" });
  const refunds = useGet<Page<Refund>>(["refunds"], "/refunds", { page, pageSize: 20 }, { enabled: tab === "refunds" });
  const [selected, setSelected] = useState<Payment | null>(null);
  const [refund, setRefund] = useState({ amount: "", reason: "" });
  const act = useAction("post", "Refund processed");
  return (
    <>
      <PageHeader title="Payments" />
      <Tabs value={tab} onChange={(t) => set({ tab: t })} tabs={[{ id: "payments", label: "Transactions" }, { id: "refunds", label: "Refunds" }]} />
      {tab === "payments" && <>
        <div className="mb-4 grid gap-3 sm:grid-cols-[16rem_1fr]">
          <Select label="Status" value={params.get("status") ?? ""} placeholder="All" onChange={(e) => set({ status: e.target.value })}
            options={["PENDING", "SUCCEEDED", "FAILED", "PARTIALLY_REFUNDED", "REFUNDED"].map((v) => ({ value: v, label: label(v) }))} />
          <Input label="Search" placeholder="Payment no., order id or description" defaultValue={params.get("q") ?? ""} onKeyDown={(e) => e.key === "Enter" && set({ q: (e.target as HTMLInputElement).value })} />
        </div>
        {payments.isLoading ? <Loading /> : (
          <DataTable<Payment> rows={payments.data?.items ?? []} onRowClick={setSelected} columns={[
            { header: "Payment", cell: (p) => <><p className="font-medium">{p.paymentNo}</p><p className="text-xs text-slate-500">{p.description}</p></> },
            { header: "Purpose", cell: (p) => label(p.purpose) },
            { header: "Amount", cell: (p) => inr(p.amount) },
            { header: "Refunded", cell: (p) => (Number(p.refundedAmount) ? inr(p.refundedAmount) : "-") },
            { header: "Verified", cell: (p) => dateTime(p.verifiedAt) },
            { header: "Status", cell: (p) => <StatusBadge status={p.status} /> },
          ]} />
        )}
        {payments.data && <Pagination page={payments.data.page} pageSize={payments.data.pageSize} total={payments.data.total} onChange={(p) => set({ page: String(p) })} />}
      </>}
      {tab === "refunds" && (refunds.isLoading ? <Loading /> : (
        <DataTable<Refund> rows={refunds.data?.items ?? []} columns={[
          { header: "Refund", cell: (r) => r.refundNo }, { header: "Amount", cell: (r) => inr(r.amount) }, { header: "Source", cell: (r) => label(r.source) },
          { header: "Reason", cell: (r) => r.reason }, { header: "Date", cell: (r) => dateTime(r.createdAt) },
        ]} />
      ))}
      <Modal open={Boolean(selected)} title={selected?.paymentNo ?? ""} onClose={() => setSelected(null)}>
        {selected && <div className="space-y-4 text-sm">
          <DescriptionList items={[["Status", <StatusBadge key="s" status={selected.status} />], ["Amount", inr(selected.amount)], ["Provider", selected.provider],
            ["Order", selected.providerOrderId], ["Provider payment", selected.providerPaymentId ?? "-"], ["Failure", selected.failureReason ?? "-"],
            ["Customer", <Link key="c" className="text-brand-700" to={`/customers/${selected.customerId}`}>Profile</Link>], ["Verified", dateTime(selected.verifiedAt)]]} />
          {selected.refunds.length > 0 && <ul className="text-sm">{selected.refunds.map((r) => <li key={r.id}>{r.refundNo}: {inr(r.amount)} ({label(r.source)}) - {r.reason}</li>)}</ul>}
          <div className="flex gap-2">
            {["SUCCEEDED", "PARTIALLY_REFUNDED", "REFUNDED"].includes(selected.status) && <Button variant="secondary" onClick={() => downloadFile(`/payments/${selected.id}/receipt`, "receipt.pdf")}>Receipt</Button>}
          </div>
          {can(user?.roles, "payments:refund") && ["SUCCEEDED", "PARTIALLY_REFUNDED"].includes(selected.status) && (
            <div className="rounded-lg bg-slate-50 p-3">
              <p className="mb-2 font-medium">Issue refund</p>
              <div className="grid gap-2 sm:grid-cols-2">
                <Input label={`Amount (max ${inr(Number(selected.amount) - Number(selected.refundedAmount))})`} type="number" value={refund.amount} onChange={(e) => setRefund({ ...refund, amount: e.target.value })} />
                <Input label="Reason" value={refund.reason} onChange={(e) => setRefund({ ...refund, reason: e.target.value })} />
              </div>
              <Button className="mt-2" variant="danger" disabled={!Number(refund.amount) || refund.reason.length < 5} loading={act.isPending}
                onClick={() => act.mutate({ path: "/refunds", body: { paymentId: selected.id, amount: refund.amount, reason: refund.reason } }, { onSuccess: () => { setSelected(null); setRefund({ amount: "", reason: "" }); } })}>
                Process refund
              </Button>
            </div>
          )}
        </div>}
      </Modal>
    </>
  );
}

// ---------------------------------------------------------------- claims
export function ClaimsPage() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { name } = useStaff();
  const { params, set, page } = useListParams();
  const status = params.get("status") ?? "SUBMITTED,UNDER_REVIEW,ADDITIONAL_INFO_REQUIRED,APPROVED,SETTLEMENT_PENDING";
  const mine = params.get("mine") === "1";
  const { data, isLoading } = useGet<Page<ClaimSummary>>(["claims"], "/claims", { status: status || undefined, assignedTo: mine ? user?.id : undefined, q: params.get("q") || undefined, page, pageSize: 20 });
  return (
    <>
      <PageHeader title="Claims" />
      <div className="mb-4 grid gap-3 sm:grid-cols-[16rem_1fr_auto]">
        <Select label="Status" value={status} onChange={(e) => set({ status: e.target.value })} options={[
          { value: "SUBMITTED,UNDER_REVIEW,ADDITIONAL_INFO_REQUIRED,APPROVED,SETTLEMENT_PENDING", label: "Open" }, { value: "SUBMITTED", label: "New" },
          { value: "UNDER_REVIEW", label: "Under review" }, { value: "ADDITIONAL_INFO_REQUIRED", label: "Waiting for customer" }, { value: "APPROVED,SETTLEMENT_PENDING", label: "To settle" },
          { value: "SETTLED", label: "Settled" }, { value: "REJECTED", label: "Rejected" }, { value: "", label: "All" }]} />
        <Input label="Search" placeholder="Claim no., policy no. or patient" defaultValue={params.get("q") ?? ""} onKeyDown={(e) => e.key === "Enter" && set({ q: (e.target as HTMLInputElement).value })} />
        <div className="flex items-end pb-2"><Checkbox label="Assigned to me" checked={mine} onChange={(e) => set({ mine: e.target.checked ? "1" : "" })} /></div>
      </div>
      {isLoading ? <Loading /> : (
        <DataTable<ClaimSummary> rows={data?.items ?? []} onRowClick={(c) => navigate(`/claims/${c.id}`)} columns={[
          { header: "Claim", cell: (c) => <><p className="font-medium">{c.claimNo}</p><p className="text-xs text-slate-500">{c.policyNo}</p></> },
          { header: "Patient", cell: (c) => c.memberName },
          { header: "Type", cell: (c) => label(c.claimType) },
          { header: "Claimed", cell: (c) => inr(c.claimedAmount) },
          { header: "Officer", cell: (c) => name(c.assignedOfficerId) },
          { header: "Status", cell: (c) => <StatusBadge status={c.status} /> },
        ]} />
      )}
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={(p) => set({ page: String(p) })} />}
    </>
  );
}

export function ClaimDetailPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const { staff, name } = useStaff();
  const { data: c, isLoading, error } = useGet<Claim>(["claim", id], `/claims/${id}`);
  const act = useAction("post", "Claim updated");
  const [modal, setModal] = useState<"" | "info" | "reject" | "approve" | "settle" | "assign">("");
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [assignee, setAssignee] = useState("");
  const [settle, setSettle] = useState({ referenceNo: "", settledOn: new Date().toISOString().slice(0, 10) });
  if (isLoading) return <Loading />;
  if (!c) return <ErrorState message={errorMessage(error)} />;
  const isAdmin = user?.roles.some((r) => r === "ADMIN" || r === "SUPER_ADMIN");
  const canDecide = can(user?.roles, "claims:decide") && (c.assignedOfficerId === user?.id || isAdmin);
  const post = (path: string, body?: unknown) => act.mutate({ path: `/claims/${c.id}/${path}`, body }, { onSuccess: () => setModal("") });
  const reviewable = ["SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED"].includes(c.status);
  return (
    <>
      <PageHeader title={`Claim ${c.claimNo}`} subtitle={`${c.memberName} · ${c.policyNo}`} actions={<>
        {reviewable && can(user?.roles, "claims:decide") && c.assignedOfficerId !== user?.id && <Button variant="secondary" loading={act.isPending} onClick={() => post("assign", {})}>Assign to me</Button>}
        {reviewable && can(user?.roles, "claims:assign") && <Button variant="secondary" onClick={() => setModal("assign")}>Assign...</Button>}
        {c.status === "UNDER_REVIEW" && canDecide && <>
          <Button variant="secondary" onClick={() => setModal("info")}>Request information</Button>
          <Button variant="danger" onClick={() => { setNote(""); setModal("reject"); }}>Reject</Button>
          <Button onClick={() => { setAmount(c.claimedAmount); setNote(""); setModal("approve"); }}>Approve</Button>
        </>}
        {c.status === "APPROVED" && can(user?.roles, "claims:settle") && <Button loading={act.isPending} onClick={() => post("settlement/initiate")}>Initiate settlement</Button>}
        {c.status === "SETTLEMENT_PENDING" && can(user?.roles, "claims:settle") && <Button onClick={() => setModal("settle")}>Record settlement</Button>}
      </>} />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title="Claim">
            <DescriptionList items={[["Status", <StatusBadge key="s" status={c.status} />], ["Officer", name(c.assignedOfficerId)], ["Type", label(c.claimType)], ["Incident", date(c.incidentDate)],
              ["Admission - discharge", `${date(c.admissionDate)} - ${date(c.dischargeDate)}`], ["Hospital", c.hospitalName], ["Claimed", inr(c.claimedAmount)], ["Approved", inr(c.approvedAmount)],
              ["Decision note", c.decisionReason ?? "-"], ["Settlement", c.settlementReference ? `${inr(c.settledAmount)} · ${date(c.settledOn)} · ${c.settlementReference}` : "-"]]} />
            <p className="mt-4 rounded-lg bg-slate-50 p-3 text-sm"><span className="font-medium">Diagnosis / treatment:</span> {c.diagnosisSummary}</p>
          </Card>
          <ClaimAssessmentPanel claimId={c.id} canDecide={c.status === "UNDER_REVIEW" && !!canDecide} canRerun={reviewable && can(user?.roles, "claims:decide")}
            onUseAi={(decision, aiAmount, aiNote) => { setNote(aiNote); if (decision === "REJECT") setModal("reject"); else { setAmount(aiAmount ?? c.claimedAmount); setModal("approve"); } }} />
          <ClaimAiAnalysisPanel claimId={c.id} />
          <Card title="Policy at submission">
            <DescriptionList items={Object.entries(c.policySnapshot).map(([k, v]) => [label(k.replace(/([A-Z])/g, "_$1")), String(v ?? "-")] as [string, string])} />
            <Link className="mt-3 inline-block text-sm text-brand-700" to={`/policies/${c.policyId}`}>Open policy</Link>
          </Card>
          {c.infoRequests.length > 0 && <Card title="Information requests">{c.infoRequests.map((r) => <div key={r.id} className="mb-3 text-sm"><p className="font-medium">Q: {r.message}</p><p>A: {r.response ?? <em>waiting for customer</em>}</p></div>)}</Card>}
          <Card title="Documents"><DocumentList ids={c.documentIds} /></Card>
        </div>
        <Card title="History" className="h-fit"><Timeline items={c.history.map((h) => ({ title: label(h.toStatus), subtitle: h.actorRole ? label(h.actorRole) : undefined, at: h.at, note: h.note }))} /></Card>
      </div>
      <ReasonModal open={modal === "info"} title="Request information" label="Message to the claimant" confirm="Send" loading={act.isPending} onClose={() => setModal("")} onSubmit={(t) => post("request-info", { message: t })} />
      <ReasonModal open={modal === "reject"} initial={note} title="Reject claim" label="Reason (shared with the claimant)" confirm="Reject claim" danger loading={act.isPending} onClose={() => setModal("")} onSubmit={(t) => post("decision", { decision: "REJECT", reason: t })} />
      <ReasonModal open={modal === "approve"} initial={note} title="Approve claim" label="Assessment note (deductions etc.)" confirm="Approve" loading={act.isPending} onClose={() => setModal("")}
        onSubmit={(t) => post("decision", { decision: "APPROVE", approvedAmount: amount, reason: t })}
        extra={<div className="mb-3"><Input label={`Approved amount (claimed ${inr(c.claimedAmount)})`} type="number" value={amount} onChange={(e) => setAmount(e.target.value)} hint="Amounts above the high-value limit need an admin." /></div>} />
      <Modal open={modal === "settle"} title="Record settlement" onClose={() => setModal("")} footer={<Button disabled={settle.referenceNo.length < 4} loading={act.isPending}
        onClick={() => post("settlement/complete", { ...settle, amount: c.approvedAmount })}>Mark as settled</Button>}>
        <p className="mb-3 text-sm text-slate-600">Records the payout made outside this system (no money moves here). Amount: {inr(c.approvedAmount)}.</p>
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Bank / UTR reference" value={settle.referenceNo} onChange={(e) => setSettle({ ...settle, referenceNo: e.target.value })} />
          <Input label="Settled on" type="date" value={settle.settledOn} onChange={(e) => setSettle({ ...settle, settledOn: e.target.value })} />
        </div>
      </Modal>
      <Modal open={modal === "assign"} title="Assign claims officer" onClose={() => setModal("")} footer={<Button disabled={!assignee} loading={act.isPending} onClick={() => post("assign", { officerId: assignee })}>Assign</Button>}>
        <Select label="Officer" placeholder="Select" value={assignee} onChange={(e) => setAssignee(e.target.value)}
          options={staff.filter((s) => s.isActive && s.roles.some((r) => ["CLAIMS_OFFICER", "ADMIN", "SUPER_ADMIN"].includes(r))).map((s) => ({ value: s.id, label: s.fullName }))} />
      </Modal>
    </>
  );
}
