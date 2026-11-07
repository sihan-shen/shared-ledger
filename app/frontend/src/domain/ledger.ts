export interface MemberSummary {
  id: string;
  name: string;
  initial: string;
}

export type TransactionStatus = "pending" | "approved" | "rejected";
export interface Allocation {
  memberId: string;
  cents: number;
}
export interface Transaction {
  id: string;
  title: string;
  category: string;
  amount: number;
  payerId: string;
  enteredById: string;
  date: string;
  allocations: Allocation[];
  status: TransactionStatus;
  reviewNote?: string;
}
export interface Repayment {
  id: string;
  from: string;
  to: string;
  amount: number;
  status: "pending" | "confirmed" | "revoked";
}
export interface LedgerState {
  transactions: Transaction[];
  repayments: Repayment[];
  balances: Record<string, number>;
  budgetUsed: number;
  notice: string | null;
}

export function memberName(members: readonly MemberSummary[], id: string) {
  return members.find((member) => member.id === id)?.name ?? "未知成员";
}
