import type { CategoryInfo, MemberInfo, TransactionInfo, TransactionInput } from "@/api/ledger-api";
import { memberName } from "@/lib/format";
import { formatMoney } from "@/lib/money";

export function CorrectionComparison({ base, proposed, members, categories }: {
  base: TransactionInfo; proposed: TransactionInput; members: MemberInfo[]; categories: CategoryInfo[];
}) {
  const name = (id: string) => memberName(members, id);
  const category = (id: string) => categories.find(c => c.id === id)?.name ?? "历史分类";
  const fields = [
    ["金额",formatMoney(base.amount_cents),formatMoney(proposed.amount_cents)],
    ["发生日期",base.occurred_on,proposed.occurred_on],
    ["分类",category(base.category_id),category(proposed.category_id)],
    [base.type === "INCOME" ? "实际收款人" : "实际付款人",name(base.cash_actor_membership_id),name(proposed.cash_actor_membership_id)],
    ["说明",base.note || "未填写",proposed.note || "未填写"],
  ];
  const ids = new Set([...base.allocations.map(s => s.membership_id),...proposed.shares.map(s => s.membership_id)]);
  return <section className="grid gap-4 rounded-md border bg-card p-5">
    <h2 className="section-title">更正前后对照 · {base.type === "INCOME" ? "收入" : "支出"}</h2>
    <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr className="border-b"><th className="py-3">字段</th><th className="p-3">依据版本 V{base.version_no}</th><th className="p-3">拟议内容</th></tr></thead>
      <tbody>{fields.map(([label,before,after]) => <tr key={label} className="border-b align-top"><th className="py-3 font-medium">{label}</th><td className="whitespace-pre-wrap break-words p-3">{before}</td><td className="whitespace-pre-wrap break-words p-3">{after}</td></tr>)}</tbody>
    </table></div>
    <h3 className="font-medium">{base.type === "INCOME" ? "受益分配" : "承担分摊"}</h3>
    {members.filter(m => ids.has(m.id)).sort((a,b) => a.join_seq-b.join_seq).map(m => {
      const before=base.allocations.find(s => s.membership_id===m.id);
      const after=proposed.shares.find(s => s.membership_id===m.id);
      return <p key={m.id} className="flex flex-wrap justify-between gap-3 text-sm"><span>{name(m.id)}{m.status === "LEFT" && "（已退出）"}</span><span>{before ? formatMoney(before.amount_cents) : "未参与"} → {after ? formatMoney(after.amount_cents ?? 0) : "未参与"}</span></p>;
    })}
  </section>;
}
