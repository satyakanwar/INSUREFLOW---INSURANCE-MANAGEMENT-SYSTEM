import { Link } from "react-router";

import { Card, ErrorState, Loading, PageHeader, Stat } from "../components/ui/ui";
import { errorMessage } from "../lib/api";
import { useAuth } from "../lib/auth";
import { inr, label, timeAgo } from "../lib/format";
import { useGet } from "../lib/hooks";
import { can } from "../lib/permissions";
import type { ApplicationSummary, ClaimSummary, Page } from "../lib/types";

export interface Dashboard {
  auth: { customers: number; activeCustomers: number; staff: number };
  customer: { customers: number; kycPending: number; kycVerified: number };
  product: { plans: number; activePlans: number };
  policy: { applications: Record<string, number>; policies: Record<string, number>; totalPolicies: number; activePolicies: number; pendingApplications: number; approvedApplications: number; rejectedApplications: number };
  payment: { totalCollected: string; byStatus: Record<string, number>; failedPayments: number; monthlyRevenue: { month: string; amount: string }[] };
  claims: { byStatus: Record<string, number>; pendingClaims: number; approvedClaims: number; rejectedClaims: number; totalSettled: string };
  document: { byStatus: Record<string, number>; pendingVerification: number };
  audit: { records: number; last24h: number; recent: { eventType: string; actorRole: string | null; entityType: string; entityId: string | null; occurredAt: string }[] };
}

export function RevenueBars({ months }: { months: { month: string; amount: string }[] }) {
  const max = Math.max(1, ...months.map((m) => Number(m.amount)));
  return (
    <div className="space-y-2">
      {months.map((m) => (
        <div key={m.month} className="grid grid-cols-[4.5rem_1fr_7rem] items-center gap-3 text-sm">
          <span className="text-slate-600">{m.month}</span>
          <div className="h-3 rounded bg-slate-100"><div className="h-3 rounded bg-brand-600" style={{ width: `${(Number(m.amount) / max) * 100}%` }} /></div>
          <span className="text-right tabular-nums">{inr(m.amount, true)}</span>
        </div>
      ))}
    </div>
  );
}

function WorkQueue() {
  const { user } = useAuth();
  const apps = useGet<Page<ApplicationSummary>>(["applications", "queue"], "/applications", { status: "SUBMITTED,UNDER_REVIEW", pageSize: 5 }, { enabled: can(user?.roles, "applications:read") });
  const claims = useGet<Page<ClaimSummary>>(["claims", "queue"], "/claims", { status: "SUBMITTED,UNDER_REVIEW", pageSize: 5 }, { enabled: can(user?.roles, "claims:read") });
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      {can(user?.roles, "applications:read") && (
        <Card title={`Applications awaiting review (${apps.data?.total ?? 0})`} actions={<Link to="/applications" className="text-sm text-brand-700">Open queue</Link>}>
          <ul className="divide-y divide-slate-100 text-sm">{apps.data?.items.map((a) => <li key={a.id} className="py-2"><Link to={`/applications/${a.id}`} className="font-medium text-brand-700">{a.applicationNo}</Link> · {a.proposer.fullName} · {a.planName}</li>)}</ul>
        </Card>
      )}
      {can(user?.roles, "claims:read") && (
        <Card title={`Claims awaiting review (${claims.data?.total ?? 0})`} actions={<Link to="/claims" className="text-sm text-brand-700">Open queue</Link>}>
          <ul className="divide-y divide-slate-100 text-sm">{claims.data?.items.map((c) => <li key={c.id} className="py-2"><Link to={`/claims/${c.id}`} className="font-medium text-brand-700">{c.claimNo}</Link> · {c.memberName} · {inr(c.claimedAmount)}</li>)}</ul>
        </Card>
      )}
    </div>
  );
}

export function DashboardPage() {
  const { user } = useAuth();
  const enabled = can(user?.roles, "reports:read");
  const { data, isLoading, error, refetch } = useGet<Dashboard>(["dashboard"], "/admin/dashboard", undefined, { enabled });
  if (!enabled) return <><PageHeader title="My work" subtitle="Items waiting for you and your team." /><WorkQueue /></>;
  if (isLoading) return <Loading />;
  if (error || !data) return <ErrorState message={errorMessage(error)} onRetry={() => refetch()} />;
  const n = (v: unknown) => (typeof v === "number" ? v : "-");
  return (
    <>
      <PageHeader title="Dashboard" subtitle="Live figures from each service. Unavailable services show a dash." />
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="Total customers" value={n(data.auth?.customers)} hint={`${n(data.customer?.kycPending)} KYC pending`} />
        <Stat label="Total policies" value={n(data.policy?.totalPolicies)} hint={`${n(data.policy?.activePolicies)} active`} />
        <Stat label="Premium collected (net)" value={data.payment?.totalCollected ? inr(data.payment.totalCollected, true) : "-"} hint={`${n(data.payment?.failedPayments)} failed payments`} />
        <Stat label="Claims settled" value={data.claims?.totalSettled ? inr(data.claims.totalSettled, true) : "-"} />
        <Stat label="Pending applications" value={n(data.policy?.pendingApplications)} />
        <Stat label="Approved applications" value={n(data.policy?.approvedApplications)} />
        <Stat label="Rejected applications" value={n(data.policy?.rejectedApplications)} />
        <Stat label="Documents to verify" value={n(data.document?.pendingVerification)} />
        <Stat label="Pending claims" value={n(data.claims?.pendingClaims)} />
        <Stat label="Approved claims" value={n(data.claims?.approvedClaims)} />
        <Stat label="Rejected claims" value={n(data.claims?.rejectedClaims)} />
        <Stat label="Audit events (24h)" value={n(data.audit?.last24h)} />
      </div>
      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <Card title="Monthly revenue (gross premium)">{data.payment?.monthlyRevenue ? <RevenueBars months={data.payment.monthlyRevenue} /> : <p className="text-sm text-slate-500">Payment service unavailable.</p>}</Card>
        <Card title="Recent activity" actions={<Link to="/audit" className="text-sm text-brand-700">Audit logs</Link>}>
          <ul className="divide-y divide-slate-100 text-sm">
            {(data.audit?.recent ?? []).map((r, i) => (
              <li key={i} className="flex justify-between gap-3 py-2"><span>{r.eventType.replace(/([a-z])([A-Z])/g, "$1 $2")} <span className="text-slate-500">· {label(r.actorRole ?? "system")}</span></span><span className="shrink-0 text-slate-500">{timeAgo(r.occurredAt)}</span></li>
            ))}
          </ul>
        </Card>
      </div>
    </>
  );
}
