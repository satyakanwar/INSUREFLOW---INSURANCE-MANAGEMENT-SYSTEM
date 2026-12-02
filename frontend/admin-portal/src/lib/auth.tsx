import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, onSessionChange, refreshSession, setAccessToken } from "./api";
import { LOGIN_PATH, PORTAL } from "./config";
import type { Session, User } from "./types";

type Status = "loading" | "authenticated" | "anonymous";

interface AuthState {
  status: Status;
  user: User | null;
  mfaSetupRequired: boolean;
  login: (email: string, password: string, otp?: string) => Promise<User>;
  logout: () => Promise<void>;
  hasRole: (...roles: string[]) => boolean;
  setUser: (u: User) => void;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>("loading");
  const [user, setUser] = useState<User | null>(null);
  const [mfaSetupRequired, setMfa] = useState(false);

  useEffect(() => {
    onSessionChange((s) => {
      setUser(s?.user ?? null);
      setStatus(s ? "authenticated" : "anonymous");
    });
    void refreshSession(); // restore the session from the HttpOnly refresh cookie
  }, []);

  const login = useCallback(async (email: string, password: string, otp?: string) => {
    const { data } = await api.post<Session>(LOGIN_PATH.replace("/api/v1", ""), { email, password, otp: otp || undefined });
    setAccessToken(data.accessToken);
    setUser(data.user);
    setMfa(Boolean(data.mfaSetupRequired));
    setStatus("authenticated");
    return data.user;
  }, []);

  const logout = useCallback(async () => {
    try {
      await api.post(`/auth/logout?portal=${PORTAL}`);
    } finally {
      setAccessToken(null);
      setUser(null);
      setStatus("anonymous");
    }
  }, []);

  const value = useMemo<AuthState>(
    () => ({ status, user, mfaSetupRequired, login, logout, setUser, hasRole: (...roles) => Boolean(user?.roles.some((r) => roles.includes(r))) }),
    [status, user, mfaSetupRequired, login, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
