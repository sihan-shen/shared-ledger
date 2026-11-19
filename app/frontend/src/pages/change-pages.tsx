import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import type { CategoryInfo, ChangeCommand, ChangeInfo, LedgerInfo, MemberInfo, RefundDetails, TransactionInfo, TransactionInput } from "@/api/ledger-api";
import { ConfirmAction } from "@/components/domain/confirm-action";
import { CorrectionComparison } from "@/components/domain/correction-comparison";
import { Pagination } from "@/components/domain/pagination";
import { PendingWriteStatus } from "@/components/domain/pending-write-status";
import { TransactionForm } from "@/components/domain/transaction-form";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { formatBeijingTime, memberName, transactionToInput } from "@/lib/format";
import { formatMoney } from "@/lib/money";
import { isValidReason } from "@/lib/validation";
import { usePendingCommand } from "@/state/pending-command";
import { useSession } from "@/state/session";
import { useAsyncData } from "@/state/use-async-data";

const statuses = { PENDING: "待处理", APPROVED: "已通过", REJECTED: "已驳回", WITHDRAWN: "已撤回" };
type Context = { ledger: LedgerInfo; members: MemberInfo[]; categories: CategoryInfo[]; base: TransactionInfo; change?: ChangeInfo };

function useChangeContext(ledgerId: string, versionId: string | undefined, requestId: string | undefined, resubmit = false) {
  const { api } = useSession();
  return useAsyncData<Context>(async () => {
    const [ledger, members, categories, change, version] = await Promise.all([
      api.getLedger(ledgerId),
      api.members(ledgerId),
      api.categories(ledgerId),
      requestId ? api.change(ledgerId, requestId) : Promise.resolve(undefined),
      versionId ? api.transaction(ledgerId, versionId) : Promise.resolve(undefined),
    ]);
    const base = resubmit && change?.current_version_id
      ? await api.transaction(ledgerId, change.current_version_id)
      : version ?? change!.base_version;
    return { ledger, members, categories, change, base };
  }, [api, ledgerId, versionId, requestId, resubmit]);
}

export function ChangeEntryPage({ resubmit = false, voidRequest = false, refundRequest = false }: { resubmit?: boolean; voidRequest?: boolean; refundRequest?: boolean }) {
  const { ledgerId = "", versionId, requestId } = useParams();
  const { api, session, checkFailure } = useSession();
  const navigate = useNavigate();
  const { data, error, reload } = useChangeContext(ledgerId, versionId, requestId, resubmit);
  const edit = !!requestId && !resubmit;
  const target = edit ? requestId! : resubmit ? `resubmit:${requestId}` : `new:${refundRequest ? "refund:" : voidRequest ? "void:" : ""}${versionId}`;
  const request = usePendingCommand<ChangeCommand, ChangeInfo>(
    `change:${session!.user_id}:${ledgerId}:${target}`,
    command => api.writeChange(ledgerId, command),
    value => navigate(`/ledgers/${ledgerId}/changes/${value.id}`, { replace: true }),
    checkFailure,
  );
  const initial = request.pending?.data ?? data?.change?.proposed ?? (data ? transactionToInput(data.base) : undefined);
  const initialReason = request.pending?.reason ?? data?.change?.reason ?? "";
  const isRefund = refundRequest || data?.change?.purpose === "REFUND";
  const isVoid = voidRequest || data?.change?.kind === "VOID";
  const allowed = data && (edit ? data.change?.can_edit : isRefund ? data.base.can_request_refund : isVoid ? data.base.can_request_void : data.base.can_request_correction);
  return <div className="page-stack">
    <Link to={`/ledgers/${ledgerId}/changes`} className="text-sm text-primary underline">← 更正／作废申请</Link>
    <h1 className="page-title">{isRefund ? "商家退款原支出调整" : isVoid ? "申请作废生效记录" : edit ? "编辑待处理更正" : "发起更正申请"}</h1>
    <p className="text-sm text-muted-foreground">处理前原账继续生效。所有申请须独立审核：更正通过后生成新版本，作废通过后整笔退出正式计算；原记录和已确认还款保留。</p>
    <PendingWriteStatus pending={!!request.pending} busy={request.busy} error={request.error} onRetry={request.retry} />
    {error && <p role="alert" className="text-destructive">{error}</p>}
    <Button variant="outline" className="self-start" onClick={reload}>重新读取依据和权限</Button>
    {!data ? !error && <p role="status">正在读取更正依据…</p> : !allowed ? <p>当前不能发起或修改此申请，请读取当前生效版本／待处理申请。</p> : isRefund ? <RefundEditor key={`${data.change?.row_revision ?? data.base.id}`} data={data} initial={initial!} initialReason={initialReason} initialRefund={request.pending?.refund_metadata ?? data.change?.refund_metadata ?? undefined} fullInitially={(request.pending?.kind ?? data.change?.kind) === "VOID"} edit={edit} disabled={request.busy || !!request.pending} onSave={(kind, proposed, reason, refund) => request.run(edit ? { action: "EDIT", request_id: requestId, expected_revision: data.change!.row_revision, data: proposed, reason, purpose: "REFUND", refund_metadata: refund } : { action: "CREATE", kind, transaction_id: data.base.transaction_id, base_version_id: data.base.id, expected_revision: data.base.row_revision, data: proposed, reason, purpose: "REFUND", refund_metadata: refund })} /> : isVoid ? <VoidProposal base={data.base} initialReason={initialReason} disabled={request.busy || !!request.pending} onSave={reason => request.run({ action: "CREATE", kind: "VOID", transaction_id: data.base.transaction_id, base_version_id: data.base.id, expected_revision: data.base.row_revision, reason })} /> : <ProposalEditor key={`${data.change?.row_revision ?? data.base.id}`}
      data={data} initial={initial!} initialReason={initialReason} edit={edit} resubmit={resubmit}
      disabled={request.busy || !!request.pending} onSave={(proposed, reason) => {
        request.run(edit ? { action: "EDIT", request_id: requestId, expected_revision: data.change!.row_revision, data: proposed, reason }
          : { action: "CREATE", transaction_id: data.base.transaction_id, base_version_id: data.base.id, expected_revision: data.base.row_revision, data: proposed, reason });
      }} />}
  </div>;
}

function RefundEditor({ data, initial, initialReason, initialRefund, fullInitially, edit, disabled, onSave }: {
  data: Context; initial: TransactionInput; initialReason: string; initialRefund?: RefundDetails;
  fullInitially: boolean; edit: boolean; disabled: boolean;
  onSave: (kind: "CORRECTION" | "VOID", proposed: TransactionInput | undefined, reason: string, refund: RefundDetails) => void;
}) {
  const [full, setFull] = useState(fullInitially);
  const [reason, setReason] = useState(initialReason);
  const [agreement, setAgreement] = useState(initialRefund?.agreement ?? "");
  const [error, setError] = useState("");
  const base = data.base;
  function save(proposed?: TransactionInput) {
    if (disabled) return;
    setError("");
    const amount = base.amount_cents - (proposed?.amount_cents ?? 0);
    if (amount <= 0 || !isValidReason(reason) || !isValidReason(agreement)) {
      setError("请减少原支出，并填写1～200字原因和已达成的协商结论。"); return;
    }
    onSave(full ? "VOID" : "CORRECTION", proposed, reason.trim(), { amount_cents: amount, received_by_membership_id: base.cash_actor_membership_id, agreement: agreement.trim() });
  }
  const fields = <>
    <p className="text-sm text-muted-foreground">退款收款人：{memberName(data.members, base.cash_actor_membership_id, "原付款成员")}</p>
    <div className="grid gap-2"><Label htmlFor="refund-reason">退款原因</Label><Textarea id="refund-reason" required value={reason} onChange={e => setReason(e.target.value)} /></div>
    <div className="grid gap-2"><Label htmlFor="refund-agreement">已达成的线下协商结论</Label><Textarea id="refund-agreement" required value={agreement} onChange={e => setAgreement(e.target.value)} /></div>
  </>;
  return <section className="grid gap-5 rounded-md border bg-card p-5">
    <p>原支出 V{base.version_no} · {formatMoney(base.amount_cents)} · {base.occurred_on}</p>
    <p className="text-sm text-muted-foreground">当前仅支持商家实际退回原付款人；退给其他成员时暂不办理此调整。仅在商家已退款且相关成员协商一致后提交。退款额为原额减去退款后支出；保持原日期、分类及付款人。原确认还款保留，成员间实际退钱另记反向还款，不另记退款收入。</p>
    <label className="flex min-h-10 items-center gap-2"><input type="checkbox" checked={full} disabled={disabled || edit} onChange={e => setFull(e.target.checked)} />全额退款，申请作废原支出</label>
    {full ? <form className="grid gap-4" onSubmit={e => { e.preventDefault(); save(); }}><p>本次退款 {formatMoney(base.amount_cents)}；原全部承担退出计算，不恢复原账。</p><fieldset disabled={disabled} className="grid gap-4">{fields}</fieldset><Button type="submit" disabled={disabled}>提交全额退款作废申请</Button></form>
      : <TransactionForm members={data.members} categories={data.categories} cashActorId={base.cash_actor_membership_id} type="EXPENSE" initial={{ ...initial, type: "EXPENSE", occurred_on: base.occurred_on, category_id: base.category_id, cash_actor_membership_id: base.cash_actor_membership_id }} disabled={disabled} historical={{ base: transactionToInput(base), removed: edit ? data.change!.removed_left_relations : [] }} adjustmentOnly amountLabel="退款后支出金额（元）" submitLabel={edit ? "保存退款更正申请" : "提交部分退款更正申请"} helpText="请填写退款后的完整承担结果；独立审核通过前仍按原账计算。" onSave={save}>{fields}</TransactionForm>}
    {error && <p role="alert" className="text-destructive">{error}</p>}
  </section>;
}

function VoidProposal({ base, initialReason, disabled, onSave }: {
  base: TransactionInfo; initialReason: string; disabled: boolean; onSave: (reason: string) => void;
}) {
  const [reason, setReason] = useState(initialReason);
  const [error, setError] = useState("");
  return <form className="grid gap-4 rounded-md border bg-card p-5" onSubmit={event => {
    event.preventDefault();
    if (disabled) return;
    setError("");
    if (!isValidReason(reason)) { setError("作废原因须为1～200字。"); return; }
    onSave(reason.trim());
  }}>
    <p>依据 V{base.version_no} · {base.type === "INCOME" ? "收入" : "支出"} {formatMoney(base.amount_cents)} · {base.occurred_on}</p>
    <p className="text-sm text-muted-foreground">申请不会立即改账。通过后整笔作废且不可恢复，原内容和分配保留；已确认还款仍真实有效。</p>
    <Label htmlFor="void-request-reason">作废原因（必填）</Label><Textarea id="void-request-reason" required disabled={disabled} value={reason} onChange={e => setReason(e.target.value)} />
    {error && <p role="alert" className="text-destructive">{error}</p>}
    <Button type="submit" disabled={disabled}>提交作废申请</Button>
  </form>;
}

function ProposalEditor({ data, initial, initialReason, disabled, edit, resubmit, onSave }: {
  data: Context; initial: TransactionInput; initialReason: string; disabled: boolean; edit: boolean; resubmit: boolean;
  onSave: (proposed: TransactionInput, reason: string) => void;
}) {
  const [reason, setReason] = useState(initialReason);
  const [error, setError] = useState("");
  return <section className="grid gap-4 rounded-md border bg-card p-5">
    <p className="text-sm">依据 V{data.base.version_no} · 原金额 {formatMoney(data.base.amount_cents)} · {data.base.occurred_on}</p>
    <TransactionForm members={data.members} categories={data.categories} cashActorId={data.base.cash_actor_membership_id}
      type={data.base.type} initial={initial} disabled={disabled} historical={{ base: transactionToInput(data.base), removed: edit && !resubmit ? data.change!.removed_left_relations : [] }}
      submitLabel={edit ? "保存更正申请" : "提交更正申请"} helpText="提交或编辑申请不会改变原账金额，须由独立审核员处理。"
      onSave={proposed => { setError(""); if (!isValidReason(reason)) { setError("更正原因须为1～200字。"); return; } onSave(proposed, reason.trim()); }}>
      <div className="grid gap-2"><Label htmlFor="correction-reason">更正原因（必填）</Label><Textarea id="correction-reason" required value={reason} onChange={e => setReason(e.target.value)} /></div>
    </TransactionForm>{error && <p role="alert" className="text-destructive">{error}</p>}
  </section>;
}

export function ChangeDetailPage() {
  const { ledgerId = "", requestId = "" } = useParams();
  const { api, session, checkFailure } = useSession();
  const { data, error, reload } = useChangeContext(ledgerId, undefined, requestId);
  const [reason, setReason] = useState("");
  const [notice, setNotice] = useState("");
  const [localError, setLocalError] = useState("");
  const request = usePendingCommand<ChangeCommand, ChangeInfo>(
    `change:${session!.user_id}:${ledgerId}:${requestId}`,
    command => api.writeChange(ledgerId, command),
    value => { setNotice(`操作已确认：${statuses[value.status]}。`); setReason(""); reload(); },
    checkFailure,
  );
  const change = data?.change;
  const label = change?.kind === "VOID" ? "作废" : "更正";
  const disabled = request.busy || !!request.pending;
  function act(action: ChangeCommand["action"]) {
    if (!change || disabled) return;
    setLocalError(""); setNotice("");
    if (action === "REJECT" && !isValidReason(reason)) { setLocalError("驳回须填写1～200字原因。"); return; }
    request.run({ action, request_id: requestId, expected_revision: change.row_revision, ...(action === "REJECT" ? { reason: reason.trim() } : {}) });
  }
  const name = (id: string) => memberName(data?.members ?? [], id);
  return <div className="page-stack">
    <Link to={`/ledgers/${ledgerId}/changes`} className="text-sm text-primary underline">← 更正／作废申请</Link><h1 className="page-title">{label}申请详情</h1>
    <PendingWriteStatus pending={!!request.pending} busy={request.busy} error={request.error} onRetry={request.retry} />
    {notice && <p role="status">{notice}</p>}{localError && <p role="alert" className="text-destructive">{localError}</p>}{error && <p role="alert" className="text-destructive">{error}</p>}
    <Button variant="outline" className="self-start" disabled={request.busy} onClick={reload}>刷新申请与权限</Button>
    {!data || !change ? !error && <p role="status">正在读取申请…</p> : <>
      <section className="grid gap-3 rounded-md border bg-card p-5"><h2 className="section-title">第 {change.attempt_no} 次{change.purpose === "REFUND" && "退款"}{label}申请 · {statuses[change.status]}</h2>
        <p>申请人：{name(change.applicant_id)} · {formatBeijingTime(change.created_at)}</p><p className="whitespace-pre-wrap">{label}原因：{change.reason}</p>
        {change.handled_by && <p>处理人：{name(change.handled_by)} · {formatBeijingTime(change.handled_at)}</p>}{change.decision_reason && <p className="whitespace-pre-wrap">处理说明：{change.decision_reason}</p>}
        <p className="text-sm text-muted-foreground">审核员须同时不同于申请人和依据版本录入人。申请未通过时原账继续有效。</p>
      </section>
      {change.refund_metadata && <section className="grid gap-3 rounded-md border bg-card p-5"><h2 className="section-title">商家退款资料（仅管理员发起）</h2><p>退款金额：{formatMoney(change.refund_metadata.amount_cents)} · 实际收款人：{name(change.refund_metadata.received_by_membership_id)}</p><p className="whitespace-pre-wrap">协商结论：{change.refund_metadata.agreement}</p><p className="text-sm text-muted-foreground">下方为退款后的承担结果；全额退款时全部承担作废。已确认真实还款保留，实际退钱另记反向还款，不新增退款收入。</p></section>}
      {change.proposed ? <CorrectionComparison base={data.base} proposed={change.proposed} members={data.members} categories={data.categories} /> : <section className="grid gap-3 rounded-md border bg-card p-5"><h2 className="section-title">整笔作废范围</h2><p>V{data.base.version_no} · {data.base.type === "INCOME" ? "收入" : "支出"} {formatMoney(data.base.amount_cents)} · {data.base.occurred_on}</p><p className="whitespace-pre-wrap">{data.base.note || "未填写说明"}</p><p>通过后整笔退出正式金额和余额计算，原内容、分配及真实已确认还款保留；不能恢复。</p><Link to={`/ledgers/${ledgerId}/transactions/${data.base.id}`} className="text-primary underline">查看原记录完整内容与分配</Link></section>}
      <div className="flex flex-wrap gap-3">
        {change.can_edit && <Button asChild variant="outline" disabled={disabled}><Link to={`/ledgers/${ledgerId}/changes/${requestId}/edit`} onClick={e => { if (disabled) e.preventDefault(); }}>编辑拟议内容</Link></Button>}
        {change.can_withdraw && <ConfirmAction title={`撤回这次${label}申请？`} description="原账保持不变，当前申请保留；重新提交将建立新一次申请。" onConfirm={() => act("WITHDRAW")} trigger={<Button variant="outline" disabled={disabled}>撤回申请</Button>} />}
        {change.can_approve && <ConfirmAction title={label === "作废" ? "通过作废并使原账退出计算？" : "通过更正并替换生效版本？"} description={label === "作废" ? "整笔作废且不可恢复；原账、分配和已确认还款保留，余额和必要还款撤销一起提交。" : "新版本生效，旧版本保留为历史；统计、余额和必要还款撤销将一起提交。"} confirmLabel={`确认通过${label}`} onConfirm={() => act("APPROVE")} trigger={<Button disabled={disabled}>通过{label}</Button>} />}
      </div>
      {change.can_reject && <div className="grid gap-3"><Label htmlFor="change-decision-reason">驳回原因</Label><Textarea id="change-decision-reason" disabled={disabled} value={reason} onChange={e => setReason(e.target.value)} /><Button variant="outline" className="justify-self-start" disabled={disabled} onClick={() => act("REJECT")}>填写原因并驳回</Button></div>}
      {(change.status === "REJECTED" || change.status === "WITHDRAWN") && change.applicant_id === data.ledger.membership_id && data.ledger.status === "ACTIVE" && <Link to={`/ledgers/${ledgerId}/changes/${requestId}/resubmit`} className="text-primary underline">修改后重新申请（保留本次记录）</Link>}
      <div className="flex flex-wrap gap-4 text-sm text-primary underline">{change.current_version_id ? <Link to={`/ledgers/${ledgerId}/transactions/${change.current_version_id}`}>查看当前生效版本</Link> : <span className="text-muted-foreground">当前无生效版本（已作废）</span>}<Link to={`/ledgers/${ledgerId}/transactions/${change.base_version_id}/versions`}>查看版本历史</Link></div>
    </>}
  </div>;
}

export function ChangeListPage() {
  const { ledgerId = "" } = useParams();
  const [search] = useSearchParams();
  const transactionId = search.get("transaction") ?? undefined;
  const { api } = useSession();
  const [view, setView] = useState("all");
  const [offset, setOffset] = useState(0);
  const { data, error, reload } = useAsyncData(() => api.changes(ledgerId, view, offset, transactionId), [api, ledgerId, view, offset, transactionId]);
  return <div className="page-stack"><Link to={`/ledgers/${ledgerId}/transactions`} className="text-sm text-primary underline">← 收支与审核</Link><h1 className="page-title">更正／作废申请与审核</h1>
    <div className="flex flex-wrap items-center gap-3"><Label htmlFor="change-view">申请范围</Label><select id="change-view" className="h-10 rounded-md border bg-background px-3" value={view} onChange={e => { setView(e.target.value); setOffset(0); }}><option value="all">全部有权申请</option><option value="mine">我发起的</option><option value="pending">待我审核</option></select><Button variant="outline" onClick={reload}>刷新申请列表</Button></div>
    {error && <p role="alert" className="text-destructive">{error}</p>}{!data ? !error && <p role="status">正在读取申请…</p> : <>
      {!data.items.length && <p>暂无此范围内申请。</p>}{data.items.map(c => <Link key={c.id} to={`/ledgers/${ledgerId}/changes/${c.id}`} className="grid gap-2 rounded-md border bg-card p-5"><strong>第 {c.attempt_no} 次{c.purpose === "REFUND" && "退款"}{c.kind === "VOID" ? "作废" : "更正"} · {statuses[c.status]}</strong><p>V{c.base_version.version_no} · {formatMoney(c.base_version.amount_cents)} → {c.proposed ? formatMoney(c.proposed.amount_cents) : "整笔退出计算"}</p><p className="break-words text-sm">{c.reason}</p></Link>)}
      <Pagination offset={offset} nextOffset={data.next_offset} onChange={setOffset} />
    </>}
  </div>;
}

export function VersionHistoryPage() {
  const { ledgerId = "", versionId = "" } = useParams();
  const { api } = useSession();
  const { data, error } = useAsyncData(() => api.versionHistory(ledgerId, versionId), [api, ledgerId, versionId]);
  return <div className="page-stack"><Link to={`/ledgers/${ledgerId}/transactions`} className="text-sm text-primary underline">← 收支与审核</Link><h1 className="page-title">版本历史</h1>
    {error && <p role="alert" className="text-destructive">{error}</p>}{!data ? !error && <p role="status">正在读取版本历史…</p> : data.items.map(v => <Link key={v.id} to={`/ledgers/${ledgerId}/transactions/${v.id}`} className="grid gap-2 rounded-md border bg-card p-5"><strong>V{v.version_no} · {formatMoney(v.amount_cents)} · {v.effective ? "当前生效" : v.status === "SUPERSEDED" ? "已被更正替代" : v.status === "VOID" ? "已作废" : "未生效"}</strong><p className="text-sm">{v.occurred_on} · {v.note || "未填写说明"}</p></Link>)}
  </div>;
}
