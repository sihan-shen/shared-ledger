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

  private async request<T>(path: string, body?: unknown, headers?: Record<string, string>): Promise<T> {
    let response: Response;
    try {
      response = await fetch(`/api${path}`, {
        method: body === undefined ? "GET" : "POST",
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
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "操作未完成，请重试。";
}
