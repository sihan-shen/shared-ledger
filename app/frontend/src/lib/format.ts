import type { MembershipRole, TransactionInfo, TransactionInput } from "@/api/ledger-api";

export function formatBeijingTime(value: string | null | undefined, fallback = "未记录"): string {
  return value ? new Date(value).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" }) : fallback;
}

export function memberName(
  members: readonly { id: string; display_name: string | null }[],
  id: string | null | undefined,
  fallback = "历史成员",
): string {
  return members.find((member) => member.id === id)?.display_name ?? fallback;
}

export const roleLabels: Record<MembershipRole, string> = {
  MEMBER: "普通成员",
  ADMIN: "管理员",
  REVIEWER: "审核员",
};

export function transactionToInput(version: TransactionInfo): TransactionInput {
  return {
    type: version.type,
    amount_cents: version.amount_cents,
    occurred_on: version.occurred_on,
    category_id: version.category_id,
    cash_actor_membership_id: version.cash_actor_membership_id,
    note: version.note,
    allocation_mode: "SPECIFIED",
    shares: version.allocations,
  };
}
