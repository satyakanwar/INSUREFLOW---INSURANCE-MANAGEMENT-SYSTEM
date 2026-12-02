import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { Pagination } from "../components/ui/table";
import { Button, EmptyState, Loading, PageHeader, Tabs } from "../components/ui/ui";
import { api } from "../lib/api";
import { timeAgo } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { AppNotification, Page } from "../lib/types";

export function NotificationsPage() {
  const qc = useQueryClient();
  const [unread, setUnread] = useState<"all" | "unread">("all");
  const [page, setPage] = useState(1);
  const { data, isLoading } = useGet<Page<AppNotification>>(["notifications", "list"], "/notifications/me", { unread: unread === "unread", page, pageSize: 20 });
  const refresh = () => { qc.invalidateQueries({ queryKey: ["notifications"] }); qc.invalidateQueries({ queryKey: ["unread-count"] }); };
  const markAll = useMutation({ mutationFn: () => api.post("/notifications/me/read-all"), onSuccess: refresh });
  const markOne = useMutation({ mutationFn: (id: string) => api.post(`/notifications/${id}/read`), onSuccess: refresh });
  return (
    <>
      <PageHeader title="Notifications" actions={<Button variant="secondary" loading={markAll.isPending} onClick={() => markAll.mutate()}>Mark all as read</Button>} />
      <Tabs value={unread} onChange={(v) => { setUnread(v); setPage(1); }} tabs={[{ id: "all", label: "All" }, { id: "unread", label: "Unread" }]} />
      {isLoading ? <Loading /> : !data?.items.length ? <EmptyState title="No notifications" /> : (
        <ul className="divide-y divide-slate-100 rounded-xl bg-white shadow-sm ring-1 ring-slate-200">
          {data.items.map((n) => (
            <li key={n.id} className={`flex gap-4 p-4 ${n.isRead ? "" : "bg-brand-50/50"}`}>
              <span aria-hidden className={`mt-2 h-2 w-2 shrink-0 rounded-full ${n.isRead ? "bg-transparent" : "bg-brand-600"}`} />
              <div className="min-w-0 flex-1">
                <p className={`text-sm ${n.isRead ? "text-slate-800" : "font-semibold text-slate-900"}`}>{n.title}</p>
                <p className="mt-0.5 text-sm text-slate-600">{n.body}</p>
                <p className="mt-1 text-xs text-slate-500">{timeAgo(n.createdAt)} · {n.category.toLowerCase()}</p>
              </div>
              <div className="flex shrink-0 flex-col items-end gap-1">
                {n.link && <Link to={n.link} onClick={() => !n.isRead && markOne.mutate(n.id)} className="text-sm font-medium text-brand-700">Open</Link>}
                {!n.isRead && <button type="button" onClick={() => markOne.mutate(n.id)} className="text-xs text-slate-500 hover:text-slate-800">Mark read</button>}
              </div>
            </li>
          ))}
        </ul>
      )}
      {data && <Pagination page={data.page} pageSize={data.pageSize} total={data.total} onChange={setPage} />}
    </>
  );
}
