export function isValidReason(value: string): boolean {
  const reason = value.trim();
  return reason.length > 0 && Array.from(reason).length <= 200;
}
