import axios, { AxiosError, type AxiosRequestConfig } from "axios";

import { PORTAL } from "./config";
import type { Session } from "./types";

/**
 * One Axios instance for the whole app. The access token lives only in memory; the refresh token is an HttpOnly
 * cookie the browser sends to /api/v1/auth/refresh. A 401 triggers one silent refresh and a single retry.
 */
let accessToken: string | null = null;
let sessionListener: ((s: Session | null) => void) | null = null;

export const api = axios.create({ baseURL: "/api/v1", withCredentials: true, timeout: 20_000 });

export function setAccessToken(token: string | null): void {
  accessToken = token;
}

export function onSessionChange(listener: (s: Session | null) => void): void {
  sessionListener = listener;
}

api.interceptors.request.use((config) => {
  if (accessToken) config.headers.set("Authorization", `Bearer ${accessToken}`);
  return config;
});

let refreshing: Promise<Session | null> | null = null;

export function refreshSession(): Promise<Session | null> {
  if (!refreshing) {
    refreshing = axios
      .post<Session>(`/api/v1/auth/refresh?portal=${PORTAL}`, null, { withCredentials: true })
      .then((r) => {
        accessToken = r.data.accessToken;
        sessionListener?.(r.data);
        return r.data;
      })
      .catch(() => {
        accessToken = null;
        sessionListener?.(null);
        return null;
      })
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

api.interceptors.response.use(undefined, async (error: AxiosError) => {
  const original = error.config as (AxiosRequestConfig & { _retry?: boolean }) | undefined;
  const url = original?.url ?? "";
  if (error.response?.status === 401 && original && !original._retry && !url.startsWith("/auth/")) {
    original._retry = true;
    const session = await refreshSession();
    if (session) return api(original);
  }
  return Promise.reject(error);
});

export interface ApiError {
  status: number;
  code: string;
  message: string;
  details?: unknown;
  correlationId?: string;
}

export function toApiError(e: unknown): ApiError {
  if (axios.isAxiosError(e)) {
    const body = e.response?.data as { error?: { code?: string; message?: string; details?: unknown; correlationId?: string } } | undefined;
    if (body?.error) {
      return {
        status: e.response?.status ?? 0,
        code: body.error.code ?? "ERROR",
        message: body.error.message ?? "Something went wrong",
        details: body.error.details,
        correlationId: body.error.correlationId,
      };
    }
    if (!e.response) return { status: 0, code: "NETWORK", message: "Cannot reach the server. Is the API Gateway running?" };
    return { status: e.response.status, code: "HTTP_" + e.response.status, message: e.message };
  }
  return { status: 0, code: "UNKNOWN", message: e instanceof Error ? e.message : "Something went wrong" };
}

export function errorMessage(e: unknown): string {
  const err = toApiError(e);
  if (Array.isArray(err.details) && err.details.length) {
    const parts = err.details.map((d) => (typeof d === "string" ? d : `${(d as { field?: string }).field ?? ""} ${(d as { message?: string }).message ?? ""}`.trim()));
    return `${err.message}: ${parts.join("; ")}`;
  }
  return err.message;
}

/** Fetch a protected file (PDF/receipt) and hand it to the browser as a download. */
export async function downloadFile(path: string, fallbackName: string): Promise<void> {
  const res = await api.get<Blob>(path, { responseType: "blob" });
  const disposition = String(res.headers["content-disposition"] ?? "");
  const match = /filename="?([^";]+)"?/.exec(disposition);
  const url = URL.createObjectURL(res.data);
  const a = document.createElement("a");
  a.href = url;
  a.download = match?.[1] ?? fallbackName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export function newIdempotencyKey(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}
