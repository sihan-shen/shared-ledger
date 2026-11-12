import { useEffect, useRef, useState } from "react";
import { ApiError, errorMessage, type TransactionCommand, type TransactionInfo } from "@/api/ledger-api";
import { useSession } from "@/state/session";

function restore(storageKey: string): TransactionCommand | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(storageKey) ?? "null");
    return value && typeof value.key === "string" && typeof value.action === "string" ? value : null;
  } catch { return null; }
}

/** Shared by the actual entry form and version actions; unknown outcomes keep the original command. */
export function useTransactionCommand(ledgerId: string, target: string, onSuccess: (value: TransactionInfo) => void) {
  const { api, session, checkFailure } = useSession();
  const storageKey = `transaction:${session!.user_id}:${ledgerId}:${target}`;
  const [pending, setPending] = useState(() => restore(storageKey));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  async function send(command: TransactionCommand) {
    if (busy) return;
    const retrying = pending !== null;
    setError("");
    try { sessionStorage.setItem(storageKey, JSON.stringify(command)); }
    catch { setError("无法暂存请求，请允许此站点使用会话存储后重试。"); return; }
    setPending(command);
    setBusy(true);
    try {
      const value = await api.writeTransaction(ledgerId, command);
      try { sessionStorage.removeItem(storageKey); } catch { /* A replay remains safe. */ }
      setPending(null);
      if (mounted.current) onSuccess(value);
    } catch (failure) {
      if (failure instanceof ApiError && failure.code !== "IDEMPOTENCY_CONFLICT" && ((!retrying && failure.status >= 400 && failure.status < 500)
        || failure.status === 422 || failure.code === "REVISION_CONFLICT")) {
        try { sessionStorage.removeItem(storageKey); } catch { /* Recheck the retained request after reload. */ }
        setPending(null);
      }
      setError(errorMessage(failure));
      checkFailure(failure);
    } finally { setBusy(false); }
  }

  return { pending, busy, error,
    run: (command: Omit<TransactionCommand, "key">) => { if (!pending) void send({ ...command, key: crypto.randomUUID() }); },
    retry: () => { if (pending) void send(pending); },
  };
}
