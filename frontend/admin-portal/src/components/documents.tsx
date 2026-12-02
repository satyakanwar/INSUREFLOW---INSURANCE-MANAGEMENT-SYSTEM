import { useMutation, useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { api, downloadFile, errorMessage } from "../lib/api";
import { fileSize } from "../lib/format";
import type { DocumentInfo, Page } from "../lib/types";
import { Button, StatusBadge } from "./ui/ui";

const ACCEPT = "application/pdf,image/png,image/jpeg";

export function DocumentUploader({ category, relatedEntityType, relatedEntityId, onUploaded, label = "Upload document" }:
  { category: string; relatedEntityType?: string; relatedEntityId?: string; onUploaded: (doc: DocumentInfo) => void; label?: string }) {
  const input = useRef<HTMLInputElement>(null);
  const [error, setError] = useState<string | null>(null);
  const upload = useMutation({
    mutationFn: async (file: File) => {
      const form = new FormData();
      form.append("file", file);
      form.append("category", category);
      if (relatedEntityType && relatedEntityId) {
        form.append("relatedEntityType", relatedEntityType);
        form.append("relatedEntityId", relatedEntityId);
      }
      return (await api.post<DocumentInfo>("/documents", form)).data;
    },
    onSuccess: (doc) => { setError(null); onUploaded(doc); },
    onError: (e) => setError(errorMessage(e)),
  });
  return (
    <div>
      <input ref={input} type="file" accept={ACCEPT} className="sr-only" aria-label={label}
        onChange={(e) => { const f = e.target.files?.[0]; if (f) upload.mutate(f); e.target.value = ""; }} />
      <Button variant="secondary" loading={upload.isPending} onClick={() => input.current?.click()}>{label}</Button>
      <p className="mt-1 text-xs text-slate-500">PDF, PNG or JPEG, up to 10 MB.</p>
      {error && <p role="alert" className="mt-1 text-xs text-red-600">{error}</p>}
    </div>
  );
}

export function DocumentRow({ doc }: { doc: DocumentInfo }) {
  const [busy, setBusy] = useState(false);
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 py-2">
      <div className="min-w-0">
        <p className="truncate text-sm font-medium text-slate-900">{doc.originalFilename}</p>
        <p className="text-xs text-slate-500">{doc.category} · {fileSize(doc.sizeBytes)}{doc.rejectionReason ? ` · ${doc.rejectionReason}` : ""}</p>
      </div>
      <div className="flex items-center gap-2">
        <StatusBadge status={doc.status} />
        <Button variant="ghost" loading={busy} onClick={async () => { setBusy(true); try { await downloadFile(`/documents/${doc.id}/content`, doc.originalFilename); } finally { setBusy(false); } }}>
          Download
        </Button>
      </div>
    </li>
  );
}

export function DocumentList({ ids, relatedEntityId, category }: { ids?: string[]; relatedEntityId?: string; category?: string }) {
  const { data, isLoading } = useQuery({
    queryKey: ["documents", ids?.join(","), relatedEntityId, category],
    queryFn: async () => {
      if (ids) return Promise.all(ids.map(async (id) => (await api.get<DocumentInfo>(`/documents/${id}`)).data));
      return (await api.get<Page<DocumentInfo>>("/documents", { params: { relatedEntityId, category, pageSize: 50 } })).data.items;
    },
  });
  if (isLoading) return <p className="text-sm text-slate-500">Loading documents...</p>;
  if (!data?.length) return <p className="text-sm text-slate-500">No documents.</p>;
  return <ul className="divide-y divide-slate-100">{data.map((d) => <DocumentRow key={d.id} doc={d} />)}</ul>;
}
