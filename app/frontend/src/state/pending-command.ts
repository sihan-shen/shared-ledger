import { useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "@/api/ledger-api";

export function restorePendingCommand<Command extends { key: string; action: string }>(
  raw: string | null,
  parse?: (raw: string) => Command | null,
): Command | null {
  if (!raw) return null;
  if (parse) return parse(raw);
  try {
    const value = JSON.parse(raw);
    return value && typeof value.key === "string" && typeof value.action === "string" ? value : null;
  } catch {
    return null;
  }
}

function loadPending<Command extends { key: string; action: string }>(
  storageKey: string,
  parse?: (raw: string) => Command | null,
): Command | null {
  try {
    return restorePendingCommand(sessionStorage.getItem(storageKey), parse);
  } catch {
    return null;
  }
}

/** Entry, review and repayment writes retain the original command after an unknown result. */
export function usePendingCommand<Command extends { key: string; action: string }, Result>(
  storageKey: string, execute: (command: Command) => Promise<Result>,
  onSuccess: (value: Result) => void, checkFailure: (failure: unknown) => void,
  parse?: (raw: string) => Command | null,
) {
  const [pending, setPending] = useState(() => loadPending(storageKey, parse));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const mounted = useRef(true);
  const sending = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  async function send(command: Command) {
    if (sending.current) return;
    const retrying = pending !== null;
    setError("");
    try { sessionStorage.setItem(storageKey, JSON.stringify(command)); }
    catch { setError("无法暂存请求，请允许此站点使用会话存储后重试。"); return; }
    setPending(command);
    sending.current = true;
    setBusy(true);
    try {
      const value = await execute(command);
      try { sessionStorage.removeItem(storageKey); } catch { /* A replay remains safe. */ }
      setPending(null);
      if (mounted.current) onSuccess(value);
    } catch (failure) {
      if (failure instanceof ApiError && failure.code !== "IDEMPOTENCY_CONFLICT" && ((!retrying && failure.status >= 400 && failure.status < 500)
        || failure.status === 422 || (failure.code === "REVISION_CONFLICT" || failure.code === "STATE_CONFLICT"))) {
        try { sessionStorage.removeItem(storageKey); } catch { /* Recheck the retained request after reload. */ }
        setPending(null);
      }
      setError(errorMessage(failure));
      checkFailure(failure);
    } finally { sending.current = false; setBusy(false); }
  }

  return { pending, busy, error,
    run: (command: Omit<Command, "key">) => { if (!pending) void send({ ...command, key: crypto.randomUUID() } as Command); },
    retry: () => { if (pending) void send(pending); },
  };
}
