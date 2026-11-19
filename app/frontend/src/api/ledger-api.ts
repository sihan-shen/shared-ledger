export interface Session {
  user_id: string;
  account: string;
  display_name: string;
  must_change_password: boolean;
  csrf_token: string;
  expires_at: string;
}

export interface LedgerInfo {
  id: string;
  name: string;
  purpose: string;
  currency: "CNY";
  status: "ACTIVE" | "ARCHIVED";
  membership_id: string;
  roles: string[];
}

export interface LedgerCreation {
  key: string;
  name: string;
  purpose: string;
}

export type MembershipRole = "MEMBER" | "ADMIN" | "REVIEWER";
export interface MemberInfo {
  id: string;
  display_name: string | null;
  status: "ACTIVE" | "LEFT";
  join_seq: number;
  roles: MembershipRole[];
  row_revision: number;
}
export interface InvitationInfo {
  id: string;
  created_by: string;
  created_at: string;
  expires_at: string;
  used_at: string | null;
  revoked_at: string | null;
}
export interface InvitationPreview {
  ledger_id: string;
  name: string | null;
  inviter: string | null;
  expires_at: string;
  already_member: boolean;
}
export interface CategoryInfo { id: string; name: string | null; type: "EXPENSE" | "INCOME"; enabled: boolean; }

export type TransactionType = "EXPENSE" | "INCOME";
export interface TransactionInput {
  type?: TransactionType;
  amount_cents: number;
  occurred_on: string;
  category_id: string;
  cash_actor_membership_id: string;
  note: string;
  allocation_mode: "EQUAL" | "SPECIFIED";
  shares: { membership_id: string; amount_cents: number | null }[];
}
export interface TransactionInfo {
  id: string;
  transaction_id: string;
  version_no: number;
  created_by_membership_id: string;
  current_version_id: string | null;
  pending_change_request_id: string | null;
  can_request_correction: boolean;
  can_request_void: boolean;
  can_request_refund: boolean;
  transaction_created_at: string | null;
  entered_by_membership_id: string;
  type: "EXPENSE" | "INCOME";
  amount_cents: number;
  occurred_on: string;
  category_id: string;
  cash_actor_membership_id: string;
  note: string;
  status: "DRAFT" | "PENDING" | "APPROVED" | "REJECTED" | "WITHDRAWN" | "VOID" | "SUPERSEDED";
  voided_from_status: "DRAFT" | "REJECTED" | "WITHDRAWN" | "APPROVED" | null;
  voided_by_membership_id: string | null;
  voided_at: string | null;
  row_revision: number;
  reviewed_by_membership_id: string | null;
  reason: string | null;
  created_at: string | null;
  reviewed_at: string | null;
  effective: boolean;
  allocations: { membership_id: string; amount_cents: number }[];
  can_edit: boolean;
  can_submit: boolean;
  can_withdraw: boolean;
  can_approve: boolean;
  can_reject: boolean;
  can_void: boolean;
}
export type TransactionAction = "CREATE_DRAFT" | "EDIT" | "SUBMIT" | "WITHDRAW" | "APPROVE" | "REJECT" | "VOID";
export interface TransactionCommand {
  key: string;
  action: TransactionAction;
  version_id?: string;
  data?: TransactionInput;
  expected_revision?: number;
  reason?: string;
}
export interface RefundDetails { amount_cents: number; received_by_membership_id: string; agreement: string; }
export interface ChangeInfo {
  id: string; transaction_id: string; base_version_id: string; applicant_id: string;
  purpose: "GENERAL" | "REFUND"; refund_metadata: RefundDetails | null;
  kind: "CORRECTION" | "VOID"; proposed: TransactionInput | null; reason: string; created_at: string; attempt_no: number;
  status: "PENDING" | "APPROVED" | "REJECTED" | "WITHDRAWN"; row_revision: number;
  removed_left_relations: { membership_id: string; role: "CASH" | "SHARE" }[];
  handled_by: string | null; handled_at: string | null; decision_reason: string | null;
  result_version_id: string | null; base_version: TransactionInfo; current_version_id: string | null;
  can_edit: boolean; can_withdraw: boolean; can_approve: boolean; can_reject: boolean;
}
export interface ChangeCommand {
  key: string; action: "CREATE" | "EDIT" | "APPROVE" | "REJECT" | "WITHDRAW";
  transaction_id?: string; request_id?: string; base_version_id?: string;
  expected_revision: number; data?: TransactionInput; reason?: string; kind?: "CORRECTION" | "VOID"; purpose?: "GENERAL" | "REFUND"; refund_metadata?: RefundDetails;
}

export interface LedgerFigures {
  scope: "LEDGER_PERIOD";
  expense_cents: number;
  income_cents: number;
  difference_cents: number;
  month: string;
  month_expense_cents: number;
  members: { membership_id: string; paid_expense_cents: number; expense_share_cents: number; received_income_cents: number; income_share_cents: number; balance_cents: number }[];
}

export interface SettlementMember {
  id: string; display_name: string | null; status: "ACTIVE" | "LEFT"; eligible: boolean;
  balance_cents?: number; pending_outgoing_cents?: number; pending_incoming_cents?: number;
  available_pay_cents?: number; available_receive_cents?: number;
}
export interface SettlementInfo {
  ledger_id: string; name: string; status: "ACTIVE" | "ARCHIVED";
  membership_id: string; scope: "LEDGER" | "OWN_HISTORY"; can_register: boolean;
  members: SettlementMember[];
  payees: { id: string; display_name: string | null }[];
  suggestions: { payer_id: string; payee_id: string; amount_cents: number }[];
}
export interface RepaymentInfo {
  id: string; payer_id: string; payee_id: string; amount_cents: number;
  status: "PENDING" | "CONFIRMED" | "REJECTED" | "CANCELLED";
  row_revision: number; created_at: string; handled_at: string | null;
  handled_by: string | null; reason: string | null;
  cancellation_kind: "MANUAL" | "BALANCE_CHANGE" | null;
  trigger: { operation_id: string; action: string; created_at: string } | null;
  can_confirm: boolean; can_reject: boolean; can_cancel: boolean;
}
export interface RepaymentCommand {
  key: string; action: "CREATE" | "CONFIRM" | "REJECT" | "CANCEL";
  repayment_id?: string; payee_id?: string; amount_cents?: number;
  expected_revision?: number; reason?: string;
}

export class ApiError extends Error {
  constructor(public readonly status: number, public readonly code: string, message: string) {
    super(message);
  }
}

/** Owns HTTP and the in-memory CSRF token; the browser owns the HttpOnly cookie. */
export class LedgerApi {
  private csrfToken = "";

  setSession(session: Session | null) {
    this.csrfToken = session?.csrf_token ?? "";
  }

  private async request<T>(path: string, body?: unknown, headers?: Record<string, string>, method = body === undefined ? "GET" : "POST"): Promise<T> {
    let response: Response;
    try {
      response = await fetch(`/api${path}`, {
        method,
        credentials: "same-origin",
        cache: "no-store",
        headers: {
          ...(body === undefined ? {} : { "Content-Type": "application/json", "X-CSRF-Token": this.csrfToken }),
          ...headers,
        },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      });
    } catch {
      throw new ApiError(0, "NETWORK_ERROR", "无法连接服务，请检查连接后重试。");
    }
    if (!response.ok) {
      const error = await response.json().catch(() => null);
      throw new ApiError(response.status, error?.code ?? "HTTP_ERROR",
        error?.message ?? "服务暂时无法处理请求，请稍后重试。");
    }
    if (response.status === 204) return undefined as T;
    try {
      return await response.json() as T;
    } catch {
      throw new ApiError(0, "INVALID_RESPONSE", "未能确认服务响应，请重试。");
    }
  }

  session(): Promise<Session> {
    return this.request<Session>("/auth/session");
  }

  login(account: string, password: string): Promise<Session> {
    return this.request<Session>("/auth/login", { account, password });
  }

  changePassword(currentPassword: string, newPassword: string): Promise<Session> {
    return this.request<Session>("/auth/change-password", {
      current_password: currentPassword, new_password: newPassword,
    });
  }

  async logout(): Promise<void> {
    await this.request<void>("/auth/logout", {});
  }

  listLedgers() { return this.request<LedgerInfo[]>("/ledgers"); }
  getLedger(id: string) { return this.request<LedgerInfo>(`/ledgers/${encodeURIComponent(id)}`); }
  createLedger({ key, name, purpose }: LedgerCreation) {
    return this.request<LedgerInfo & { operation_id: string }>("/ledgers", { name, purpose }, { "Idempotency-Key": key });
  }
  members(ledgerId: string) { return this.request<MemberInfo[]>(`/ledgers/${encodeURIComponent(ledgerId)}/members`); }
  categories(ledgerId: string) { return this.request<CategoryInfo[]>(`/ledgers/${encodeURIComponent(ledgerId)}/categories`); }
  changeRoles(ledgerId: string, member: MemberInfo, roles: MembershipRole[]) {
    return this.request<void>(`/ledgers/${encodeURIComponent(ledgerId)}/members/${member.id}/roles`,
      { roles, expected_revision: member.row_revision }, undefined, "PUT");
  }
  invitations(ledgerId: string) { return this.request<InvitationInfo[]>(`/ledgers/${encodeURIComponent(ledgerId)}/invitations`); }
  createInvitation(ledgerId: string, key: string) {
    return this.request<InvitationInfo & { token: string | null }>(`/ledgers/${encodeURIComponent(ledgerId)}/invitations`, {}, { "Idempotency-Key": key });
  }
  revokeInvitation(ledgerId: string, invitationId: string) {
    return this.request<void>(`/ledgers/${encodeURIComponent(ledgerId)}/invitations/${invitationId}/revoke`, {});
  }
  inspectInvitation(token: string) { return this.request<InvitationPreview>("/invitations/inspect", { token }); }
  acceptInvitation(token: string) {
    return this.request<{ ledger_id: string; membership_id: string; already_member: boolean }>("/invitations/accept", { token });
  }
  transactions(ledgerId: string, view: string, offset = 0) {
    return this.request<{ items: TransactionInfo[]; next_offset: number | null }>(`/ledgers/${encodeURIComponent(ledgerId)}/transactions?view=${encodeURIComponent(view)}&offset=${offset}`);
  }
  transaction(ledgerId: string, id: string) { return this.request<TransactionInfo>(`/ledgers/${encodeURIComponent(ledgerId)}/transactions/${encodeURIComponent(id)}`); }
  figures(ledgerId: string) { return this.request<LedgerFigures>(`/ledgers/${encodeURIComponent(ledgerId)}/figures`); }
  settlement(ledgerId: string) { return this.request<SettlementInfo>(`/ledgers/${encodeURIComponent(ledgerId)}/settlement`); }
  repayments(ledgerId: string, view: string, offset = 0) {
    return this.request<{ items: RepaymentInfo[]; next_offset: number | null }>(`/ledgers/${encodeURIComponent(ledgerId)}/repayments?view=${encodeURIComponent(view)}&offset=${offset}`);
  }
  writeRepayment(ledgerId: string, command: RepaymentCommand) {
    const root = `/ledgers/${encodeURIComponent(ledgerId)}/repayments`;
    const headers = { "Idempotency-Key": command.key };
    if (command.action === "CREATE") return this.request<RepaymentInfo>(root,
      { payee_id: command.payee_id, amount_cents: command.amount_cents }, headers);
    return this.request<RepaymentInfo>(`${root}/${encodeURIComponent(command.repayment_id ?? "")}/${command.action.toLowerCase()}`,
      { expected_revision: command.expected_revision, ...(command.reason === undefined ? {} : { reason: command.reason }) }, headers);
  }
  versionHistory(ledgerId: string, versionId: string) {
    return this.request<{items: TransactionInfo[]}>(`/ledgers/${encodeURIComponent(ledgerId)}/transactions/${encodeURIComponent(versionId)}/versions`);
  }
  change(ledgerId: string, requestId: string) { return this.request<ChangeInfo>(`/ledgers/${encodeURIComponent(ledgerId)}/change-requests/${encodeURIComponent(requestId)}`); }
  changes(ledgerId: string, view: string, offset = 0, transactionId?: string) {
    return this.request<{items: ChangeInfo[]; next_offset: number | null}>(`/ledgers/${encodeURIComponent(ledgerId)}/change-requests?view=${encodeURIComponent(view)}&offset=${offset}${transactionId ? `&transaction_id=${encodeURIComponent(transactionId)}` : ""}`);
  }
  writeChange(ledgerId: string, command: ChangeCommand) {
    const root = `/ledgers/${encodeURIComponent(ledgerId)}`;
    const target = `${root}/change-requests/${encodeURIComponent(command.request_id ?? "")}`;
    const headers = {"Idempotency-Key": command.key};
    const refund = command.purpose ? {purpose:command.purpose,refund_metadata:command.refund_metadata} : {};
    if (command.action === "CREATE") return this.request<ChangeInfo>(`${root}/transactions/${encodeURIComponent(command.transaction_id ?? "")}/change-requests`,
      {base_version_id:command.base_version_id,expected_revision:command.expected_revision,proposed:command.data,reason:command.reason,...(command.kind ? {kind:command.kind} : {}),...refund},headers);
    if (command.action === "EDIT") return this.request<ChangeInfo>(target,{expected_revision:command.expected_revision,proposed:command.data,reason:command.reason,...refund},headers,"PATCH");
    return this.request<ChangeInfo>(`${target}/${command.action.toLowerCase()}`,{expected_revision:command.expected_revision,...(command.reason === undefined ? {} : {reason:command.reason})},headers);
  }
  writeTransaction(ledgerId: string, command: TransactionCommand) {
    const root = `/ledgers/${encodeURIComponent(ledgerId)}/transactions`;
    const target = `${root}/${encodeURIComponent(command.version_id ?? "")}`;
    const headers = { "Idempotency-Key": command.key };
    if (command.action === "CREATE_DRAFT") return this.request<TransactionInfo>(root, command.data, headers);
    if (command.action === "EDIT") return this.request<TransactionInfo>(target, { ...command.data, expected_revision: command.expected_revision }, headers, "PATCH");
    return this.request<TransactionInfo>(`${target}/${command.action.toLowerCase()}`,
      { expected_revision: command.expected_revision, ...(command.reason === undefined ? {} : { reason: command.reason }) }, headers);
  }
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "操作未完成，请重试。";
}
