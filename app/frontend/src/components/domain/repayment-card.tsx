import { useState } from "react";
import type { RepaymentCommand, RepaymentInfo } from "@/api/ledger-api";
import { ConfirmAction } from "@/components/domain/confirm-action";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { formatRepaymentMoney } from "@/lib/repayment-money";
import { isValidReason } from "@/lib/validation";

export const repaymentStatuses: Record<RepaymentInfo["status"], string> = {
  PENDING: "待收款人确认", CONFIRMED: "已确认到账", REJECTED: "已拒绝", CANCELLED: "已撤销",
};
const time = (value: string) => new Date(value).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" });

export function RepaymentCard({ item, disabled, nameOf, onAction }: {
  item: RepaymentInfo; disabled: boolean; nameOf: (id: string) => string;
  onAction: (command: Omit<RepaymentCommand, "key">) => void;
}) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  function act(action: "CONFIRM" | "REJECT" | "CANCEL") {
    setError("");
    if (action === "REJECT" && !isValidReason(reason)) {
      setError("请填写1～200字的拒绝原因。"); return;
    }
    onAction({ action, repayment_id: item.id, expected_revision: item.row_revision,
      ...(action === "REJECT" ? { reason: reason.trim() } : {}) });
  }
  return <article className="grid gap-4 rounded-md border bg-card p-5">
    <div className="flex flex-wrap items-center justify-between gap-3"><h3 className="font-semibold">{nameOf(item.payer_id)} → {nameOf(item.payee_id)} · {formatRepaymentMoney(item.amount_cents)}</h3>
      <Badge variant="outline">{repaymentStatuses[item.status]}</Badge></div>
    <p className="text-xs text-muted-foreground">登记：{time(item.created_at)}{item.handled_at && ` · 处理：${time(item.handled_at)}`}</p>
    {item.reason && <p className="whitespace-pre-wrap break-words text-sm">{item.cancellation_kind === "BALANCE_CHANGE" ? "自动撤销原因" : "处理原因"}：{item.reason}</p>}
    {item.trigger && <div className="grid gap-1 break-all text-xs text-muted-foreground">
      <p>触发操作：{item.trigger.action === "APPROVE" ? "收支审核生效" : item.trigger.action === "CONFIRM_REPAYMENT" ? "确认还款" : item.trigger.action === "APPROVE_CHANGE" ? "收支更正／作废生效" : item.trigger.action}</p>
      <p>操作编号：{item.trigger.operation_id}</p><p>触发时间：{time(item.trigger.created_at)}</p>
    </div>}
    {(item.can_confirm || item.can_cancel) && <div className="flex flex-wrap gap-3">
      {item.can_confirm && <ConfirmAction title="确认实际收到这笔还款？" description={`请核对已收到 ${formatRepaymentMoney(item.amount_cents)}。确认后更新双方余额。`} confirmLabel="确认已到账" onConfirm={() => act("CONFIRM")} trigger={<Button disabled={disabled}>确认到账</Button>} />}
      {item.can_cancel && <ConfirmAction title="撤销这笔待确认还款？" description="撤销登记并释放额度，双方余额保持不变。" confirmLabel="确认撤销登记" onConfirm={() => act("CANCEL")} trigger={<Button variant="outline" disabled={disabled}>撤销登记</Button>} />}
    </div>}
    {item.can_reject && <div className="grid gap-3"><Label htmlFor={`reject-${item.id}`}>拒绝原因</Label>
      <Textarea id={`reject-${item.id}`} disabled={disabled} value={reason} onChange={e => setReason(e.target.value)} />
      <Button className="justify-self-start" variant="outline" disabled={disabled} onClick={() => act("REJECT")}>填写原因并拒绝</Button>
    </div>}
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
  </article>;
}
