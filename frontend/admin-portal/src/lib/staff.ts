import { useQuery } from "@tanstack/react-query";

import { api } from "./api";
import type { Page, User } from "./types";

/** Staff directory for showing names instead of ids (assigned underwriter/officer). */
export function useStaff() {
  const { data } = useQuery({
    queryKey: ["staff-directory"],
    queryFn: async () => (await api.get<Page<User>>("/users", { params: { userType: "staff", pageSize: 100 } })).data.items,
    staleTime: 60_000,
  });
  const byId = new Map((data ?? []).map((u) => [u.id, u]));
  return { staff: data ?? [], name: (id: string | null | undefined) => (id ? byId.get(id)?.fullName ?? "Unknown user" : "Unassigned") };
}
