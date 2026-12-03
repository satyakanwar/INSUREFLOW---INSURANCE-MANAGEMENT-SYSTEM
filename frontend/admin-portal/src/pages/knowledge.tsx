import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type FormEvent } from "react";
import { useForm, type UseFormRegisterReturn } from "react-hook-form";
import { useSearchParams } from "react-router";
import { z } from "zod";

import { FormError, Input, Select } from "../components/ui/form";
import { ConfirmDialog, Modal } from "../components/ui/overlay";
import { DataTable, Pagination } from "../components/ui/table";
import { useToast } from "../components/ui/toast";
import { Alert, Badge, Button, Card, DescriptionList, ErrorState, Loading, PageHeader } from "../components/ui/ui";
import { api, errorMessage, toApiError } from "../lib/api";
import { dateTime, fileSize, label } from "../lib/format";
import type { KnowledgeAudience, KnowledgeDocument, KnowledgeDocumentStatus, KnowledgeDocumentType, Page } from "../lib/types";

// AI knowledge base (RAG_IMPLEMENTATION.md, "API contract": /api/v1/assistant/documents). Permission: knowledge:manage.
export const MAX_UPLOAD_MB = 20; // KNOWLEDGE_MAX_UPLOAD_MB default; the server is authoritative
const DOCUMENT_TYPES: KnowledgeDocumentType[] = ["POLICY_WORDING", "BROCHURE", "CLAIM_GUIDE", "FAQ", "PROCEDURE", "OTHER"];
const AUDIENCES: KnowledgeAudience[] = ["CUSTOMER", "STAFF", "ALL"];
const STATUSES: KnowledgeDocumentStatus[] = ["PENDING", "PROCESSING", "INDEXED", "FAILED", "DELETING"];
export const AUDIENCE_HELP: Record<KnowledgeAudience, string> = {
  CUSTOMER: "Customers and staff can get answers from this document.",
  STAFF: "Only staff can get answers from this document (internal procedures).",
  ALL: "Everyone who is signed in can get answers from this document.",
};
const AUDIENCE_LABEL: Record<KnowledgeAudience, string> = { CUSTOMER: "Customers", STAFF: "Staff only", ALL: "Everyone" };
const BUSY: KnowledgeDocumentStatus[] = ["PENDING", "PROCESSING", "DELETING"];
// BR-KB-13: a STAFF document can be limited to some staff roles (none ticked = every staff role).
export const STAFF_ROLES = ["ADMIN", "SUPER_ADMIN", "UNDERWRITER", "CLAIMS_OFFICER"] as const;
const DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
const ACCEPT = `application/pdf,.pdf,${DOCX_TYPE},.docx`;
const POLL_MS = 5000;
const KEY = "knowledge-documents";

const typeOptions = DOCUMENT_TYPES.map((v) => ({ value: v, label: label(v) }));
const audienceOptions = AUDIENCES.map((v) => ({ value: v, label: AUDIENCE_LABEL[v] }));

/** Client-side pre-check only; the server checks the content is really a PDF or a Word (.docx) document. */
export function pdfFileError(file: File | undefined | null): string | null {
  if (!file) return "Choose a PDF or Word file";
  const name = file.name.toLowerCase();
  const isPdf = file.type === "application/pdf" || (!file.type && name.endsWith(".pdf"));
  const isDocx = file.type === DOCX_TYPE || ((!file.type || file.type === "application/octet-stream") && name.endsWith(".docx"));
  if (!isPdf && !isDocx) return "Only PDF and Word (.docx) files can be uploaded";
  if (file.size === 0) return "The file is empty";
  if (file.size > MAX_UPLOAD_MB * 1024 * 1024) return `The file must be ${MAX_UPLOAD_MB} MB or smaller`;
  return null;
}

/** 409 DUPLICATE_DOCUMENT: details.documentId names the existing upload. */
function duplicateOf(e: unknown): { documentId: string | null } | null {
  const err = toApiError(e);
  if (err.status !== 409 || err.code !== "DUPLICATE_DOCUMENT") return null;
  const d = err.details as { documentId?: unknown } | null | undefined;
  return { documentId: d && typeof d === "object" && typeof d.documentId === "string" ? d.documentId : null };
}

const optionalText = (max: number) => z.string().trim().max(max, `At most ${max} characters`);
const metadataSchema = z.object({
  documentType: z.enum(DOCUMENT_TYPES, { message: "Choose a document type" }),
  audience: z.enum(AUDIENCES, { message: "Choose who can see answers from it" }),
  planCode: optionalText(50).regex(/^[A-Za-z0-9_-]*$/, "Letters, digits, - and _ only"),
  title: optionalText(200),
  allowedRoles: z.array(z.enum(STAFF_ROLES)), // checkbox group; the default value [] keeps it an array
});
const uploadSchema = metadataSchema.extend({
  file: z.custom<FileList>().superRefine((files, ctx) => {
    const msg = pdfFileError(files?.[0]);
    if (msg) ctx.addIssue({ code: "custom", message: msg });
  }),
});
type MetadataValues = z.infer<typeof metadataSchema>;
type UploadValues = z.infer<typeof uploadSchema>;

export function KnowledgeStatusBadge({ status }: { status: KnowledgeDocumentStatus }) {
  const tone = status === "INDEXED" ? "green" : status === "FAILED" ? "red" : status === "PROCESSING" ? "blue" : status === "PENDING" ? "amber" : "slate";
  return (
    <Badge tone={tone}>
      {BUSY.includes(status) && <span aria-hidden="true" className="mr-1.5 inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-current" />}
      {label(status)}
    </Badge>
  );
}

function RoleChecks({ registration }: { registration: UseFormRegisterReturn<"allowedRoles"> }) {
  return (
    <fieldset className="md:col-span-2">
      <legend className="text-sm font-medium text-slate-700">Limit to staff roles (optional)</legend>
      <p className="text-xs text-slate-500">Leave all unticked to let every staff role get answers from it.</p>
      <div className="mt-1 flex flex-wrap gap-4">
        {STAFF_ROLES.map((r) => (
          <label key={r} className="flex items-center gap-1.5 text-sm text-slate-700">
            <input type="checkbox" value={r} className="h-4 w-4 rounded border-slate-300" {...registration} /> {label(r)}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function DuplicateNotice({ documentId, onOpen }: { documentId: string | null; onOpen: (id: string) => void }) {
  return (
    <Alert tone="amber">
      <p className="font-medium">This file is already uploaded.</p>
      {documentId ? (
        <p className="mt-1">Existing document <code className="text-xs">{documentId}</code>.{" "}
          <button type="button" className="font-medium underline" onClick={() => onOpen(documentId)}>Open it</button> to edit or re-index it instead.</p>
      ) : <p className="mt-1">Find the existing document in the list below.</p>}
    </Alert>
  );
}

// ---------------------------------------------------------------- upload
export function UploadForm({ onOpen }: { onOpen: (id: string) => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [serverError, setServerError] = useState<string | null>(null);
  const [duplicate, setDuplicate] = useState<{ documentId: string | null } | null>(null);
  const { register, handleSubmit, reset, watch, formState: { errors } } = useForm<UploadValues>({
    resolver: zodResolver(uploadSchema),
    defaultValues: { documentType: "POLICY_WORDING", audience: "CUSTOMER", planCode: "", title: "", allowedRoles: [] },
  });
  const audience = watch("audience");
  const upload = useMutation({
    mutationFn: async (v: UploadValues) => {
      const form = new FormData();
      form.append("file", v.file[0]);
      form.append("documentType", v.documentType);
      form.append("audience", v.audience);
      if (v.planCode) form.append("planCode", v.planCode);
      if (v.title) form.append("title", v.title);
      if (v.audience === "STAFF" && v.allowedRoles.length) form.append("allowedRoles", v.allowedRoles.join(","));
      return (await api.post<KnowledgeDocument>("/assistant/documents", form)).data;
    },
    onSuccess: (doc) => {
      toast(`Uploaded "${doc.title || doc.filename}"; indexing has started`);
      reset();
      void qc.invalidateQueries({ queryKey: [KEY] });
    },
    onError: (e) => {
      const dup = duplicateOf(e);
      if (dup) setDuplicate(dup);
      else setServerError(errorMessage(e));
    },
  });
  return (
    <Card title="Upload a document">
      <form noValidate aria-label="Upload a document" className="space-y-4" onSubmit={handleSubmit((v) => { setServerError(null); setDuplicate(null); upload.mutate(v); })}>
        <FormError message={serverError} />
        {duplicate && <DuplicateNotice documentId={duplicate.documentId} onOpen={onOpen} />}
        <div className="grid gap-4 md:grid-cols-2">
          <Input label="File" type="file" accept={ACCEPT} required error={errors.file?.message}
            hint={`PDF or Word (.docx), up to ${MAX_UPLOAD_MB} MB.`} {...register("file")} />
          <Input label="Title" placeholder="Defaults to the file name" error={errors.title?.message} {...register("title")} />
          <Select label="Document type" required options={typeOptions} error={errors.documentType?.message} {...register("documentType")} />
          <Select label="Audience" required options={audienceOptions} error={errors.audience?.message}
            hint={AUDIENCE_HELP[audience] ?? undefined} {...register("audience")} />
          <Input label="Plan code" placeholder="Optional, e.g. HEALTH_GOLD" hint="Link the document to one plan, if it is plan-specific."
            error={errors.planCode?.message} {...register("planCode")} />
          {audience === "STAFF" && <RoleChecks registration={register("allowedRoles")} />}
        </div>
        <div className="flex justify-end"><Button type="submit" loading={upload.isPending}>Upload</Button></div>
      </form>
    </Card>
  );
}

// ---------------------------------------------------------------- detail
function EditMetadata({ doc, onDone }: { doc: KnowledgeDocument; onDone: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [serverError, setServerError] = useState<string | null>(null);
  const { register, handleSubmit, watch, formState: { errors } } = useForm<MetadataValues>({
    resolver: zodResolver(metadataSchema),
    defaultValues: {
      title: doc.title, documentType: doc.documentType, audience: doc.audience, planCode: doc.planCode ?? "",
      allowedRoles: (doc.allowedRoles ?? []) as MetadataValues["allowedRoles"],
    },
  });
  const audience = watch("audience");
  const save = useMutation({
    mutationFn: async (v: MetadataValues) =>
      (await api.patch<KnowledgeDocument>(`/assistant/documents/${doc.id}`, {
        ...(v.title ? { title: v.title } : {}), documentType: v.documentType, audience: v.audience, planCode: v.planCode || null,
        allowedRoles: v.audience === "STAFF" ? v.allowedRoles : [],
      })).data,
    onSuccess: () => { toast("Metadata saved; the document will be re-indexed"); void qc.invalidateQueries({ queryKey: [KEY] }); onDone(); },
    onError: (e) => setServerError(errorMessage(e)),
  });
  return (
    <form noValidate className="space-y-3" onSubmit={handleSubmit((v) => { setServerError(null); save.mutate(v); })}>
      <FormError message={serverError} />
      <Input label="Title" error={errors.title?.message} {...register("title")} />
      <Select label="Document type" options={typeOptions} error={errors.documentType?.message} {...register("documentType")} />
      <Select label="Audience" options={audienceOptions} error={errors.audience?.message} hint={AUDIENCE_HELP[audience] ?? undefined} {...register("audience")} />
      <Input label="Plan code" hint="Leave empty to clear it." error={errors.planCode?.message} {...register("planCode")} />
      {audience === "STAFF" && <RoleChecks registration={register("allowedRoles")} />}
      <p className="text-xs text-slate-500">Saving re-queues the document for indexing.</p>
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={onDone}>Cancel</Button>
        <Button type="submit" loading={save.isPending}>Save</Button>
      </div>
    </form>
  );
}

function DocumentDetail({ id, onClose, onOpen }: { id: string; onClose: () => void; onOpen: (id: string) => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const fileInput = useRef<HTMLInputElement>(null);
  const [editing, setEditing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [duplicate, setDuplicate] = useState<{ documentId: string | null } | null>(null);
  const { data: doc, isLoading, isError, error, refetch } = useQuery({
    queryKey: [KEY, "detail", id],
    queryFn: async () => (await api.get<KnowledgeDocument>(`/assistant/documents/${id}`)).data,
    refetchInterval: (q) => (q.state.data && BUSY.includes(q.state.data.status) ? POLL_MS : false),
  });
  const done = (msg: string) => () => { setActionError(null); setDuplicate(null); toast(msg); void qc.invalidateQueries({ queryKey: [KEY] }); };
  const fail = (e: unknown) => { const dup = duplicateOf(e); if (dup) setDuplicate(dup); else setActionError(errorMessage(e)); };

  const replace = useMutation({
    mutationFn: async (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return (await api.put<KnowledgeDocument>(`/assistant/documents/${id}/file`, form)).data;
    },
    onSuccess: done("File replaced; a new version is being indexed"),
    onError: fail,
  });
  const reindex = useMutation({
    mutationFn: async () => (await api.post<KnowledgeDocument>(`/assistant/documents/${id}/reindex`)).data,
    onSuccess: done("Re-indexing has started"),
    onError: fail,
  });
  const remove = useMutation({
    mutationFn: async () => (await api.delete<KnowledgeDocument>(`/assistant/documents/${id}`)).data,
    onSuccess: () => { done("Document is being deleted")(); setConfirmDelete(false); onClose(); },
    onError: (e) => { setConfirmDelete(false); fail(e); },
  });

  const deleting = doc?.status === "DELETING";
  const busyReason = deleting ? "Not available while the document is being deleted." : undefined;
  return (
    <Modal open title={doc ? doc.title || doc.filename : "Knowledge document"} onClose={onClose}>
      {isLoading ? <Loading /> : isError || !doc ? <ErrorState message={errorMessage(error)} onRetry={() => void refetch()} /> : editing ? (
        <EditMetadata doc={doc} onDone={() => setEditing(false)} />
      ) : (
        <div className="space-y-4">
          {doc.status === "FAILED" && (
            <Alert tone="red"><p className="font-medium">Indexing failed</p><p className="mt-1">{doc.errorMessage || "No reason was recorded. Try re-indexing."}</p></Alert>
          )}
          <div className="flex items-center gap-2"><KnowledgeStatusBadge status={doc.status} />
            {BUSY.includes(doc.status) && <span className="text-xs text-slate-500">Refreshing automatically...</span>}</div>
          <DescriptionList items={[
            ["File", doc.filename],
            ["Type", label(doc.documentType)],
            ["Audience", AUDIENCE_LABEL[doc.audience] ?? doc.audience],
            ["Staff roles", doc.audience === "STAFF" ? (doc.allowedRoles?.length ? doc.allowedRoles.map(label).join(", ") : "All staff roles") : "-"],
            ["Format", doc.contentType === DOCX_TYPE ? "Word (.docx)" : "PDF"],
            ["Plan code", doc.planCode ?? "-"],
            ["Version", doc.version],
            ["Size", fileSize(doc.sizeBytes)],
            ["Pages", doc.pageCount ?? "-"],
            ["Chunks", doc.chunkCount ?? "-"],
            ["Embedding model", doc.embeddingModel ?? "-"],
            ["Indexed", dateTime(doc.indexedAt)],
            ["Uploaded", dateTime(doc.createdAt)],
            ["Updated", dateTime(doc.updatedAt)],
            ["Uploaded by", <code key="u" className="break-all text-xs">{doc.uploadedBy}</code>],
            ["Document id", <code key="i" className="break-all text-xs">{doc.id}</code>],
          ]} />
          <div>
            <p className="text-xs font-medium uppercase tracking-wide text-slate-500">SHA-256</p>
            <code className="mt-0.5 block break-all text-xs text-slate-800">{doc.sha256}</code>
          </div>
          <FormError message={actionError} />
          {duplicate && <DuplicateNotice documentId={duplicate.documentId} onOpen={(other) => { setDuplicate(null); onOpen(other); }} />}
          <input ref={fileInput} type="file" accept={ACCEPT} className="sr-only" aria-label="Replacement file" tabIndex={-1}
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              const msg = pdfFileError(f);
              if (msg) { setActionError(msg); return; }
              setActionError(null);
              if (f) replace.mutate(f);
            }} />
          <div className="flex flex-wrap justify-end gap-2 border-t border-slate-200 pt-4">
            <Button variant="secondary" disabled={deleting} title={busyReason} onClick={() => setEditing(true)}>Edit metadata</Button>
            <Button variant="secondary" disabled={deleting} title={busyReason} loading={replace.isPending} onClick={() => fileInput.current?.click()}>Replace file</Button>
            <Button variant="secondary" disabled={deleting} title={busyReason} loading={reindex.isPending} onClick={() => reindex.mutate()}>Re-index</Button>
            <Button variant="danger" disabled={deleting} title={busyReason} onClick={() => setConfirmDelete(true)}>Delete</Button>
          </div>
          {busyReason && <p className="text-right text-xs text-slate-500">{busyReason}</p>}
        </div>
      )}
      <ConfirmDialog open={confirmDelete} title="Delete document" danger confirmLabel="Delete" loading={remove.isPending}
        message={<>Delete <strong>{doc?.title || doc?.filename}</strong> from the knowledge base? The assistant will stop using it once clean-up finishes.</>}
        onConfirm={() => remove.mutate()} onClose={() => setConfirmDelete(false)} />
    </Modal>
  );
}

// ---------------------------------------------------------------- page
function ReindexAllButton() {
  const qc = useQueryClient();
  const toast = useToast();
  const [confirm, setConfirm] = useState(false);
  const run = useMutation({
    mutationFn: async () => (await api.post<{ queued: number }>("/assistant/documents/reindex-all")).data,
    onSuccess: (r) => { setConfirm(false); toast(`Re-indexing ${r.queued} document(s)`); void qc.invalidateQueries({ queryKey: [KEY] }); },
    onError: (e) => { setConfirm(false); toast(errorMessage(e), "error"); },
  });
  return (
    <>
      <Button variant="secondary" onClick={() => setConfirm(true)}>Re-index all</Button>
      <ConfirmDialog open={confirm} title="Re-index all documents" confirmLabel="Re-index all" loading={run.isPending}
        message="Use this after changing the embedding model or search index. Every document is processed again; answers keep using the current index until each document is done."
        onConfirm={() => run.mutate()} onClose={() => setConfirm(false)} />
    </>
  );
}

export function KnowledgeBasePage() {
  const [params, setParams] = useSearchParams();
  const page = Number(params.get("page") ?? 1);
  const set = (patch: Record<string, string>) => setParams({ ...Object.fromEntries(params), page: "1", ...patch });
  const [selected, setSelected] = useState<string | null>(null);
  const [q, setQ] = useState(params.get("q") ?? "");
  const filters = {
    status: params.get("status") || undefined,
    audience: params.get("audience") || undefined,
    documentType: params.get("documentType") || undefined,
    q: params.get("q") || undefined,
    page,
    pageSize: 20,
  };
  const list = useQuery({
    queryKey: [KEY, "list", filters],
    queryFn: async () => (await api.get<Page<KnowledgeDocument>>("/assistant/documents", { params: filters })).data,
    refetchInterval: (query) => (query.state.data?.items.some((d) => BUSY.includes(d.status)) ? POLL_MS : false),
  });
  const onSearch = (e: FormEvent) => { e.preventDefault(); set({ q: q.trim() }); };
  return (
    <>
      <PageHeader title="AI Knowledge Base" subtitle="PDF and Word documents the AI assistant answers from. Answers cite these documents; nothing outside them is used."
        actions={<ReindexAllButton />} />
      <UploadForm onOpen={setSelected} />
      <div className="mb-4 mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Select label="Status" value={params.get("status") ?? ""} placeholder="All" onChange={(e) => set({ status: e.target.value })} options={STATUSES.map((v) => ({ value: v, label: label(v) }))} />
        <Select label="Audience" value={params.get("audience") ?? ""} placeholder="All" onChange={(e) => set({ audience: e.target.value })} options={audienceOptions} />
        <Select label="Document type" value={params.get("documentType") ?? ""} placeholder="All" onChange={(e) => set({ documentType: e.target.value })} options={typeOptions} />
        <form onSubmit={onSearch} role="search">
          <Input label="Search" placeholder="Title or file name, then Enter" value={q} onChange={(e) => setQ(e.target.value)} />
        </form>
      </div>
      {list.isLoading ? <Loading /> : list.isError ? <ErrorState message={errorMessage(list.error)} onRetry={() => void list.refetch()} /> : (
        <DataTable<KnowledgeDocument> rows={list.data?.items ?? []} onRowClick={(d) => setSelected(d.id)}
          empty={Object.values(filters).some((v) => typeof v === "string") ? "No documents match these filters." : "No documents yet. Upload a PDF or Word file above."}
          columns={[
            { header: "Document", cell: (d) => <div className="min-w-0 max-w-xs"><p className="truncate font-medium">{d.title || d.filename}</p><p className="truncate text-xs text-slate-500">{d.filename}</p></div> },
            { header: "Type", cell: (d) => label(d.documentType) },
            { header: "Audience", cell: (d) => AUDIENCE_LABEL[d.audience] ?? d.audience },
            { header: "Plan", cell: (d) => d.planCode ?? "-" },
            { header: "Version", cell: (d) => `v${d.version}` },
            { header: "Status", cell: (d) => <KnowledgeStatusBadge status={d.status} /> },
            { header: "Chunks", cell: (d) => d.chunkCount ?? "-" },
            { header: "Updated", cell: (d) => dateTime(d.updatedAt) },
          ]} />
      )}
      {list.data && <Pagination page={list.data.page} pageSize={list.data.pageSize} total={list.data.total} onChange={(p) => set({ page: String(p) })} />}
      {selected && <DocumentDetail key={selected} id={selected} onClose={() => setSelected(null)} onOpen={setSelected} />}
    </>
  );
}
