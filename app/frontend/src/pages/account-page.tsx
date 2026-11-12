import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { errorMessage } from "@/api/ledger-api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useSession } from "@/state/session";

export function AccountPage({ changePassword = false }: { changePassword?: boolean }) {
  const { api, session, accept, checkFailure, authBusy: busy, setAuthBusy: setBusy } = useSession();
  const location = useLocation();
  const navigate = useNavigate();
  const [error, setError] = useState("");
  const destination = typeof location.state?.from === "string" && (location.state.from.startsWith("/ledgers") || /^\/join\/[A-Za-z0-9_-]{43}$/.test(location.state.from))
    ? location.state.from : "/ledgers";

  if (!changePassword && session) {
    return <Navigate to={session.must_change_password ? "/change-password" : destination} state={{ from: destination }} replace />;
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const password = String(fields.get("password"));
    const newPassword = String(fields.get("newPassword"));
    setError("");
    if (changePassword && (Array.from(newPassword).length < 8 || Array.from(newPassword).length > 128)) {
      setError("新密码须为8～128字。");
      return;
    }
    if (changePassword && newPassword !== fields.get("confirmation")) {
      setError("两次输入的新密码不一致。");
      return;
    }
    setBusy(true);
    try {
      const current = changePassword
        ? await api.changePassword(password, newPassword)
        : await api.login(String(fields.get("account")), password);
      form.reset();
      accept(current);
      navigate(current.must_change_password ? "/change-password" : destination, { replace: true, state: { from: destination } });
    } catch (failure) {
      setError(errorMessage(failure));
      if (changePassword) checkFailure(failure);
    } finally {
      setBusy(false);
    }
  }

  return <section className="mx-auto max-w-md rounded-md border bg-card p-6 sm:p-8">
    <h1 className="page-title">{changePassword ? "修改密码" : "账号登录"}</h1>
    <p className="mb-6 mt-3 text-sm text-muted-foreground">{changePassword
      ? session?.must_change_password ? "首次登录须修改临时密码，再进入账本。" : "改密后其他会话将退出。"
      : "请使用维护人员通过本人登记渠道交付的账号和密码。"}</p>
    <form onSubmit={submit} className="grid gap-5" aria-busy={busy}>
      <fieldset disabled={busy} className="grid min-w-0 gap-5">
        {!changePassword && <div className="grid gap-2"><Label htmlFor="account">账号</Label>
          <Input id="account" name="account" autoComplete="username" required maxLength={64} /></div>}
        <div className="grid gap-2"><Label htmlFor="password">{changePassword ? "当前密码" : "密码"}</Label>
          <Input id="password" name="password" type="password" autoComplete="current-password" required /></div>
        {changePassword && <>
          <div className="grid gap-2"><Label htmlFor="new-password">新密码</Label>
            <Input id="new-password" name="newPassword" type="password" autoComplete="new-password" required aria-describedby="password-hint" />
            <p id="password-hint" className="text-xs text-muted-foreground">8～128字，请勿继续使用临时密码。</p></div>
          <div className="grid gap-2"><Label htmlFor="confirmation">确认新密码</Label>
            <Input id="confirmation" name="confirmation" type="password" autoComplete="new-password" required /></div>
        </>}
      </fieldset>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      <Button type="submit" disabled={busy}>{busy ? "正在提交…" : changePassword ? "保存新密码" : "登录"}</Button>
    </form>
  </section>;
}
