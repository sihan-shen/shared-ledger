/** Settlement has no expense-entry cap; keep integer cents exact across JSON and rendering. */
export function parseRepaymentMoney(input: string): string | null {
  if (!/^\d+(\.\d{1,2})?$/.test(input.trim())) return null;
  const [whole, fraction = ""] = input.trim().split(".");
  const cents = BigInt(whole) * 100n + BigInt(fraction.padEnd(2, "0"));
  return cents > 0n ? cents.toString() : null;
}

export function repaymentInput(cents: string): string {
  const value = BigInt(cents);
  return `${value / 100n}.${(value % 100n).toString().padStart(2, "0")}`;
}

export function formatRepaymentMoney(cents: string): string {
  const signed = BigInt(cents);
  const value = signed < 0n ? -signed : signed;
  return `${signed < 0n ? "-" : ""}¥${(value / 100n).toLocaleString("zh-CN")}.${(value % 100n).toString().padStart(2, "0")}`;
}
