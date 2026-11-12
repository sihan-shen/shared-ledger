import { useState, type FormEvent } from "react";
import type { CategoryInfo, ExpenseInput, MemberInfo } from "@/api/ledger-api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { beijingToday, isValidOccurredOn } from "@/lib/dates";
import { formatMoney, parseMoney, splitEqually } from "@/lib/money";

export function ExpenseForm({ members, categories, payerId, initial, disabled, onSave }: {
  members: MemberInfo[]; categories: CategoryInfo[]; payerId: string;
  initial?: ExpenseInput; disabled: boolean; onSave: (data: ExpenseInput) => void;
}) {
  const [amount, setAmount] = useState(initial ? (initial.amount_cents / 100).toFixed(2) : "");
  const [occurredOn, setOccurredOn] = useState(initial?.occurred_on ?? beijingToday());
  const [category, setCategory] = useState(initial?.category_id ?? categories.find(c => c.enabled && c.type === "EXPENSE")?.id ?? "");
  const [payer, setPayer] = useState(initial?.cash_actor_membership_id ?? payerId);
  const [note, setNote] = useState(initial?.note ?? "");
  const [mode, setMode] = useState<"EQUAL" | "SPECIFIED">(initial?.allocation_mode ?? "EQUAL");
  const [selected, setSelected] = useState(initial?.shares.map(item => item.membership_id) ?? members.filter(m => m.status === "ACTIVE").map(m => m.id));
  const [specified, setSpecified] = useState<Record<string,string>>(Object.fromEntries(initial?.shares.map(item => [item.membership_id, item.amount_cents === null ? "" : (item.amount_cents / 100).toFixed(2)]) ?? []));
  const [error, setError] = useState("");
  const ordered = members.filter(m => selected.includes(m.id)).sort((a,b) => a.join_seq-b.join_seq);
  const total = parseMoney(amount);
  const equal = total ? splitEqually(total, ordered.map(m => m.id)) : [];
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (disabled) return;
    setError("");
    if (total === null || !isValidOccurredOn(occurredOn) || Array.from(note).length > 200) {
      setError("请核对金额（0.01～99,999.99元）、非未来日期及说明（最多200字）。"); return;
    }
    if (!members.some(m => m.id === payer && m.status === "ACTIVE") || !ordered.length || ordered.some(m => m.status !== "ACTIVE")) {
      setError("请选择在册付款人及至少一名在册承担人；付款人可以不承担。"); return;
    }
    if (!categories.some(c => c.id === category && c.enabled && c.type === "EXPENSE")) {
      setError("请选择启用的支出分类。"); return;
    }
    const shares = ordered.map(member => {
      const text = specified[member.id]?.trim() ?? "";
      const zero = /^\d{1,5}(\.\d{1,2})?$/.test(text) && Number(text) === 0;
      return { membership_id: member.id, amount_cents: mode === "EQUAL" ? null : zero ? 0 : parseMoney(text) };
    });
    if (mode === "SPECIFIED" && (shares.some(s => s.amount_cents === null) || shares.reduce((sum,s) => sum+(s.amount_cents ?? 0),0) !== total)) {
      setError("指定金额可为零，合计必须等于整笔金额，且最多两位小数。"); return;
    }
    onSave({ amount_cents: total, occurred_on: occurredOn, category_id: category, cash_actor_membership_id: payer, note, allocation_mode: mode, shares });
  }
  const selectStyle = "h-10 w-full rounded-md border bg-background px-3 text-sm";
  return <form onSubmit={submit} className="grid gap-5">
    <fieldset disabled={disabled} className="grid min-w-0 gap-5">
      <div className="grid gap-2"><Label htmlFor="expense-amount">支出金额（元）</Label><Input id="expense-amount" inputMode="decimal" value={amount} onChange={e => setAmount(e.target.value)} required /></div>
      <div className="grid gap-2"><Label htmlFor="expense-date">发生日期</Label><Input id="expense-date" type="date" value={occurredOn} max={beijingToday()} onChange={e => setOccurredOn(e.target.value)} required /></div>
      <div className="grid gap-2"><Label htmlFor="expense-category">支出分类</Label><select id="expense-category" className={selectStyle} value={category} onChange={e => setCategory(e.target.value)} required><option value="">请选择</option>{categories.filter(c => c.type === "EXPENSE").map(c => <option key={c.id} value={c.id} disabled={!c.enabled}>{c.name ?? "未记录名称"}{!c.enabled && "（已停用）"}</option>)}</select></div>
      <div className="grid gap-2"><Label htmlFor="expense-payer">实际付款人</Label><select id="expense-payer" className={selectStyle} value={payer} onChange={e => setPayer(e.target.value)} required>{members.map(m => <option key={m.id} value={m.id} disabled={m.status !== "ACTIVE"}>{m.display_name ?? "历史成员"}{m.status !== "ACTIVE" && "（已退出，请更换）"}</option>)}</select></div>
      <div className="grid gap-2"><Label htmlFor="expense-note">说明（可选）</Label><Textarea id="expense-note" value={note} onChange={e => setNote(e.target.value)} /><p className="text-xs text-muted-foreground">{Array.from(note).length}/200字</p></div>
      <div className="grid gap-2"><Label htmlFor="expense-mode">分摊方式</Label><select id="expense-mode" className={selectStyle} value={mode} onChange={e => setMode(e.target.value as typeof mode)}><option value="EQUAL">平均分摊</option><option value="SPECIFIED">指定金额</option></select></div>
      <div className="grid gap-3"><p className="text-sm font-medium">承担人（付款人可以不承担）</p>
        {members.filter(m => m.status === "ACTIVE" || selected.includes(m.id)).map(m => <div key={m.id} className="flex flex-wrap items-center justify-between gap-3">
          <label className="flex min-h-10 items-center gap-2 text-sm"><input type="checkbox" checked={selected.includes(m.id)} onChange={e => setSelected(current => e.target.checked ? [...current,m.id] : current.filter(id => id !== m.id))} />{m.display_name ?? "历史成员"}{m.status !== "ACTIVE" && "（已退出，请移除）"}</label>
          {selected.includes(m.id) && (mode === "SPECIFIED" ? <Input className="max-w-40" aria-label={`${m.display_name ?? "历史成员"}承担金额（元）`} inputMode="decimal" value={specified[m.id] ?? ""} onChange={e => setSpecified(current => ({...current,[m.id]:e.target.value}))} required /> : <span className="text-sm">{formatMoney(equal.find(s => s.memberId === m.id)?.cents ?? 0)}</span>)}
        </div>)}
      </div>
    </fieldset>
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    <Button type="submit" disabled={disabled}>保存草稿内容</Button>
    <p className="text-xs text-muted-foreground">保存后可检查详情并提交审核。审核通过前不计入正式金额。</p>
  </form>;
}
