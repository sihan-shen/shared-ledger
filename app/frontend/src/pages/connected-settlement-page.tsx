import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import type { RepaymentCommand, RepaymentInfo, SettlementInfo } from "@/api/ledger-api";
import { Pagination } from "@/components/domain/pagination";
import { PendingWriteStatus } from "@/components/domain/pending-write-status";
import { RepaymentCard, repaymentStatuses } from "@/components/domain/repayment-card";
import { RepaymentForm } from "@/components/domain/repayment-form";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { memberName } from "@/lib/format";
import { centsToInput, formatMoney } from "@/lib/money";
import { usePendingCommand } from "@/state/pending-command";
import { useSession } from "@/state/session";
import { useAsyncData } from "@/state/use-async-data";

export function restoreRepaymentCommand(raw: string): RepaymentCommand | null {
  try {
    const value = JSON.parse(raw);
    if (!value || typeof value !== "object" || typeof value.key !== "string" || typeof value.action !== "string") {
      return null;
    }
    if (typeof value.amount_cents === "string") {
      if (!/^[1-9]\d*$/.test(value.amount_cents)) return null;
      const cents = Number(value.amount_cents);
      if (!Number.isSafeInteger(cents)) return null;
      return { ...value, amount_cents: cents } as RepaymentCommand;
    }
    return value as RepaymentCommand;
  } catch {
    return null;
  }
}

export function SettlementPage() {
  const { ledgerId = "" } = useParams();
  const { api, session, checkFailure } = useSession();
  const [view, setView] = useState("all");
  const [offset, setOffset] = useState(0);
  const [notice, setNotice] = useState("");
  const [prefill, setPrefill] = useState<{ payee: string; amount: string }>();

  const { data, error, reload } = useAsyncData<{ summary: SettlementInfo; items: RepaymentInfo[]; next_offset: number | null }>(
    async () => {
      const [summary, list] = await Promise.all([api.settlement(ledgerId), api.repayments(ledgerId, view, offset)]);
      return { summary, ...list };
    },
    [api, ledgerId, view, offset],
  );

  const request = usePendingCommand<RepaymentCommand, RepaymentInfo>(
    `repayment:${session!.user_id}:${ledgerId}`,
    command => api.writeRepayment(ledgerId, command),
    value => {
      setNotice(`操作已确认：${repaymentStatuses[value.status]}。`);
      setPrefill(undefined);
      reload();
    },
    checkFailure,
    restoreRepaymentCommand,
  );

  const disabled = request.busy || !!request.pending;
  const nameOf = (id: string) => memberName(data?.summary.members ?? [], id);
  const initialPayee = request.pending?.action === "CREATE" ? request.pending.payee_id : prefill?.payee;
  const initialAmount = request.pending?.action === "CREATE" && request.pending.amount_cents !== undefined
    ? centsToInput(request.pending.amount_cents) : prefill?.amount;

  return <div className="page-stack">
    <Link to="/ledgers" className="text-sm text-primary underline underline-offset-4">← 我的账本</Link>
    <h1 className="page-title">余额与还款</h1>
    <p className="text-sm text-muted-foreground">仅登记已经发生的线下还款，由收款人本人确认。本系统不发起转账；待确认记录占用额度，确认后才改变余额。</p>
    <PendingWriteStatus pending={!!request.pending} busy={request.busy} error={request.error} onRetry={request.retry} />
    {notice && <p role="status" className="text-sm">{notice}</p>}
    {error && <p role="alert" className="text-destructive">{error}</p>}
    <Button variant="outline" className="self-start" disabled={request.busy} onClick={reload}>刷新余额与还款</Button>
    {!data ? !error && <p role="status">正在读取余额与还款…</p> : <>
      <section className="grid gap-4 rounded-md border bg-card p-5">
        <h2 className="section-title">{data.summary.name} · {data.summary.scope === "OWN_HISTORY" ? "本人历史结算" : "全账本净余额"}</h2>
        {data.summary.scope === "LEDGER" && <Link to={`/ledgers/${ledgerId}/transactions`} className="text-sm text-primary underline">收支与审核 →</Link>}
        <p className="text-xs text-muted-foreground">正数应收，负数应付。可用额度已扣除所有待确认记录。</p>
        <ul className="grid gap-3">{data.summary.members.filter(m => m.balance_cents !== undefined).map(m => <li key={m.id} className="grid gap-2 border-t pt-3 text-sm">
          <div className="flex flex-wrap justify-between gap-2"><span>{m.display_name}{m.id === data.summary.membership_id && "（我）"}{m.status === "LEFT" && " · 已退出"}</span><strong>净余额 {formatMoney(m.balance_cents!)}</strong></div>
          <p className="text-xs text-muted-foreground">待付 {formatMoney(m.pending_outgoing_cents!)} · 待收 {formatMoney(m.pending_incoming_cents!)}</p>
          <p className="text-xs">可付 {formatMoney(m.available_pay_cents!)} · 可收 {formatMoney(m.available_receive_cents!)}</p>
        </li>)}</ul>
      </section>
      {data.summary.suggestions.length > 0 && <section className="grid gap-3 rounded-md border p-5"><h2 className="section-title">剩余额度还款建议</h2>
        <p className="text-xs text-muted-foreground">可部分还款，也可选择其他当前应收方。</p>
        {data.summary.suggestions.map(s => <div key={`${s.payer_id}:${s.payee_id}`} className="flex flex-wrap items-center justify-between gap-3 text-sm">
          <span>{nameOf(s.payer_id)} → {nameOf(s.payee_id)} · {formatMoney(s.amount_cents)}</span>
          {s.payer_id === data.summary.membership_id && data.summary.status === "ACTIVE" && <Button variant="outline" size="sm" disabled={disabled} onClick={() => setPrefill({ payee: s.payee_id, amount: centsToInput(s.amount_cents) })}>填入本人登记</Button>}
        </div>)}
      </section>}
      <section className="grid gap-4 rounded-md border bg-card p-5"><h2 className="section-title">登记本人还款</h2>
        {data.summary.status !== "ACTIVE" ? <p className="text-sm">账本已归档，重开后可办理还款。</p>
          : !data.summary.can_register ? <p className="text-sm">当前没有可付额度；待确认记录处理后可刷新查看。</p>
            : <RepaymentForm key={`${initialPayee ?? ""}:${initialAmount ?? ""}:${data.items.length}`} payees={data.summary.payees} disabled={disabled}
              initialPayee={initialPayee} initialAmount={initialAmount} onSave={(payee_id, amount_cents) => { setNotice(""); request.run({ action: "CREATE", payee_id, amount_cents }); }} />}
      </section>
      <section className="grid gap-4"><h2 className="section-title">还款记录{data.summary.scope === "OWN_HISTORY" && "（仅本人相关）"}</h2>
        <div className="flex flex-wrap items-center gap-3"><Label htmlFor="repayment-view">记录范围</Label>
          <select id="repayment-view" className="h-10 rounded-md border bg-background px-3 text-sm" value={view} onChange={e => { setView(e.target.value); setOffset(0); }}>
            <option value="all">全部可见记录</option><option value="incoming">我收款的</option><option value="outgoing">我付款的</option><option value="pending">待确认记录</option>
          </select></div>
        {!data.items.length && <p className="text-sm text-muted-foreground">暂无此范围内的还款记录。</p>}
        {data.items.map(item => <RepaymentCard key={`${item.id}:${item.row_revision}`} item={item} disabled={disabled} nameOf={nameOf} onAction={command => { setNotice(""); request.run(command); }} />)}
        <Pagination offset={offset} nextOffset={data.next_offset} onChange={setOffset} />
      </section>
    </>}
  </div>;
}
