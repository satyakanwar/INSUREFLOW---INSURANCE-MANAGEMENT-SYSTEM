import { useState } from "react";
import { Link, useSearchParams } from "react-router";

import { Input, Select, Textarea } from "../components/ui/form";
import { ConfirmDialog, Modal } from "../components/ui/overlay";
import { DataTable, Pagination } from "../components/ui/table";
import { Alert, Badge, Button, Card, ErrorState, Loading, PageHeader, StatusBadge } from "../components/ui/ui";
import { useAction } from "../lib/actions";
import { api, downloadFile, errorMessage } from "../lib/api";
import { useAuth } from "../lib/auth";
import { dateTime, fileSize, inr, label } from "../lib/format";
import { useGet } from "../lib/hooks";
import { can, STAFF_ROLES } from "../lib/permissions";
import type { DocumentInfo, Page, User } from "../lib/types";
import { RevenueBars, type Dashboard } from "./dashboard";

function useListParams() {
  const [params, setParams] = useSearchParams();
  return { params, page: Number(params.get("page") ?? 1), set: (patch: Record<string, string>) => setParams({ ...Object.fromEntries(params), page: "1", ...patch }) };
}

// ---------------------------------------------------------------- documents
export function DocumentsPage() {
  const { user } = useAuth();
  const { params, set, page } = useListParams();
  const status = params.get("status") ?? "PENDING";
  const { data, isLoading } = useGet<Page<DocumentInfo>>(["documents"], "/documents", { status: status || undefined, category: params.get("category") || undefined, page, pageSize: 20 });
  const act = useAction("post", "Document reviewed");
  const [reject, setReject] = useState<DocumentInfo | null>(null);
  const [reason, setReason] = useState("");
  return (
    <>
      <PageHeader title="Documents" subtitle="Verify uploaded KYC, medical and claim documents." />
      <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:w-2/3">
        <Select label="Status" value={status} onChange={(e) => set({ status: e.target.value })} options={[{ value: "PENDING", label: "Pending verification" }, { value: "VERIFIED", label: "Verified" }, { value: "REJECTED", label: "Rejected" }, { value: "GENERATED", label: "System generated" }, { value: "", label: "All" }]} />
        <Select label="Category" value={params.get("category") ?? ""} placeholder="All" onChange={(e) => set({ category: e.target.value })} options={["KYC", "MEDICAL", "APPLICATION", "CLAIM", "POLICY", "OTHER"].map((v) => ({ value: v, label: label(v) }))} />
      </div>
      {isLoading ? <Loading /> : (
        <DataTable<DocumentInfo> rows={data?.items ?? []} columns={[
          { header: "File", cell: (d) => <><p className="font-medium">{d.originalFilename}</p><p className="text-xs text-slate-500">{d.contentType} · {fileSize(d.sizeBytes)}</p></> },
          { header: "Category", cell: (d) => label(d.category) },
          { header: "Customer", cell: (d) => <Link className="text-brand-700" to={`/customers/${d.ownerCustomerId}`}>Profile</Link> },
          { header: "Uploaded", cell: (d) => dateTime(d.createdAt) },
          { header: "Status", cell: (d) => <StatusBadge status={d.status} /> },
          { header: "", cell: (d) => <div className="flex flex-wrap gap-1">
            <Button variant="ghost" onClick={() => downloadFile(`/documents/${d.id}/content`, d.originalFilename)}>View</Button>
            {d.status === "PENDING" && can(user?.roles, "documents:verify") && <>
              <Button variant="ghost" onClick={() => act.mutate({ path: `/documents/${d.id}/verify` })}>Verify</Button>
              <Button variant="ghost" onClick={() => setReject(d)}>Reject</Button></>}
          </div> },
        ]} />
      )}
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={(p) => set({ page: String(p) })} />}
      <Modal open={Boolean(reject)} title="Reject document" onClose={() => setReject(null)} footer={<Button variant="danger" disabled={reason.length < 5} loading={act.isPending}
        onClick={() => reject && act.mutate({ path: `/documents/${reject.id}/reject`, body: { reason } }, { onSuccess: () => { setReject(null); setReason(""); } })}>Reject</Button>}>
        <Textarea label="Reason (shared with the customer)" value={reason} onChange={(e) => setReason(e.target.value)} />
      </Modal>
    </>
  );
}

// ---------------------------------------------------------------- users & roles
export function UsersPage() {
  const { user } = useAuth();
  const { params, set, page } = useListParams();
  const userType = params.get("userType") ?? "staff";
  const { data, isLoading } = useGet<Page<User>>(["users"], "/users", { userType, q: params.get("q") || undefined, page, pageSize: 20 });
  const roles = useGet<Record<string, string[]>>(["roles"], "/roles");
  const create = useAction("post", "Staff account created");
  const setRoles = useAction("put", "Roles updated");
  const toggle = useAction("post", "Account updated");
  const manage = can(user?.roles, "users:manage");
  const [newOpen, setNewOpen] = useState(false);
  const [form, setForm] = useState({ email: "", fullName: "", phone: "", role: "UNDERWRITER", temporaryPassword: "" });
  const [editing, setEditing] = useState<User | null>(null);
  const [editRoles, setEditRoles] = useState<string[]>([]);
  const [confirm, setConfirm] = useState<User | null>(null);
  return (
    <>
      <PageHeader title="Users & roles" actions={manage && <Button onClick={() => setNewOpen(true)}>Create staff account</Button>} />
      <div className="mb-4 grid gap-3 sm:grid-cols-[12rem_1fr]">
        <Select label="Type" value={userType} onChange={(e) => set({ userType: e.target.value })} options={[{ value: "staff", label: "Staff" }, { value: "customer", label: "Customers" }]} />
        <Input label="Search" placeholder="Name or email" defaultValue={params.get("q") ?? ""} onKeyDown={(e) => e.key === "Enter" && set({ q: (e.target as HTMLInputElement).value })} />
      </div>
      {isLoading ? <Loading /> : (
        <DataTable<User> rows={data?.items ?? []} columns={[
          { header: "User", cell: (u) => <><p className="font-medium">{u.fullName}</p><p className="text-xs text-slate-500">{u.email}</p></> },
          { header: "Roles", cell: (u) => <div className="flex flex-wrap gap-1">{u.roles.map((r) => <Badge key={r} tone="blue">{label(r)}</Badge>)}</div> },
          { header: "MFA", cell: (u) => (u.userType === "staff" ? (u.mfaEnabled ? "On" : "Off") : "-") },
          { header: "Last login", cell: (u) => dateTime(u.lastLoginAt) },
          { header: "Status", cell: (u) => <StatusBadge status={u.isActive ? "ACTIVE" : "CANCELLED"} /> },
          { header: "", cell: (u) => u.id === user?.id ? <span className="text-xs text-slate-500">You</span> : <div className="flex gap-1">
            {manage && u.userType === "staff" && <Button variant="ghost" onClick={() => { setEditing(u); setEditRoles(u.roles); }}>Roles</Button>}
            {(u.userType === "staff" ? manage : can(user?.roles, "customers:manage")) && <Button variant="ghost" onClick={() => setConfirm(u)}>{u.isActive ? "Deactivate" : "Activate"}</Button>}
          </div> },
        ]} />
      )}
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={(p) => set({ page: String(p) })} />}
      {roles.data && (
        <Card title="Role permissions" className="mt-6">
          <div className="grid gap-4 md:grid-cols-2">{Object.entries(roles.data).filter(([r]) => r !== "CUSTOMER").map(([r, perms]) => (
            <div key={r}><p className="mb-1 font-medium">{label(r)}</p><p className="text-xs leading-5 text-slate-600">{perms.join(", ")}</p></div>))}</div>
        </Card>
      )}
      <Modal open={newOpen} title="Create staff account" onClose={() => setNewOpen(false)} footer={<Button loading={create.isPending}
        onClick={() => create.mutate({ path: "/users", body: { email: form.email, fullName: form.fullName, phone: form.phone || null, roles: [form.role], temporaryPassword: form.temporaryPassword } },
          { onSuccess: () => { setNewOpen(false); setForm({ email: "", fullName: "", phone: "", role: "UNDERWRITER", temporaryPassword: "" }); } })}>Create</Button>}>
        <div className="grid gap-3">
          <Input label="Full name" value={form.fullName} onChange={(e) => setForm({ ...form, fullName: e.target.value })} />
          <Input label="Work email" type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
          <Input label="Phone" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} />
          <Select label="Role" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })} options={STAFF_ROLES.map((r) => ({ value: r, label: label(r) }))} />
          <Input label="Temporary password" type="password" value={form.temporaryPassword} hint="Share it securely; ask the user to change it and enable MFA."
            onChange={(e) => setForm({ ...form, temporaryPassword: e.target.value })} />
        </div>
      </Modal>
      <Modal open={Boolean(editing)} title={`Roles for ${editing?.fullName ?? ""}`} onClose={() => setEditing(null)} footer={<Button disabled={!editRoles.length} loading={setRoles.isPending}
        onClick={() => editing && setRoles.mutate({ path: `/users/${editing.id}/roles`, body: { roles: editRoles } }, { onSuccess: () => setEditing(null) })}>Save roles</Button>}>
        <div className="space-y-2">{STAFF_ROLES.map((r) => (
          <label key={r} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={editRoles.includes(r)}
            onChange={(e) => setEditRoles(e.target.checked ? [...editRoles, r] : editRoles.filter((x) => x !== r))} /> {label(r)}</label>))}</div>
        <p className="mt-3 text-xs text-slate-500">Changing roles signs the user out of other sessions.</p>
      </Modal>
      <ConfirmDialog open={Boolean(confirm)} title={confirm?.isActive ? "Deactivate account?" : "Activate account?"} danger={confirm?.isActive}
        message={confirm?.isActive ? `${confirm.fullName} will be signed out and blocked from signing in.` : `${confirm?.fullName} will be able to sign in again.`}
        loading={toggle.isPending} onClose={() => setConfirm(null)}
        onConfirm={() => confirm && toggle.mutate({ path: `/users/${confirm.id}/${confirm.isActive ? "deactivate" : "activate"}` }, { onSuccess: () => setConfirm(null) })} />
    </>
  );
}

// ---------------------------------------------------------------- audit
interface AuditRecord { id: string; eventType: string; occurredAt: string; producer: string; correlationId: string | null; actorId: string | null; actorRole: string | null; entityType: string; entityId: string | null; summary: Record<string, unknown> }

export function AuditPage() {
  const { params, set, page } = useListParams();
  const types = useGet<string[]>(["audit-types"], "/audit-records/event-types");
  const filters = { eventType: params.get("eventType") || undefined, actorId: params.get("actorId") || undefined, entityId: params.get("entityId") || undefined,
    from: params.get("from") ? `${params.get("from")}T00:00:00Z` : undefined, to: params.get("to") ? `${params.get("to")}T23:59:59Z` : undefined };
  const { data, isLoading } = useGet<Page<AuditRecord & { id: string }>>(["audit"], "/audit-records", { ...filters, page, pageSize: 50 });
  const exportCsv = async () => {
    const qs = new URLSearchParams(Object.entries(filters).filter(([, v]) => v) as [string, string][]).toString();
    await downloadFile(`/audit-records/export${qs ? `?${qs}` : ""}`, "audit-records.csv");
  };
  return (
    <>
      <PageHeader title="Audit logs" subtitle="Append-only record of business events and staff actions." actions={<Button variant="secondary" onClick={exportCsv}>Export CSV</Button>} />
      <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <Select label="Action" value={params.get("eventType") ?? ""} placeholder="All" onChange={(e) => set({ eventType: e.target.value })} options={(types.data ?? []).map((t) => ({ value: t, label: t }))} />
        <Input label="User id" defaultValue={params.get("actorId") ?? ""} onKeyDown={(e) => e.key === "Enter" && set({ actorId: (e.target as HTMLInputElement).value })} />
        <Input label="Record id" defaultValue={params.get("entityId") ?? ""} onKeyDown={(e) => e.key === "Enter" && set({ entityId: (e.target as HTMLInputElement).value })} />
        <Input label="From" type="date" value={params.get("from") ?? ""} onChange={(e) => set({ from: e.target.value })} />
        <Input label="To" type="date" value={params.get("to") ?? ""} onChange={(e) => set({ to: e.target.value })} />
      </div>
      {isLoading ? <Loading /> : (
        <DataTable<AuditRecord> rows={data?.items ?? []} columns={[
          { header: "When", cell: (r) => dateTime(r.occurredAt) },
          { header: "Action", cell: (r) => <span className="font-medium">{r.eventType}</span> },
          { header: "By", cell: (r) => <><p>{label(r.actorRole ?? "system")}</p><p className="font-mono text-xs text-slate-500">{r.actorId?.slice(0, 8) ?? "-"}</p></> },
          { header: "Record", cell: (r) => <><p>{r.entityType}</p><p className="font-mono text-xs text-slate-500">{r.entityId?.slice(0, 8) ?? "-"}</p></> },
          { header: "Details", cell: (r) => <p className="max-w-md break-words text-xs text-slate-600">{Object.entries(r.summary).filter(([k]) => !k.endsWith("_id")).map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`).join(" · ")}</p> },
        ]} />
      )}
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={(p) => set({ page: String(p) })} />}
    </>
  );
}

// ---------------------------------------------------------------- reports
export function ReportsPage() {
  const { data, isLoading, error } = useGet<Dashboard>(["dashboard"], "/admin/dashboard");
  if (isLoading) return <Loading />;
  if (!data) return <ErrorState message={errorMessage(error)} />;
  const sections: [string, Record<string, number> | undefined][] = [
    ["Applications by status", data.policy?.applications], ["Policies by status", data.policy?.policies],
    ["Payments by status", data.payment?.byStatus], ["Claims by status", data.claims?.byStatus], ["Documents by status", data.document?.byStatus],
  ];
  const exportCsv = () => {
    const rows = [["section", "key", "value"], ...sections.flatMap(([s, d]) => Object.entries(d ?? {}).map(([k, v]) => [s, k, String(v)])),
      ...(data.payment?.monthlyRevenue ?? []).map((m) => ["Monthly revenue", m.month, m.amount]), ["Totals", "premium_collected_net", data.payment?.totalCollected ?? ""],
      ["Totals", "claims_settled", data.claims?.totalSettled ?? ""]];
    const blob = new Blob([rows.map((r) => r.map((c) => `"${c.replace(/"/g, '""')}"`).join(",")).join("\n")], { type: "text/csv" });
    const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: `insureflow-report-${new Date().toISOString().slice(0, 10)}.csv` });
    a.click();
  };
  return (
    <>
      <PageHeader title="Reports" subtitle="Operational statistics across services" actions={<Button variant="secondary" onClick={exportCsv}>Export CSV</Button>} />
      <div className="grid gap-6 lg:grid-cols-2">
        {sections.map(([title, d]) => (
          <Card key={title} title={title}>
            {!d ? <p className="text-sm text-slate-500">Service unavailable.</p> : (
              <ul className="divide-y divide-slate-100 text-sm">{Object.entries(d).map(([k, v]) => <li key={k} className="flex justify-between py-2"><StatusBadge status={k} /><span className="font-medium tabular-nums">{v}</span></li>)}
                {Object.keys(d).length === 0 && <li className="py-2 text-slate-500">No records yet.</li>}</ul>
            )}
          </Card>
        ))}
        <Card title="Revenue">{data.payment?.monthlyRevenue && <RevenueBars months={data.payment.monthlyRevenue} />}<p className="mt-3 text-sm">Net premium collected: <strong>{inr(data.payment?.totalCollected)}</strong> · claims settled: <strong>{inr(data.claims?.totalSettled)}</strong></p></Card>
      </div>
    </>
  );
}

// ---------------------------------------------------------------- account (password + MFA)
export function AccountPage() {
  const { user } = useAuth();
  const pw = useAction("post", "Password changed");
  const enable = useAction("post", "Two-factor authentication enabled");
  const [form, setForm] = useState({ currentPassword: "", newPassword: "" });
  const [mfa, setMfa] = useState<{ secret: string; otpauthUrl: string } | null>(null);
  const [otp, setOtp] = useState("");
  const [err, setErr] = useState<string | null>(null);
  return (
    <>
      <PageHeader title="My account" subtitle={user?.email} />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Two-factor authentication">
          {user?.mfaEnabled ? <Alert tone="green">Enabled. You'll be asked for a 6-digit code at sign-in.</Alert> : !mfa ? (
            <><p className="mb-3 text-sm text-slate-600">Protect your staff account with an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password...).</p>
              <Button onClick={async () => { try { setMfa((await api.post("/auth/mfa/setup")).data); } catch (e) { setErr(errorMessage(e)); } }}>Set up</Button></>
          ) : (
            <div className="space-y-3 text-sm">
              <p>Add this key to your authenticator app (manual entry), then enter the code it shows.</p>
              <p className="break-all rounded bg-slate-100 p-2 font-mono">{mfa.secret}</p>
              <p className="break-all text-xs text-slate-500">{mfa.otpauthUrl}</p>
              <Input label="6-digit code" inputMode="numeric" maxLength={6} value={otp} onChange={(e) => setOtp(e.target.value)} />
              <Button disabled={otp.length !== 6} loading={enable.isPending} onClick={() => enable.mutate({ path: "/auth/mfa/enable", body: { otp } }, { onSuccess: () => setMfa(null) })}>Enable</Button>
            </div>
          )}
          {err && <div className="mt-3"><Alert tone="red">{err}</Alert></div>}
        </Card>
        <Card title="Change password">
          <div className="space-y-3">
            <Input label="Current password" type="password" value={form.currentPassword} onChange={(e) => setForm({ ...form, currentPassword: e.target.value })} />
            <Input label="New password" type="password" hint="At least 10 characters with letters and digits" value={form.newPassword} onChange={(e) => setForm({ ...form, newPassword: e.target.value })} />
            <Button loading={pw.isPending} disabled={!form.currentPassword || form.newPassword.length < 10}
              onClick={() => pw.mutate({ path: "/auth/password/change", body: form }, { onSuccess: () => setForm({ currentPassword: "", newPassword: "" }) })}>Change password</Button>
          </div>
        </Card>
      </div>
    </>
  );
}
