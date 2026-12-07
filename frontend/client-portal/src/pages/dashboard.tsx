import { Link } from "react-router";

import { Alert, Card, EmptyState, Loading, PageHeader, Stat, StatusBadge } from "../components/ui/ui";
import { useAuth } from "../lib/auth";
import { date, inr, lakhs, timeAgo } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { AppNotification, ApplicationSummary, ClaimSummary, Customer, Page, Payment, Policy } from "../lib/types";

export function DashboardPage() {
  const { user } = useAuth();
  const me = useGet<Customer>(["me"], "/customers/me");
  const policies = useGet<Page<Policy>>(["policies"], "/policies", { pageSize: 50 });
  const apps = useGet<Page<ApplicationSummary>>(["applications"], "/applications", { pageSize: 50 });
  const payments = useGet<Page<Payment>>(["payments"], "/payments", { pageSize: 5 });
  const claims = useGet<Page<ClaimSummary>>(["claims"], "/claims", { pageSize: 5 });
  const notes = useGet<Page<AppNotification>>(["notifications"], "/notifications/me", { pageSize: 5 });
  if (policies.isLoading || apps.isLoading) return <Loading />;
  const active = policies.data?.items.filter((p) => p.status === "ACTIVE") ?? [];
  const pending = apps.data?.items.filter((a) => ["DRAFT", "SUBMITTED", "UNDER_REVIEW", "INFO_REQUESTED", "APPROVED"].includes(a.status)) ?? [];
  const coverage = active.reduce((s, p) => s + p.sumInsured, 0);
  const dueSoon = (policies.data?.items ?? []).filter((p) => p.renewalOpen || p.pendingRenewalId);
  const toPay = apps.data?.items.filter((a) => a.status === "APPROVED") ?? [];
  return (
    <>
      <PageHeader title={`Hello, ${user?.fullName.split(" ")[0] ?? "there"}`} subtitle="Your cover, applications and claims at a glance." />
      <div className="mb-6 space-y-3">
        {me.data && me.data.kycStatus !== "VERIFIED" && (
          <Alert tone="amber">
            KYC status: <strong>{me.data.kycStatus.replaceAll("_", " ").toLowerCase()}</strong>. Policies activate only after KYC is verified.{" "}
            <Link className="font-medium underline" to="/profile?tab=kyc">Complete KYC</Link>
          </Alert>
        )}
        {toPay.map((a) => (
          <Alert key={a.id} tone="green">
            Application {a.applicationNo} is approved. <Link className="font-medium underline" to={`/pay/NEW_POLICY/${a.id}`}>Pay {inr(a.premiumTotal)} now</Link>
          </Alert>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="Active policies" value={active.length} />
        <Stat label="Total coverage" value={coverage ? `₹${lakhs(coverage)}` : "-"} />
        <Stat label="Pending applications" value={pending.length} />
        <Stat label="Renewals due" value={dueSoon.length} hint={dueSoon[0] ? `${dueSoon[0].policyNo} ends ${date(dueSoon[0].endDate)}` : undefined} />
      </div>
      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <Card title="Active policies" actions={<Link className="text-sm text-brand-700" to="/policies">View all</Link>}>
          {active.length === 0 ? (
            <EmptyState title="No active policy yet" description="Compare plans and get a quote in under a minute." action={<Link className="text-sm font-medium text-brand-700" to="/plans">Browse plans</Link>} />
          ) : (
            <ul className="divide-y divide-slate-100">
              {active.map((p) => (
                <li key={p.id} className="flex items-center justify-between py-3">
                  <Link to={`/policies/${p.id}`} className="min-w-0">
                    <p className="font-medium text-slate-900">{p.planName}</p>
                    <p className="text-xs text-slate-500">{p.policyNo} · cover {inr(p.sumInsured, true)} · until {date(p.endDate)}</p>
                  </Link>
                  <StatusBadge status={p.status} />
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card title="Recent notifications" actions={<Link className="text-sm text-brand-700" to="/notifications">View all</Link>}>
          {notes.data?.items.length ? (
            <ul className="divide-y divide-slate-100">
              {notes.data.items.map((n) => (
                <li key={n.id} className="py-3">
                  <p className={`text-sm ${n.isRead ? "text-slate-700" : "font-medium text-slate-900"}`}>{n.title}</p>
                  <p className="text-xs text-slate-500">{timeAgo(n.createdAt)}</p>
                </li>
              ))}
            </ul>
          ) : <p className="text-sm text-slate-500">You're all caught up.</p>}
        </Card>
        <Card title="Recent transactions" actions={<Link className="text-sm text-brand-700" to="/payments">View all</Link>}>
          {payments.data?.items.length ? (
            <ul className="divide-y divide-slate-100">
              {payments.data.items.map((p) => (
                <li key={p.id} className="flex items-center justify-between py-3">
                  <div><p className="text-sm text-slate-900">{p.description}</p><p className="text-xs text-slate-500">{p.paymentNo} · {date(p.createdAt)}</p></div>
                  <div className="text-right"><p className="text-sm font-medium">{inr(p.amount)}</p><StatusBadge status={p.status} /></div>
                </li>
              ))}
            </ul>
          ) : <p className="text-sm text-slate-500">No payments yet.</p>}
        </Card>
        <Card title="Claims" actions={<Link className="text-sm text-brand-700" to="/claims">View all</Link>}>
          {claims.data?.items.length ? (
            <ul className="divide-y divide-slate-100">
              {claims.data.items.map((c) => (
                <li key={c.id} className="flex items-center justify-between py-3">
                  <Link to={`/claims/${c.id}`}><p className="text-sm text-slate-900">{c.claimNo} · {c.memberName}</p><p className="text-xs text-slate-500">{inr(c.claimedAmount)} claimed</p></Link>
                  <StatusBadge status={c.status} />
                </li>
              ))}
            </ul>
          ) : <p className="text-sm text-slate-500">No claims submitted.</p>}
        </Card>
      </div>
    </>
  );
}
