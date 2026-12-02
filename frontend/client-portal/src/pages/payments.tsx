import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";

import { DataTable, Pagination } from "../components/ui/table";
import { useToast } from "../components/ui/toast";
import { Alert, Button, Card, Loading, PageHeader, StatusBadge } from "../components/ui/ui";
import { api, downloadFile, errorMessage, newIdempotencyKey } from "../lib/api";
import { dateTime, inr, label } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { Page, Payment } from "../lib/types";

/** The idempotency key is kept per reference so a reload or double click reuses the same payment. */
function keyFor(purpose: string, ref: string, fresh = false): string {
  const k = `if-pay-${purpose}-${ref}`;
  let v = sessionStorage.getItem(k);
  if (!v || fresh) {
    v = newIdempotencyKey();
    sessionStorage.setItem(k, v);
  }
  return v;
}

export function PayPage() {
  const { purpose = "", referenceId = "" } = useParams();
  const qc = useQueryClient();
  const [payment, setPayment] = useState<Payment | null>(null);
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);
  const start = useMutation({
    mutationFn: async (fresh: boolean) =>
      (await api.post<Payment>("/payments", { purpose, referenceId }, { headers: { "Idempotency-Key": keyFor(purpose, referenceId, fresh) } })).data,
    onSuccess: (p) => { setPayment(p); setError(null); },
    onError: (e) => setError(errorMessage(e)),
  });
  useEffect(() => {
    if (!started.current) { started.current = true; start.mutate(false); }
  }, [start]);
  const complete = useMutation({
    mutationFn: async (outcome: "SUCCESS" | "FAILURE") => {
      if (!payment) throw new Error("No payment");
      const r = (await api.post<{ status: string; providerPaymentId?: string; signature?: string }>(`/payments/mock-gateway/${payment.providerOrderId}/complete`, { outcome })).data;
      if (r.status === "paid") {
        return (await api.post<Payment>(`/payments/${payment.id}/verify`, { providerPaymentId: r.providerPaymentId, signature: r.signature })).data;
      }
      return (await api.post<Payment>(`/payments/${payment.id}/refresh`)).data;
    },
    onSuccess: (p) => { setPayment(p); qc.invalidateQueries(); },
    onError: (e) => setError(errorMessage(e)),
  });
  return (
    <>
      <PageHeader title="Pay premium" subtitle={label(purpose)} />
      <div className="mx-auto max-w-xl space-y-4">
        {error && <Alert tone="red">{error}</Alert>}
        {start.isPending && <Loading text="Preparing secure checkout..." />}
        {payment && (
          <Card>
            <p className="text-sm text-slate-600">{payment.description}</p>
            <p className="mt-1 text-3xl font-semibold text-brand-800">{inr(payment.amount)}</p>
            <p className="mt-1 text-xs text-slate-500">{payment.paymentNo} · order {payment.providerOrderId}</p>
            {payment.status === "PENDING" && (
              <div className="mt-6 rounded-lg border border-dashed border-slate-300 p-4">
                <p className="mb-1 text-sm font-semibold">Mock payment gateway</p>
                <p className="mb-4 text-xs text-slate-500">Development only. No card details are collected; the result is verified server-side with a signature and a status check.</p>
                <div className="flex flex-wrap gap-2">
                  <Button loading={complete.isPending} onClick={() => complete.mutate("SUCCESS")}>Pay successfully</Button>
                  <Button variant="secondary" disabled={complete.isPending} onClick={() => complete.mutate("FAILURE")}>Simulate failure</Button>
                </div>
              </div>
            )}
            {payment.status === "SUCCEEDED" && (
              <div className="mt-6 space-y-3">
                <Alert tone="green">Payment verified. {purpose === "NEW_POLICY" ? "Your policy is being issued; it activates once KYC is verified." : "Your renewal is being applied."}</Alert>
                <div className="flex flex-wrap gap-2">
                  <Link to="/policies" className="inline-flex min-h-10 items-center rounded-lg bg-brand-700 px-4 text-sm font-medium text-white">Go to my policies</Link>
                  <Button variant="secondary" onClick={() => downloadFile(`/payments/${payment.id}/receipt`, `receipt-${payment.paymentNo}.pdf`)}>Download receipt</Button>
                </div>
              </div>
            )}
            {payment.status === "FAILED" && (
              <div className="mt-6 space-y-3">
                <Alert tone="red">Payment failed: {payment.failureReason}. No money was taken.</Alert>
                <Button loading={start.isPending} onClick={() => start.mutate(true)}>Try again</Button>
              </div>
            )}
          </Card>
        )}
      </div>
    </>
  );
}

export function PaymentsPage() {
  const [page, setPage] = useState(1);
  const toast = useToast();
  const { data, isLoading } = useGet<Page<Payment>>(["payments", "list"], "/payments", { page, pageSize: 20 });
  if (isLoading) return <Loading />;
  return (
    <>
      <PageHeader title="Payments" subtitle="Premium payments, receipts and refunds." />
      <DataTable<Payment>
        rows={data?.items ?? []}
        empty="No payments yet."
        columns={[
          { header: "Payment", cell: (p) => <><p className="font-medium">{p.paymentNo}</p><p className="text-xs text-slate-500">{p.description}</p></> },
          { header: "Date", cell: (p) => dateTime(p.verifiedAt ?? p.createdAt) },
          { header: "Amount", cell: (p) => inr(p.amount) },
          { header: "Refunded", cell: (p) => (Number(p.refundedAmount) > 0 ? inr(p.refundedAmount) : "-") },
          { header: "Status", cell: (p) => <StatusBadge status={p.status} /> },
          { header: "", cell: (p) => ["SUCCEEDED", "PARTIALLY_REFUNDED", "REFUNDED"].includes(p.status)
            ? <Button variant="ghost" onClick={() => downloadFile(`/payments/${p.id}/receipt`, `receipt-${p.paymentNo}.pdf`).catch((e) => toast(errorMessage(e), "error"))}>Receipt</Button>
            : p.status === "PENDING" ? <Link className="text-sm font-medium text-brand-700" to={`/pay/${p.purpose}/${p.referenceId}`}>Continue</Link> : null },
        ]}
      />
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={setPage} />}
    </>
  );
}
