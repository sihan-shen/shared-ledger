const currency = new Intl.NumberFormat("zh-CN", {
  style: "currency",
  currency: "CNY",
});

export function formatMoney(cents: number) {
  return currency.format(cents / 100);
}

export function parseMoney(input: string, maxCents = 9_999_999): number | null {
  const trimmed = input.trim();
  if (!/^\d+(\.\d{1,2})?$/.test(trimmed)) return null;
  const [whole, fraction = ""] = trimmed.split(".");
  const cents = Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
  return Number.isSafeInteger(cents) && cents > 0 && cents <= maxCents ? cents : null;
}

export function centsToInput(cents: number): string {
  return (cents / 100).toFixed(2);
}

export function splitEqually(cents: number, memberIds: string[]) {
  if (memberIds.length === 0) return [];
  const base = Math.floor(cents / memberIds.length);
  const remainder = cents % memberIds.length;
  return memberIds.map((memberId, index) => ({
    memberId,
    cents: base + (index < remainder ? 1 : 0),
  }));
}
