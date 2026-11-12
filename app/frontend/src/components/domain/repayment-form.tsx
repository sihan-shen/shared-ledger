import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { parseRepaymentMoney } from "@/lib/repayment-money";

export function RepaymentForm({ payees, disabled, initialPayee = "", initialAmount = "", onSave }: {
  payees: { id: string; display_name: string | null }[]; disabled: boolean;
  initialPayee?: string; initialAmount?: string;
  onSave: (payeeId: string, amountCents: string) => void;
}) {
  const [payee, setPayee] = useState(initialPayee);
  const [amount, setAmount] = useState(initialAmount);
  const [error, setError] = useState("");
  return <form className="grid gap-4" onSubmit={e => {
    e.preventDefault(); setError("");
    const cents = parseRepaymentMoney(amount);
    if (!cents || !payees.some(p => p.id === payee)) {
      setError("请选择收款人，并填写大于零、最多两位小数的实际还款金额。"); return;
    }
    onSave(payee, cents);
  }}>
    <div className="grid gap-2"><Label htmlFor="repayment-payee">收款人</Label>
      <select id="repayment-payee" className="h-10 w-full rounded-md border bg-background px-3 text-sm" disabled={disabled} value={payee} onChange={e => setPayee(e.target.value)}>
        <option value="">请选择当前可收款成员</option>{payees.map(p => <option key={p.id} value={p.id}>{p.display_name ?? "历史成员"}</option>)}
      </select></div>
    <div className="grid gap-2"><Label htmlFor="repayment-amount">已在线下支付的金额（元）</Label>
      <Input id="repayment-amount" inputMode="decimal" disabled={disabled} value={amount} onChange={e => setAmount(e.target.value)} placeholder="0.00" />
    </div>
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    <Button className="justify-self-start" disabled={disabled} type="submit">登记本人线下还款</Button>
  </form>;
}
