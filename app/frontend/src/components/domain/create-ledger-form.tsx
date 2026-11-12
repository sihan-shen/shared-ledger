import { useState, type FormEvent } from "react";
import { ApiError, errorMessage, type LedgerCreation, type LedgerInfo } from "@/api/ledger-api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

function restore(key: string): LedgerCreation | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(key) ?? "null");
    return value && typeof value.key === "string" && typeof value.name === "string" && typeof value.purpose === "string" ? value : null;
  } catch { return null; }
}

export function CreateLedgerForm({ userId, create, onCreated, onFailure }: {
  userId: string;
  create: (command: LedgerCreation) => Promise<LedgerInfo>;
  onCreated: (ledger: LedgerInfo) => void;
  onFailure: (error: unknown) => void;
}) {
  // Only the pending command is retained, scoped to this account and browser tab.
  const storageKey = `ledger-create:${userId}`;
  const [pending, setPending] = useState(() => restore(storageKey));
  const [name, setName] = useState(pending?.name ?? "");
  const [purpose, setPurpose] = useState(pending?.purpose ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function clearPending() {
    try { sessionStorage.removeItem(storageKey); } catch { /* A replay remains safe. */ }
    setPending(null);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setError("");
    const normalized = { name: name.trim(), purpose: purpose.trim() };
    if (!normalized.name || Array.from(normalized.name).length > 100 || Array.from(normalized.purpose).length > 200) {
      setError("账本名称须为1～100字，用途最多200字。");
      return;
    }
    const command = pending ?? { key: crypto.randomUUID(), ...normalized };
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(command));
    } catch {
      setError("无法暂存创建请求，请允许此站点使用会话存储后重试。");
      return;
    }
    setPending(command);
    setBusy(true);
    try {
      const ledger = await create(command);
      clearPending();
      onCreated(ledger);
    } catch (failure) {
      // Invalid fields cannot have committed. Unknown outcomes must reuse the same key.
      if (failure instanceof ApiError && failure.status === 422) clearPending();
      setError(errorMessage(failure));
      onFailure(failure);
    } finally { setBusy(false); }
  }

  return <form onSubmit={submit} className="grid gap-5" aria-busy={busy}>
    <fieldset disabled={busy || pending !== null} className="grid min-w-0 gap-5">
      <div className="grid gap-2"><Label htmlFor="ledger-name">账本名称</Label>
        <Input id="ledger-name" value={name} onChange={event => setName(event.target.value)} required /></div>
      <div className="grid gap-2"><Label htmlFor="ledger-purpose">用途（可选）</Label>
        <Textarea id="ledger-purpose" value={purpose} onChange={event => setPurpose(event.target.value)} /></div>
    </fieldset>
    <p className="text-sm text-muted-foreground">币种为人民币（CNY）。创建后你将成为账本管理员，审核权须单独授予。</p>
    {pending && !busy && <p role="status" className="text-sm">创建结果尚未确认。请重试原请求，确认前保留当前内容。</p>}
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    <Button type="submit" disabled={busy}>{busy ? "正在确认…" : pending ? "重试创建请求" : "创建账本"}</Button>
  </form>;
}
