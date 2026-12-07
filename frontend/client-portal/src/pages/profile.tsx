import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";
import { useSearchParams } from "react-router";
import { z } from "zod";

import { DocumentList, DocumentUploader } from "../components/documents";
import { FormError, Input, Select } from "../components/ui/form";
import { ConfirmDialog } from "../components/ui/overlay";
import { useToast } from "../components/ui/toast";
import { Alert, Button, Card, Loading, PageHeader, StatusBadge, Tabs } from "../components/ui/ui";
import { api, errorMessage } from "../lib/api";
import { date, label } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { Customer, DocumentInfo } from "../lib/types";

type Tab = "profile" | "addresses" | "nominees" | "family" | "kyc";
const REL = ["SPOUSE", "SON", "DAUGHTER", "FATHER", "MOTHER", "BROTHER", "SISTER", "OTHER"].map((v) => ({ value: v, label: label(v) }));
const GENDER = [{ value: "FEMALE", label: "Female" }, { value: "MALE", label: "Male" }, { value: "OTHER", label: "Other" }];

function useSave(path: string, method: "post" | "put" | "delete" = "post", success = "Saved") {
  const qc = useQueryClient();
  const toast = useToast();
  return useMutation({
    mutationFn: async (body?: unknown) => (await api.request({ url: path, method, data: body })).data,
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["me"] }); toast(success); },
    onError: (e) => toast(errorMessage(e), "error"),
  });
}

const profileSchema = z.object({
  fullName: z.string().min(2).max(150), phone: z.string().regex(/^\+?[0-9]{10,15}$/, "10-15 digits"), dateOfBirth: z.string().min(1, "Required"),
  gender: z.string().min(1, "Required"), occupation: z.string().max(100).optional(), annualIncomeBand: z.string().optional(),
});

function ProfileForm({ me }: { me: Customer }) {
  const save = useSave("/customers/me", "put", "Profile updated");
  const { register, handleSubmit, formState, reset } = useForm<z.infer<typeof profileSchema>>({ resolver: zodResolver(profileSchema) });
  useEffect(() => reset({ fullName: me.fullName, phone: me.phone ?? "", dateOfBirth: me.dateOfBirth ?? "", gender: me.gender ?? "", occupation: me.occupation ?? "", annualIncomeBand: me.annualIncomeBand ?? "" }), [me, reset]);
  return (
    <form className="grid gap-4 sm:grid-cols-2" onSubmit={handleSubmit((v) => save.mutate({ ...v, occupation: v.occupation || null, annualIncomeBand: v.annualIncomeBand || null }))} noValidate>
      <Input label="Full name" required {...register("fullName")} error={formState.errors.fullName?.message} />
      <Input label="Email" value={me.email} disabled hint="Contact support to change your login email" />
      <Input label="Mobile" required {...register("phone")} error={formState.errors.phone?.message} />
      <Input label="Date of birth" type="date" required {...register("dateOfBirth")} error={formState.errors.dateOfBirth?.message} />
      <Select label="Gender" required placeholder="Select" options={GENDER} {...register("gender")} error={formState.errors.gender?.message} />
      <Input label="Occupation" {...register("occupation")} />
      <Select label="Annual income" placeholder="Prefer not to say" {...register("annualIncomeBand")}
        options={[{ value: "BELOW_5L", label: "Below ₹5 L" }, { value: "5L_10L", label: "₹5-10 L" }, { value: "10L_25L", label: "₹10-25 L" }, { value: "ABOVE_25L", label: "Above ₹25 L" }]} />
      <div className="sm:col-span-2"><Button type="submit" loading={save.isPending}>Save profile</Button></div>
    </form>
  );
}

function Addresses({ me }: { me: Customer }) {
  const add = useSave("/customers/me/addresses", "post", "Address added");
  const [del, setDel] = useState<string | null>(null);
  const remove = useSave(`/customers/me/addresses/${del}`, "delete", "Address removed");
  const { register, handleSubmit, reset } = useForm<{ line1: string; line2: string; city: string; state: string; pincode: string; addressType: string }>({ defaultValues: { addressType: "HOME" } });
  return (
    <div className="space-y-6">
      <ul className="divide-y divide-slate-100">
        {me.addresses.length === 0 && <p className="text-sm text-slate-500">No address yet.</p>}
        {me.addresses.map((a) => (
          <li key={a.id} className="flex items-start justify-between gap-3 py-3 text-sm">
            <div><p className="font-medium">{label(a.addressType)} {a.isPrimary && <StatusBadge status="ACTIVE" />}</p><p className="text-slate-600">{a.line1}{a.line2 ? `, ${a.line2}` : ""}, {a.city}, {a.state} {a.pincode}</p></div>
            <Button variant="ghost" onClick={() => setDel(a.id)}>Remove</Button>
          </li>
        ))}
      </ul>
      <form className="grid gap-3 sm:grid-cols-2" onSubmit={handleSubmit((v) => add.mutate({ ...v, line2: v.line2 || null }, { onSuccess: () => reset() }))}>
        <Select label="Type" options={["HOME", "WORK", "OTHER"].map((v) => ({ value: v, label: label(v) }))} {...register("addressType")} />
        <Input label="Address line 1" required {...register("line1", { required: true })} />
        <Input label="Address line 2" {...register("line2")} />
        <Input label="City" required {...register("city", { required: true })} />
        <Input label="State" required {...register("state", { required: true })} />
        <Input label="PIN code" required inputMode="numeric" pattern="[1-9][0-9]{5}" {...register("pincode", { required: true })} />
        <div className="sm:col-span-2"><Button type="submit" loading={add.isPending}>Add address</Button></div>
      </form>
      <ConfirmDialog open={Boolean(del)} title="Remove address?" message="This address will be deleted." danger confirmLabel="Remove" loading={remove.isPending}
        onConfirm={() => remove.mutate(undefined, { onSuccess: () => setDel(null) })} onClose={() => setDel(null)} />
    </div>
  );
}

function Nominees({ me }: { me: Customer }) {
  const add = useSave("/customers/me/nominees", "post", "Nominee added");
  const [del, setDel] = useState<string | null>(null);
  const remove = useSave(`/customers/me/nominees/${del}`, "delete", "Nominee removed");
  const { register, handleSubmit, reset } = useForm<{ fullName: string; relationship: string; dateOfBirth: string; phone: string; sharePercent: number }>();
  const total = me.nominees.reduce((s, n) => s + n.sharePercent, 0);
  return (
    <div className="space-y-6">
      <ul className="divide-y divide-slate-100">
        {me.nominees.map((n) => (
          <li key={n.id} className="flex justify-between py-3 text-sm">
            <span><span className="font-medium">{n.fullName}</span> · {label(n.relationship)} · {n.sharePercent}%</span>
            <Button variant="ghost" onClick={() => setDel(n.id)}>Remove</Button>
          </li>
        ))}
      </ul>
      <p className="text-sm text-slate-600">Allocated: {total}% of 100%</p>
      <form className="grid gap-3 sm:grid-cols-2" onSubmit={handleSubmit((v) => add.mutate({ ...v, sharePercent: Number(v.sharePercent), dateOfBirth: v.dateOfBirth || null, phone: v.phone || null }, { onSuccess: () => reset() }))}>
        <Input label="Full name" required {...register("fullName", { required: true })} />
        <Select label="Relationship" options={REL} {...register("relationship")} />
        <Input label="Date of birth" type="date" {...register("dateOfBirth")} />
        <Input label="Mobile" {...register("phone")} />
        <Input label="Share %" type="number" min={1} max={100 - total} required {...register("sharePercent", { required: true })} />
        <div className="flex items-end"><Button type="submit" loading={add.isPending} disabled={total >= 100}>Add nominee</Button></div>
      </form>
      <ConfirmDialog open={Boolean(del)} title="Remove nominee?" message="The nominee will be removed from your profile." danger confirmLabel="Remove"
        loading={remove.isPending} onConfirm={() => remove.mutate(undefined, { onSuccess: () => setDel(null) })} onClose={() => setDel(null)} />
    </div>
  );
}

function Family({ me }: { me: Customer }) {
  const add = useSave("/customers/me/family-members", "post", "Family member added");
  const [del, setDel] = useState<string | null>(null);
  const remove = useSave(`/customers/me/family-members/${del}`, "delete", "Family member removed");
  const { register, handleSubmit, reset } = useForm<{ fullName: string; relationship: string; dateOfBirth: string; gender: string }>();
  return (
    <div className="space-y-6">
      <ul className="divide-y divide-slate-100">
        {me.familyMembers.length === 0 && <p className="text-sm text-slate-500">Add family members to speed up family floater applications.</p>}
        {me.familyMembers.map((m) => (
          <li key={m.id} className="flex justify-between py-3 text-sm">
            <span><span className="font-medium">{m.fullName}</span> · {label(m.relationship)} · born {date(m.dateOfBirth)}</span>
            <Button variant="ghost" onClick={() => setDel(m.id)}>Remove</Button>
          </li>
        ))}
      </ul>
      <form className="grid gap-3 sm:grid-cols-2" onSubmit={handleSubmit((v) => add.mutate({ ...v, gender: v.gender || null }, { onSuccess: () => reset() }))}>
        <Input label="Full name" required {...register("fullName", { required: true })} />
        <Select label="Relationship" options={REL.slice(0, 5)} {...register("relationship")} />
        <Input label="Date of birth" type="date" required {...register("dateOfBirth", { required: true })} />
        <Select label="Gender" placeholder="Select" options={GENDER} {...register("gender")} />
        <div><Button type="submit" loading={add.isPending}>Add family member</Button></div>
      </form>
      <ConfirmDialog open={Boolean(del)} title="Remove family member?" message="They will be removed from your profile (existing policies are not affected)." danger
        confirmLabel="Remove" loading={remove.isPending} onConfirm={() => remove.mutate(undefined, { onSuccess: () => setDel(null) })} onClose={() => setDel(null)} />
    </div>
  );
}

function Kyc({ me }: { me: Customer }) {
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [idType, setIdType] = useState("PAN");
  const [last4, setLast4] = useState("");
  const submit = useSave("/customers/me/kyc", "post", "KYC submitted for review");
  const canSubmit = ["NOT_SUBMITTED", "REJECTED", "RESUBMISSION_REQUIRED"].includes(me.kycStatus);
  return (
    <div className="space-y-5">
      <div className="flex items-center gap-3"><span className="text-sm text-slate-600">Status</span><StatusBadge status={me.kycStatus} /></div>
      {me.kycStatus === "REJECTED" && <Alert tone="red">Rejected: {me.kycRejectionReason}. Please upload clear documents and submit again.</Alert>}
      {me.kycStatus === "RESUBMISSION_REQUIRED" && (
        <Alert tone="amber"><p className="font-medium">Please fix your KYC documents and submit again</p>
          <p className="mt-1 whitespace-pre-line">{(me.kycResubmitMessage ?? "").replace(/^We could not complete your KYC check\. Please fix the following and submit again:\n/, "")}</p></Alert>
      )}
      {me.kycStatus === "PENDING" && <Alert>Your documents are under review. We check them automatically first and a member of our team makes the final decision. We'll notify you when they are verified.</Alert>}
      {me.kycDocumentIds.length > 0 && <Card title="Submitted documents"><DocumentList ids={me.kycDocumentIds} /></Card>}
      {canSubmit && (
        <Card title="Submit KYC">
          {!me.profileComplete && <div className="mb-4"><Alert tone="amber">Complete your profile (mobile, date of birth, gender) and add an address first.</Alert></div>}
          <div className="grid gap-4 sm:grid-cols-2">
            <Select label="ID document type" value={idType} onChange={(e) => setIdType(e.target.value)}
              options={["PAN", "AADHAAR", "PASSPORT", "VOTER_ID", "DRIVING_LICENCE"].map((v) => ({ value: v, label: label(v) }))} />
            <Input label="Last 4 characters of the ID number" maxLength={4} value={last4} onChange={(e) => setLast4(e.target.value)}
              hint="We store only the last 4 characters, never the full number." />
          </div>
          <div className="mt-4">
            <DocumentUploader category="KYC" label="Upload ID document" onUploaded={(d) => setDocs((x) => [...x, d])} />
            {docs.length > 0 && <ul className="mt-2 text-sm text-slate-700">{docs.map((d) => <li key={d.id}>✓ {d.originalFilename}</li>)}</ul>}
          </div>
          <Button className="mt-4" disabled={!docs.length || last4.length !== 4 || !me.profileComplete} loading={submit.isPending}
            onClick={() => submit.mutate({ idType, idNumberLast4: last4, documentIds: docs.map((d) => d.id) }, { onSuccess: () => setDocs([]) })}>
            Submit for verification
          </Button>
        </Card>
      )}
    </div>
  );
}

export function ProfilePage() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as Tab) || "profile";
  const { data: me, isLoading, error } = useGet<Customer>(["me"], "/customers/me");
  if (isLoading) return <Loading />;
  if (!me) return <FormError message={errorMessage(error)} />;
  return (
    <>
      <PageHeader title="Profile & KYC" subtitle={me.email} />
      <Tabs<Tab> value={tab} onChange={(t) => setParams({ tab: t })}
        tabs={[{ id: "profile", label: "Personal details" }, { id: "addresses", label: "Addresses" }, { id: "nominees", label: "Nominees" }, { id: "family", label: "Family members" }, { id: "kyc", label: "KYC" }]} />
      <Card>
        {tab === "profile" && <ProfileForm me={me} />}
        {tab === "addresses" && <Addresses me={me} />}
        {tab === "nominees" && <Nominees me={me} />}
        {tab === "family" && <Family me={me} />}
        {tab === "kyc" && <Kyc me={me} />}
      </Card>
    </>
  );
}
