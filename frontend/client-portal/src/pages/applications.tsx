import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { DocumentList, DocumentUploader } from "../components/documents";
import { Checkbox, Input, Select, Textarea } from "../components/ui/form";
import { ConfirmDialog } from "../components/ui/overlay";
import { DataTable, Pagination } from "../components/ui/table";
import { useToast } from "../components/ui/toast";
import { Alert, Button, Card, DescriptionList, ErrorState, Loading, PageHeader, StatusBadge, Timeline } from "../components/ui/ui";
import { api, errorMessage } from "../lib/api";
import { ageFrom, date, dateTime, inr, label, lakhs } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { Application, ApplicationSummary, Customer, DocumentInfo, Page, Quote } from "../lib/types";
import { Breakdown } from "./plans";

interface MemberForm { fullName: string; relationship: string; dateOfBirth: string; gender: string; heightCm: string; weightKg: string; smoker: boolean; preExisting: boolean; medicalHistory: string; quotedAge: number }

export function ApplyPage() {
  const { quoteId } = useParams();
  const navigate = useNavigate();
  const toast = useToast();
  const quote = useGet<Quote>(["quote", quoteId], `/quotes/${quoteId}`);
  const me = useGet<Customer>(["me"], "/customers/me");
  const [members, setMembers] = useState<MemberForm[]>([]);
  const [nominee, setNominee] = useState({ fullName: "", relationship: "SPOUSE" });
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [accepted, setAccepted] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!quote.data || !me.data || members.length) return;
    const fam = me.data.familyMembers;
    setMembers(quote.data.members.map((m) => {
      const self = m.relationship === "SELF";
      const match = self ? null : fam.find((f) => f.relationship === m.relationship && ageFrom(f.dateOfBirth) === m.age);
      return { fullName: self ? me.data.fullName : match?.fullName ?? "", relationship: m.relationship, dateOfBirth: self ? me.data.dateOfBirth ?? "" : match?.dateOfBirth ?? "",
        gender: self ? me.data.gender ?? "" : match?.gender ?? "", heightCm: "", weightKg: "", smoker: Boolean(m.smoker), preExisting: Boolean(m.preExisting), medicalHistory: "", quotedAge: m.age };
    }));
    if (me.data.nominees[0]) setNominee({ fullName: me.data.nominees[0].fullName, relationship: me.data.nominees[0].relationship });
  }, [quote.data, me.data, members.length]);
  const submit = useMutation({
    mutationFn: async () => {
      const body = {
        quoteId, documentIds: docs.map((d) => d.id), nominee: nominee.fullName ? nominee : null,
        members: members.map((m) => ({ fullName: m.fullName, relationship: m.relationship, dateOfBirth: m.dateOfBirth, gender: m.gender, smoker: m.smoker, preExisting: m.preExisting,
          heightCm: m.heightCm ? Number(m.heightCm) : null, weightKg: m.weightKg ? Number(m.weightKg) : null, medicalHistory: m.medicalHistory || null })),
      };
      const app = (await api.post<Application>("/applications", body)).data;
      return (await api.post<Application>(`/applications/${app.id}/submit`, { declarationsAccepted: true })).data;
    },
    onSuccess: (a) => { toast("Application submitted"); navigate(`/applications/${a.id}`); },
    onError: (e) => setError(errorMessage(e)),
  });
  if (quote.isLoading || me.isLoading) return <Loading />;
  if (!quote.data) return <ErrorState message={errorMessage(quote.error)} />;
  const q = quote.data;
  if (q.status !== "ACTIVE") return <Alert tone="amber">This quote is {q.status.toLowerCase()}. <Link to="/calculator" className="underline">Get a new quote</Link>.</Alert>;
  const set = (i: number, patch: Partial<MemberForm>) => setMembers((m) => m.map((x, j) => (j === i ? { ...x, ...patch } : x)));
  const ageMismatch = members.some((m) => m.dateOfBirth && ageFrom(m.dateOfBirth, new Date(q.createdAt)) !== m.quotedAge);
  const complete = members.every((m) => m.fullName && m.dateOfBirth && m.gender) && !ageMismatch && accepted;
  return (
    <>
      <PageHeader title="Insurance application" subtitle={`${q.planName} · cover ₹${lakhs(q.sumInsured)} · quote ${q.quoteNo}`} />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title="1. Insured members">
            <p className="mb-4 text-sm text-slate-600">Details must match the quote (relationship, age, smoker and pre-existing declarations). Medical history is shared only with underwriters.</p>
            <div className="space-y-5">
              {members.map((m, i) => (
                <fieldset key={i} className="rounded-lg bg-slate-50 p-4">
                  <legend className="px-1 text-sm font-semibold">{label(m.relationship)} · quoted age {m.quotedAge}</legend>
                  <div className="grid gap-3 sm:grid-cols-3">
                    <Input label="Full name" required value={m.fullName} onChange={(e) => set(i, { fullName: e.target.value })} />
                    <Input label="Date of birth" type="date" required value={m.dateOfBirth} onChange={(e) => set(i, { dateOfBirth: e.target.value })}
                      error={m.dateOfBirth && ageFrom(m.dateOfBirth, new Date(q.createdAt)) !== m.quotedAge ? `Age must be ${m.quotedAge} (as quoted)` : undefined} />
                    <Select label="Gender" required placeholder="Select" value={m.gender} onChange={(e) => set(i, { gender: e.target.value })}
                      options={[{ value: "FEMALE", label: "Female" }, { value: "MALE", label: "Male" }, { value: "OTHER", label: "Other" }]} />
                    <Input label="Height (cm)" type="number" value={m.heightCm} onChange={(e) => set(i, { heightCm: e.target.value })} />
                    <Input label="Weight (kg)" type="number" value={m.weightKg} onChange={(e) => set(i, { weightKg: e.target.value })} />
                    <div className="flex flex-col justify-end gap-1 text-sm text-slate-700"><span>Smoker: {m.smoker ? "Yes" : "No"}</span><span>Pre-existing: {m.preExisting ? "Yes" : "No"}</span></div>
                  </div>
                  {m.preExisting && <div className="mt-3"><Textarea label="Describe pre-existing conditions" value={m.medicalHistory} onChange={(e) => set(i, { medicalHistory: e.target.value })} /></div>}
                </fieldset>
              ))}
            </div>
          </Card>
          <Card title="2. Nominee">
            <div className="grid gap-3 sm:grid-cols-2">
              <Input label="Nominee name" value={nominee.fullName} onChange={(e) => setNominee({ ...nominee, fullName: e.target.value })} />
              <Select label="Relationship" value={nominee.relationship} onChange={(e) => setNominee({ ...nominee, relationship: e.target.value })}
                options={["SPOUSE", "SON", "DAUGHTER", "FATHER", "MOTHER", "BROTHER", "SISTER", "OTHER"].map((v) => ({ value: v, label: label(v) }))} />
            </div>
          </Card>
          <Card title="3. Supporting documents (optional)">
            <DocumentUploader category="APPLICATION" label="Upload medical report" onUploaded={(d) => setDocs((x) => [...x, d])} />
            {docs.length > 0 && <ul className="mt-2 text-sm text-slate-700">{docs.map((d) => <li key={d.id}>✓ {d.originalFilename}</li>)}</ul>}
          </Card>
          <Card title="4. Review and submit">
            <Checkbox checked={accepted} onChange={(e) => setAccepted(e.target.checked)}
              label="I declare that the information given is true and complete. I understand that non-disclosure of material facts may lead to rejection of claims or cancellation of the policy." />
            {error && <div className="mt-3"><Alert tone="red">{error}</Alert></div>}
            <Button className="mt-4" disabled={!complete} loading={submit.isPending} onClick={() => submit.mutate()}>Submit application</Button>
          </Card>
        </div>
        <Card title="Premium" className="h-fit"><Breakdown quote={q} /></Card>
      </div>
    </>
  );
}

export function ApplicationsPage() {
  const navigate = useNavigate();
  const [page, setPage] = useState(1);
  const { data, isLoading } = useGet<Page<ApplicationSummary>>(["applications"], "/applications", { page, pageSize: 20 });
  if (isLoading) return <Loading />;
  return (
    <>
      <PageHeader title="Applications" actions={<Link to="/quotes" className="text-sm font-medium text-brand-700">My quotes</Link>} />
      <DataTable<ApplicationSummary>
        rows={data?.items ?? []}
        onRowClick={(a) => navigate(`/applications/${a.id}`)}
        empty="No applications yet. Get a quote to start one."
        columns={[
          { header: "Application", cell: (a) => <span className="font-medium">{a.applicationNo}</span> },
          { header: "Plan", cell: (a) => a.planName },
          { header: "Cover", cell: (a) => `₹${lakhs(a.sumInsured)}` },
          { header: "Premium", cell: (a) => inr(a.premiumTotal) },
          { header: "Submitted", cell: (a) => date(a.submittedAt) },
          { header: "Status", cell: (a) => <StatusBadge status={a.status} /> },
        ]}
      />
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={setPage} />}
    </>
  );
}

export function ApplicationDetailPage() {
  const { id } = useParams();
  const qc = useQueryClient();
  const toast = useToast();
  const { data: a, isLoading, error } = useGet<Application>(["application", id], `/applications/${id}`);
  const [response, setResponse] = useState("");
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [withdrawOpen, setWithdrawOpen] = useState(false);
  const refresh = () => qc.invalidateQueries({ queryKey: ["application", id] });
  const respond = useMutation({
    mutationFn: async () => (await api.post(`/applications/${id}/respond`, { response, documentIds: docs.map((d) => d.id) })).data,
    onSuccess: () => { toast("Response sent to underwriter"); setResponse(""); setDocs([]); refresh(); },
    onError: (e) => toast(errorMessage(e), "error"),
  });
  const withdraw = useMutation({
    mutationFn: async () => (await api.post(`/applications/${id}/withdraw`)).data,
    onSuccess: () => { toast("Application withdrawn"); setWithdrawOpen(false); refresh(); },
    onError: (e) => toast(errorMessage(e), "error"),
  });
  if (isLoading) return <Loading />;
  if (!a) return <ErrorState message={errorMessage(error)} />;
  const open = a.infoRequests.find((r) => r.status === "OPEN");
  return (
    <>
      <PageHeader title={`Application ${a.applicationNo}`} subtitle={a.planName}
        actions={<>
          {a.status === "APPROVED" && <Link to={`/pay/NEW_POLICY/${a.id}`} className="inline-flex min-h-10 items-center rounded-lg bg-brand-700 px-4 text-sm font-medium text-white">Pay {inr(a.premiumTotal)}</Link>}
          {a.policyId && <Link to={`/policies/${a.policyId}`} className="inline-flex min-h-10 items-center rounded-lg bg-brand-700 px-4 text-sm font-medium text-white">View policy</Link>}
          {["DRAFT", "SUBMITTED", "UNDER_REVIEW", "INFO_REQUESTED"].includes(a.status) && <Button variant="secondary" onClick={() => setWithdrawOpen(true)}>Withdraw</Button>}
        </>} />
      {a.status === "APPROVED" && a.approvalExpiresAt && <div className="mb-4"><Alert tone="green">Approved. Please pay by {dateTime(a.approvalExpiresAt)} to start your policy.</Alert></div>}
      {a.status === "REJECTED" && <div className="mb-4"><Alert tone="red">Not approved: {a.decisionReason}</Alert></div>}
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          {open && (
            <Card title="Information requested by underwriter">
              <p className="mb-3 rounded-lg bg-violet-50 p-3 text-sm text-violet-900">{open.message}</p>
              <Textarea label="Your response" value={response} onChange={(e) => setResponse(e.target.value)} />
              <div className="mt-3"><DocumentUploader category="APPLICATION" relatedEntityType="APPLICATION" relatedEntityId={a.id} onUploaded={(d) => setDocs((x) => [...x, d])} /></div>
              {docs.length > 0 && <ul className="mt-2 text-sm">{docs.map((d) => <li key={d.id}>✓ {d.originalFilename}</li>)}</ul>}
              <Button className="mt-3" disabled={response.trim().length < 2} loading={respond.isPending} onClick={() => respond.mutate()}>Send response</Button>
            </Card>
          )}
          <Card title="Summary">
            <DescriptionList items={[["Status", <StatusBadge key="s" status={a.status} />], ["Premium", inr(a.premiumTotal)], ["Sum insured", `₹${lakhs(a.sumInsured)}`],
              ["Submitted", dateTime(a.submittedAt)], ["Nominee", a.nominee ? `${a.nominee.fullName} (${label(a.nominee.relationship)})` : "-"], ["Quote", a.quoteSnapshot.quoteNo]]} />
          </Card>
          <Card title="Insured members">
            <ul className="divide-y divide-slate-100 text-sm">{a.members.map((m) => <li key={m.memberId} className="py-2">{m.fullName} · {label(m.relationship)} · born {date(m.dateOfBirth)}</li>)}</ul>
          </Card>
          <Card title="Documents"><DocumentList ids={a.documentIds} /></Card>
        </div>
        <Card title="Progress" className="h-fit">
          <Timeline items={a.timeline.map((t) => ({ title: label(t.action), subtitle: t.actorRole ? label(t.actorRole) : undefined, at: t.at, note: t.note }))} />
        </Card>
      </div>
      <ConfirmDialog open={withdrawOpen} title="Withdraw application?" message="You will need a new quote to apply again." danger confirmLabel="Withdraw"
        loading={withdraw.isPending} onConfirm={() => withdraw.mutate()} onClose={() => setWithdrawOpen(false)} />
    </>
  );
}
