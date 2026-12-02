import { useMutation, useQueryClient } from "@tanstack/react-query";

import { useToast } from "../components/ui/toast";
import { api, errorMessage } from "./api";

/** POST/PUT helper for admin actions: toasts the outcome and refreshes every query. */
export function useAction<TBody = unknown, TResult = unknown>(method: "post" | "put" = "post", success = "Done") {
  const qc = useQueryClient();
  const toast = useToast();
  return useMutation({
    mutationFn: async ({ path, body }: { path: string; body?: TBody }) => (await api.request<TResult>({ url: path, method, data: body })).data,
    onSuccess: () => { toast(success); qc.invalidateQueries(); },
    onError: (e) => toast(errorMessage(e), "error"),
  });
}
