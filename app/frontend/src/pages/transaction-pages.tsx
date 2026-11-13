import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { errorMessage, type CategoryInfo, type TransactionInput, type TransactionType, type LedgerFigures, type LedgerInfo, type MemberInfo, type TransactionAction, type TransactionInfo } from "@/api/ledger-api";
import { ConfirmAction } from "@/components/domain/confirm-action";
import { TransactionForm } from "@/components/domain/transaction-form";
import { PendingWriteStatus } from "@/components/domain/pending-write-status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { formatMoney } from "@/lib/money";
import { isValidReason } from "@/lib/validation";
import { useSession } from "@/state/session";
import { useTransactionCommand } from "@/state/transaction-command";

const statuses: Record<TransactionInfo["status"], string> = { DRAFT: "草稿", PENDING: "待审核", APPROVED: "已审核", REJECTED: "已驳回", WITHDRAWN: "已撤回", VOID: "已作废", SUPERSEDED: "已被更正替代" };
const nameOf = (members: MemberInfo[], id: string | null) => members.find(m => m.id === id)?.display_name ?? "历史成员";
type Context = { ledger: LedgerInfo; members: MemberInfo[]; categories: CategoryInfo[] };

function useEntryContext(ledgerId: string, versionId?: string, revision = 0) {
  const { api, checkFailure } = useSession();
  const [data, setData] = useState<Context & { version?: TransactionInfo }>();
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    setData(undefined); setError("");
    Promise.all([api.getLedger(ledgerId), api.members(ledgerId), api.categories(ledgerId), versionId ? api.transaction(ledgerId,versionId) : Promise.resolve(undefined)])
      .then(([ledger,members,categories,version]) => { if (active) setData({ledger,members,categories,version}); })
      .catch(failure => { if (active) { setError(errorMessage(failure)); checkFailure(failure); } });
    return () => { active = false; };
  },[api,checkFailure,ledgerId,versionId,revision]);
  return {data,error};
}

export function TransactionListPage() {
  const { ledgerId = "" } = useParams();
  const { api, checkFailure } = useSession();
  const [view, setView] = useState("approved");
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [data, setData] = useState<{ ledger: LedgerInfo; members: MemberInfo[]; items: TransactionInfo[]; next_offset: number|null; figures: LedgerFigures }>();
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true; setData(undefined); setError("");
    Promise.all([api.getLedger(ledgerId),api.members(ledgerId),api.transactions(ledgerId,view,offset),api.figures(ledgerId)])
      .then(([ledger,members,list,figures]) => { if (active) setData({ledger,members,...list,figures}); })
      .catch(failure => { if (active) { setError(errorMessage(failure)); checkFailure(failure); } });
    return () => { active = false; };
  },[api,checkFailure,ledgerId,view,offset,revision]);
  return <div className="page-stack">
    <Link to={`/ledgers/${ledgerId}`} className="text-sm text-primary underline underline-offset-4">← 返回账本</Link>
    <div className="flex flex-wrap items-center justify-between gap-4"><h1 className="page-title">收支与审核</h1>
      {data?.ledger.status === "ACTIVE" && <div className="flex flex-wrap gap-3"><Button asChild><Link to={`/ledgers/${ledgerId}/transactions/new`}>记一笔支出</Link></Button><Button asChild variant="outline"><Link to={`/ledgers/${ledgerId}/transactions/new/income`}>记一笔收入</Link></Button></div>}</div>
    <div className="flex flex-wrap items-center gap-3"><Label htmlFor="transaction-view">记录范围</Label>
      <select id="transaction-view" className="h-10 rounded-md border bg-background px-3 text-sm" value={view} onChange={e => {setView(e.target.value);setOffset(0);}}>
        <option value="approved">已审核生效</option><option value="mine">我创建的收支</option><option value="pending">待我审核</option><option value="all">全部可见记录</option>
      </select><Button variant="outline" onClick={() => setRevision(n => n+1)}>刷新记录</Button></div>
    {error && <p role="alert" className="text-destructive">{error}</p>}
    {!data ? !error && <p role="status">正在读取记录…</p> : <>
      <section className="grid gap-4 rounded-md border bg-card p-5">
        <h2 className="section-title">{data.ledger.name} · 正式金额</h2>
        <Link to={`/ledgers/${ledgerId}/changes`} className="text-sm text-primary underline">更正／作废申请与审核 →</Link>
        <Link to={`/ledgers/${ledgerId}/settlement`} className="text-sm text-primary underline">余额与还款 →</Link>
        <p className="text-xs text-muted-foreground">整个账本，仅计当前生效的已审核记录；不随下方记录范围变化。净余额包含已确认还款；待确认还款不改变余额。</p>
        <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3">{[["总支出",data.figures.expense_cents],["总收入",data.figures.income_cents],[`${data.figures.month} 支出`,data.figures.month_expense_cents]].map(([label,value]) => <div key={label}><dt className="text-xs text-muted-foreground">{label}</dt><dd className="mt-2 text-lg font-semibold">{formatMoney(Number(value))}</dd></div>)}</dl>
        <ul className="grid gap-2 border-t pt-4 text-sm">{data.figures.members.map(member => <li key={member.membership_id} className="flex justify-between gap-3"><span>{nameOf(data.members,member.membership_id)} · 净余额</span><span>{formatMoney(member.balance_cents)}</span></li>)}</ul>
        <p className="text-xs text-muted-foreground">余额正数为应收，负数为应付。本月支出按发生日期和北京时间归属月份。</p>
      </section>
      {!data.items.length ? <p className="rounded-md border border-dashed p-8 text-center text-sm text-muted-foreground">暂无此范围内的记录。</p> : <ul className="grid gap-3">{data.items.map(item => <li key={item.id}>
        <Link className="grid gap-3 rounded-md border bg-card p-5 hover:border-primary" to={`/ledgers/${ledgerId}/transactions/${item.id}`}>
          <div className="flex flex-wrap items-center justify-between gap-3"><span className="font-semibold">{formatMoney(item.amount_cents)} · {item.type === "EXPENSE" ? "支出" : "收入"}</span><Badge variant="outline">{statuses[item.status]}</Badge></div>
          <p className="break-words text-sm">{item.note || "未填写说明"}</p><p className="text-xs text-muted-foreground">{item.occurred_on} · {nameOf(data.members,item.entered_by_membership_id)}录入 · {nameOf(data.members,item.cash_actor_membership_id)}经手</p>
        </Link></li>)}</ul>}
      <div className="flex gap-3"><Button variant="outline" disabled={offset===0} onClick={() => setOffset(n => Math.max(0,n-50))}>上一页</Button><Button variant="outline" disabled={data.next_offset===null} onClick={() => setOffset(data.next_offset!)}>下一页</Button></div>
    </>}
  </div>;
}

export function TransactionEntryPage({ type: newType = "EXPENSE" }: { type?: TransactionType }) {
  const { ledgerId = "", versionId } = useParams();
  const navigate = useNavigate();
  const [revision, setRevision] = useState(0);
  const {data,error} = useEntryContext(ledgerId,versionId,revision);
  const request = useTransactionCommand(ledgerId,versionId ?? (newType === "INCOME" ? "new-income" : "new"), value => navigate(`/ledgers/${ledgerId}/transactions/${value.id}`,{replace:true}));
  const initial: TransactionInput | undefined = request.pending?.data ?? (data?.version ? {
    type:data.version.type,amount_cents:data.version.amount_cents,occurred_on:data.version.occurred_on,category_id:data.version.category_id,
    cash_actor_membership_id:data.version.cash_actor_membership_id,note:data.version.note,
    allocation_mode:"SPECIFIED",shares:data.version.allocations,
  } : undefined);
  const type = data?.version?.type ?? newType;
  const label = type === "INCOME" ? "收入" : "支出";
  return <section className="mx-auto grid max-w-xl gap-5 rounded-md border bg-card p-6">
    <Link to={`/ledgers/${ledgerId}/transactions${versionId ? `/${versionId}` : ""}`} className="text-sm text-primary underline underline-offset-4">← 返回记录</Link>
    <h1 className="page-title">{versionId ? `编辑未生效${label}` : `记一笔${label}`}</h1>
    <PendingWriteStatus pending={!!request.pending} busy={request.busy} error={request.error} onRetry={request.retry} />
    {error ? <><p role="alert" className="text-destructive">{error}</p><Button variant="outline" onClick={() => setRevision(n => n+1)}>重新读取</Button></>
      : !data ? <p role="status">正在读取录入选项…</p>
        : versionId && !data.version?.can_edit ? <p>当前记录不能由你编辑，请返回详情检查状态。</p>
          : <TransactionForm key={`${data.version?.row_revision ?? "new"}`} members={data.members} categories={data.categories} cashActorId={data.ledger.membership_id} type={type}
            initial={initial} disabled={request.busy || !!request.pending || data.ledger.status !== "ACTIVE"}
            onSave={input => request.run(versionId ? {action:"EDIT",version_id:versionId,expected_revision:data.version!.row_revision,data:input} : {action:"CREATE_DRAFT",data:input})} />}
  </section>;
}

export function TransactionDetailPage() {
  const { ledgerId = "", versionId = "" } = useParams();
  const [revision, setRevision] = useState(0);
  const {data,error} = useEntryContext(ledgerId,versionId,revision);
  const [notice, setNotice] = useState("");
  const [reason, setReason] = useState("");
  const [localError, setLocalError] = useState("");
  const request = useTransactionCommand(ledgerId,versionId,value => {setNotice(`已确认操作，当前状态：${statuses[value.status]}。`);setReason("");setRevision(n => n+1);});
  const version = data?.version;
  function act(action: TransactionAction) {
    if (!version || request.busy || request.pending) return;
    setLocalError("");setNotice("");
    if ((["REJECT", "WITHDRAW", "VOID"].includes(action)) && !isValidReason(reason)) {
      setLocalError("撤回、驳回或作废须填写1～200字原因。");return;
    }
    request.run({action,version_id:versionId,expected_revision:version.row_revision,
      ...(["REJECT","WITHDRAW","VOID"].includes(action) ? {reason:reason.trim()} : {})});
  }
  const disabled = request.busy || !!request.pending;
  return <div className="page-stack">
    <Link to={`/ledgers/${ledgerId}/transactions`} className="text-sm text-primary underline underline-offset-4">← 收支与审核</Link>
    <h1 className="page-title">收支详情</h1>
    {version && <p className="text-sm text-muted-foreground">第 {version.version_no} 版</p>}
    <PendingWriteStatus pending={!!request.pending} busy={request.busy} error={request.error} onRetry={request.retry} />
    {notice && <p role="status" className="text-sm">{notice}</p>}
    {localError && <p role="alert" className="text-sm text-destructive">{localError}</p>}
    {error && <p role="alert" className="text-destructive">{error}</p>}
    <Button variant="outline" className="self-start" onClick={() => setRevision(n => n+1)}>重新读取当前记录</Button>
    {!data || !version ? !error && <p role="status">正在读取详情…</p> : <>
      <section className="grid gap-5 rounded-md border bg-card p-6">
        <div className="flex flex-wrap justify-between gap-3"><h2 className="text-2xl font-semibold">{formatMoney(version.amount_cents)} · {version.type === "INCOME" ? "收入" : "支出"}</h2><Badge variant="outline">{statuses[version.status]}</Badge></div>
        <p className="whitespace-pre-wrap break-words">{version.note || "未填写说明"}</p>
        <dl className="grid gap-3 text-sm"><div><dt className="text-muted-foreground">发生日期／分类</dt><dd>{version.occurred_on} · {data.categories.find(c => c.id===version.category_id)?.name ?? "未记录名称"}</dd></div>
          <div><dt className="text-muted-foreground">原收支创建者</dt><dd>{nameOf(data.members,version.created_by_membership_id)}</dd></div>
          <div><dt className="text-muted-foreground">录入人／实际{version.type === "INCOME" ? "收款人" : "付款人"}</dt><dd>{nameOf(data.members,version.entered_by_membership_id)}／{nameOf(data.members,version.cash_actor_membership_id)}</dd></div>
          <div><dt className="text-muted-foreground">录入时间（北京时间）</dt><dd>{version.created_at ? new Date(version.created_at).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai"}) : "未记录"}</dd></div>
          {version.reviewed_by_membership_id && <div><dt className="text-muted-foreground">审核人</dt><dd>{nameOf(data.members,version.reviewed_by_membership_id)}</dd></div>}
          {version.reviewed_at && <div><dt className="text-muted-foreground">审核时间（北京时间）</dt><dd>{new Date(version.reviewed_at).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai"})}</dd></div>}
          {version.reason && <div><dt className="text-muted-foreground">{version.status === "VOID" ? "作废原因" : "撤回／驳回原因"}</dt><dd className="whitespace-pre-wrap">{version.reason}</dd></div>}
          {version.voided_from_status && <div><dt className="text-muted-foreground">作废前状态</dt><dd>{statuses[version.voided_from_status]}</dd></div>}
          {version.voided_by_membership_id && <div><dt className="text-muted-foreground">作废人</dt><dd>{nameOf(data.members,version.voided_by_membership_id)}</dd></div>}
          {version.voided_at && <div><dt className="text-muted-foreground">作废时间（北京时间）</dt><dd>{new Date(version.voided_at).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai"})}</dd></div>}
        </dl>
        <div className="grid gap-3 border-t pt-4"><h3 className="font-medium">{version.type === "EXPENSE" ? "承担明细" : "受益明细"}</h3>{version.allocations.map(share => <div key={share.membership_id} className="flex justify-between gap-3 text-sm"><span>{nameOf(data.members,share.membership_id)}</span><span>{formatMoney(share.amount_cents)}</span></div>)}</div>
        <p className="text-sm text-muted-foreground">{version.status === "SUPERSEDED" ? "此历史版本已被更正替代，不重复计入正式金额。" : version.status === "VOID" ? "已作废，不计入正式统计或余额，原记录和分配保留。" : version.effective ? "当前生效版本，已计入正式金额。" : "尚未生效，不计入正式统计或余额。"}</p>
      </section>
      <div className="flex flex-wrap gap-4 text-sm text-primary underline">
        <Link to={`/ledgers/${ledgerId}/transactions/${versionId}/versions`}>版本历史</Link>
        <Link to={`/ledgers/${ledgerId}/changes?transaction=${version.transaction_id}`}>更正／作废申请记录</Link>
        {version.current_version_id && version.current_version_id !== version.id && <Link to={`/ledgers/${ledgerId}/transactions/${version.current_version_id}`}>查看当前生效版本</Link>}
        {version.pending_change_request_id && <Link to={`/ledgers/${ledgerId}/changes/${version.pending_change_request_id}`}>查看待处理申请</Link>}
        {version.can_request_refund && <Link to={`/ledgers/${ledgerId}/transactions/${versionId}/refund`}>登记商家退款调整</Link>}
        {version.can_request_void && <Link to={`/ledgers/${ledgerId}/transactions/${versionId}/void-request`}>申请作废生效记录</Link>}
        {version.can_request_correction && <Link to={`/ledgers/${ledgerId}/transactions/${versionId}/correction`}>发起更正申请</Link>}
      </div>
      <section className="grid gap-4 rounded-md border bg-card p-6">
        <h2 className="section-title">处理记录</h2><p className="text-sm text-muted-foreground">录入人与审核人须为不同成员；管理员身份本身没有审核权。</p>
        <div className="flex flex-wrap gap-3">
          {version.can_edit && <Button asChild variant="outline" disabled={disabled}><Link to={`/ledgers/${ledgerId}/transactions/${versionId}/edit`} onClick={e => {if(disabled)e.preventDefault();}}>编辑内容</Link></Button>}
          {version.can_submit && <Button disabled={disabled} onClick={() => act("SUBMIT")}>提交审核</Button>}
          {version.can_approve && <ConfirmAction title={`通过这笔${version.type === "EXPENSE" ? "支出" : "收入"}？`} description="通过后计入正式金额和成员余额，当前记录不能再直接修改。" confirmLabel="确认通过审核" onConfirm={() => act("APPROVE")} trigger={<Button disabled={disabled}>通过审核</Button>} />}
        </div>
        {(version.can_withdraw || version.can_reject || version.can_void) && <div className="grid gap-3"><Label htmlFor="transaction-reason">处理原因（必填，最多200字）</Label><Textarea id="transaction-reason" disabled={disabled} value={reason} onChange={e => setReason(e.target.value)} />
          <div className="flex gap-3">{version.can_withdraw && <Button variant="outline" disabled={disabled} onClick={() => act("WITHDRAW")}>填写原因并撤回</Button>}{version.can_reject && <Button variant="outline" disabled={disabled} onClick={() => act("REJECT")}>填写原因并驳回</Button>}</div>
          {version.can_void && <ConfirmAction title="作废这笔未生效记录？" description="保留原内容、分配和作废原因。作废后不能编辑、恢复、提交或审核。" confirmLabel="确认作废" onConfirm={() => act("VOID")} trigger={<Button variant="outline" disabled={disabled || !reason.trim()}>作废记录</Button>} />}
        </div>}
        {version.status === "VOID" && <p className="text-sm text-muted-foreground">本笔已作废，为终态；需要重新记录时请新建。</p>}
        {version.status === "APPROVED" && <p className="text-sm text-muted-foreground">本笔已审核，不能编辑、撤回或再次提交。</p>}
      </section>
    </>}
  </div>;
}
