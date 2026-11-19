import { useState, type FormEvent } from "react";
import type { LedgerCreation, LedgerInfo } from "@/api/ledger-api";
import { PendingWriteStatus } from "@/components/domain/pending-write-status";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { usePendingCommand } from "@/state/pending-command";

type CreateLedgerCommand = LedgerCreation & { action: "CREATE_LEDGER" };

export function restoreLedgerCreation(raw: string): CreateLedgerCommand | null {
  try {
    const value = JSON.parse(raw);
    if (!value || typeof value !== "object") return null;
    if (value.action !== undefined && value.action !== "CREATE_LEDGER") return null;
    return typeof value.key === "string" && typeof value.name === "string" && typeof value.purpose === "string"
      ? { key: value.key, action: "CREATE_LEDGER", name: value.name, purpose: value.purpose }
      : null;
  } catch {
    return null;
  }
}

export function CreateLedgerForm({
  userId,
  create,
  onCreated,
  onFailure,
}: {
  userId: string;
  create: (command: LedgerCreation) => Promise<LedgerInfo>;
  onCreated: (ledger: LedgerInfo) => void;
  onFailure: (error: unknown) => void;
}) {
  const request = usePendingCommand<CreateLedgerCommand, LedgerInfo>(
    `ledger-create:${userId}`,
    ({ key, name, purpose }) => create({ key, name, purpose }),
    onCreated,
    onFailure,
    restoreLedgerCreation,
  );
  const [name, setName] = useState(request.pending?.name ?? "");
  const [purpose, setPurpose] = useState(request.pending?.purpose ?? "");
  const [localError, setLocalError] = useState("");
  const locked = request.busy || !!request.pending;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (locked) return;
    setLocalError("");
    const normalized = { name: name.trim(), purpose: purpose.trim() };
    if (!normalized.name || Array.from(normalized.name).length > 100 || Array.from(normalized.purpose).length > 200) {
      setLocalError("账本名称须为1～100字，用途最多200字。");
      return;
    }
    request.run({ action: "CREATE_LEDGER", ...normalized });
  }

  return <form onSubmit={submit} className="grid gap-5" aria-busy={request.busy}>
    <PendingWriteStatus pending={!!request.pending} busy={request.busy} error={request.error} onRetry={request.retry} />
    <fieldset disabled={locked} className="grid min-w-0 gap-5">
      <div className="grid gap-2"><Label htmlFor="ledger-name">账本名称</Label>
        <Input id="ledger-name" value={name} onChange={event => setName(event.target.value)} required /></div>
      <div className="grid gap-2"><Label htmlFor="ledger-purpose">用途（可选）</Label>
        <Textarea id="ledger-purpose" value={purpose} onChange={event => setPurpose(event.target.value)} /></div>
    </fieldset>
    <p className="text-sm text-muted-foreground">币种为人民币（CNY）。创建后你将成为账本管理员，审核权须单独授予。</p>
    {localError && <p role="alert" className="text-sm text-destructive">{localError}</p>}
    <Button type="submit" disabled={locked}>{request.busy ? "正在确认…" : "创建账本"}</Button>
  </form>;
}
