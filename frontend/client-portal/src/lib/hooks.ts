import { useQuery, type UseQueryOptions } from "@tanstack/react-query";

import { api } from "./api";

/** GET helper: useGet<Policy>(["policy", id], `/policies/${id}`). */
export function useGet<T>(key: unknown[], path: string, params?: Record<string, unknown>, options?: Partial<UseQueryOptions<T>>) {
  return useQuery<T>({
    queryKey: [...key, params ?? {}],
    queryFn: async () => (await api.get<T>(path, { params })).data,
    ...options,
  });
}
