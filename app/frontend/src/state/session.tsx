import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, LedgerApi, errorMessage, type Session } from "@/api/ledger-api";

interface SessionState {
  api: LedgerApi;
  session: Session | null | undefined;
  error: string;
  authBusy: boolean;
  setAuthBusy: (busy: boolean) => void;
  refresh: () => Promise<void>;
  accept: (session: Session | null) => void;
  checkFailure: (error: unknown) => void;
}

const SessionContext = createContext<SessionState | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [api] = useState(() => new LedgerApi());
  const [session, setSession] = useState<Session | null>();
  const [error, setError] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const generation = useRef(0);
  const refresh = useCallback(async () => {
    const current = ++generation.current;
    setError("");
    try {
      const value = await api.session();
      if (current !== generation.current) return;
      api.setSession(value);
      setSession(value);
    } catch (failure) {
      if (current !== generation.current) return;
      if (failure instanceof ApiError && failure.status === 401) {
        api.setSession(null);
        setSession(null);
      } else {
        setError(errorMessage(failure));
      }
    }
  }, [api]);

  useEffect(() => { void refresh(); }, [refresh]);

  function accept(value: Session | null) {
    ++generation.current;
    api.setSession(value);
    setSession(value);
    setError("");
  }

  const checkFailure = useCallback((failure: unknown) => {
    if (failure instanceof ApiError && (failure.status === 401 ||
      ["PASSWORD_CHANGE_REQUIRED", "INVALID_CSRF"].includes(failure.code))) {
      // A wrong current password also returns 401. Recheck instead of assuming expiry.
      void refresh();
    }
  }, [refresh]);

  return <SessionContext.Provider value={{ api, session, error, authBusy, setAuthBusy, refresh, accept, checkFailure }}>
    {children}
  </SessionContext.Provider>;
}

export function useSession(): SessionState {
  const context = useContext(SessionContext);
  if (!context) throw new Error("SessionProvider is required");
  return context;
}
