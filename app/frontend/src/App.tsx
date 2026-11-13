import { Fragment, lazy, Suspense, useState, type ReactNode } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { errorMessage } from "@/api/ledger-api";
import { Button } from "@/components/ui/button";
import { AccountPage } from "@/pages/account-page";
import { LedgerCreatePage, LedgerDetailPage, LedgerListPage } from "@/pages/ledger-pages";
import { JoinPage, MembersPage } from "@/pages/member-pages";
import { SettlementPage } from "@/pages/connected-settlement-page";
import { TransactionEntryPage, TransactionDetailPage, TransactionListPage } from "@/pages/transaction-pages";
import { ChangeDetailPage, ChangeEntryPage, ChangeListPage, VersionHistoryPage } from "@/pages/change-pages";
import { SessionProvider, useSession } from "@/state/session";

const PrototypeApp = lazy(() => import("@/pages/prototype-app"));

function Protected({ children, allowRestricted = false }: { children: ReactNode; allowRestricted?: boolean }) {
  const { session } = useSession();
  const location = useLocation();
  if (!session) return <Navigate to="/login" state={{ from: location.pathname }} replace />;
  if (session.must_change_password && !allowRestricted) {
    return <Navigate to="/change-password" state={{ from: location.pathname }} replace />;
  }
  return <Fragment key={location.pathname}>{children}</Fragment>;
}

function ConnectedApp() {
  const { api, session, error: sessionError, refresh, accept, checkFailure, authBusy: busy, setAuthBusy: setBusy } = useSession();
  const [error, setError] = useState("");
  async function logout() {
    if (busy) return;
    setBusy(true);
    setError("");
    try { await api.logout(); accept(null); }
    catch (failure) { setError(errorMessage(failure)); checkFailure(failure); }
    finally { setBusy(false); }
  }
  return <div className="min-h-dvh">
    <header className="border-b bg-card px-5 py-4 sm:px-8">
      <div className="mx-auto flex max-w-4xl flex-wrap items-center justify-between gap-3">
        <Link to="/ledgers" className="text-lg font-semibold text-primary">共享账本</Link>
        {session && <div className="flex flex-wrap items-center gap-3 text-sm"><span>{session.display_name}</span>
          {!session.must_change_password && <Link to="/change-password" className="text-primary">修改密码</Link>}
          <Button variant="outline" size="sm" disabled={busy} onClick={() => void logout()}>{busy ? "正在退出…" : "退出登录"}</Button></div>}
      </div>
    </header>
    <main className="mx-auto max-w-4xl px-5 py-8 sm:px-8">
      {error && <p role="alert" className="mb-6 text-sm text-destructive">{error}</p>}
      {sessionError ? <div className="grid justify-items-start gap-4"><p role="alert">{sessionError}</p>
        <Button onClick={() => void refresh()}>重新连接</Button></div>
        : session === undefined ? <p role="status">正在检查登录状态…</p>
          : <div key={session?.user_id ?? "guest"}><Routes>
            <Route path="/" element={<Navigate to="/ledgers" replace />} />
            <Route path="/login" element={<AccountPage key="login" />} />
            <Route path="/change-password" element={<Protected allowRestricted><AccountPage key="password" changePassword /></Protected>} />
            <Route path="/ledgers" element={<Protected><LedgerListPage /></Protected>} />
            <Route path="/ledgers/new" element={<Protected><LedgerCreatePage /></Protected>} />
            <Route path="/ledgers/:ledgerId" element={<Protected><LedgerDetailPage /></Protected>} />
            <Route path="/ledgers/:ledgerId/members" element={<Protected><MembersPage /></Protected>} />
            <Route path="/ledgers/:ledgerId/settlement" element={<Protected><SettlementPage /></Protected>} />
            <Route path="/join/:invitationToken" element={<Protected><JoinPage /></Protected>} />
            <Route path="/ledgers/:ledgerId/changes" element={<Protected><ChangeListPage /></Protected>} />
            <Route path="/ledgers/:ledgerId/changes/:requestId" element={<Protected><ChangeDetailPage /></Protected>} />
            <Route path="/ledgers/:ledgerId/changes/:requestId/edit" element={<Protected><ChangeEntryPage /></Protected>} />
            <Route path="/ledgers/:ledgerId/changes/:requestId/resubmit" element={<Protected><ChangeEntryPage resubmit /></Protected>} />
            <Route path="/ledgers/:ledgerId/transactions/:versionId/refund" element={<Protected><ChangeEntryPage refundRequest /></Protected>} />
            <Route path="/ledgers/:ledgerId/transactions/:versionId/void-request" element={<Protected><ChangeEntryPage voidRequest /></Protected>} />
            <Route path="/ledgers/:ledgerId/transactions/:versionId/correction" element={<Protected><ChangeEntryPage /></Protected>} />
            <Route path="/ledgers/:ledgerId/transactions/:versionId/versions" element={<Protected><VersionHistoryPage /></Protected>} />
            <Route path="/ledgers/:ledgerId/transactions" element={<Protected><TransactionListPage /></Protected>} />
            <Route path="/ledgers/:ledgerId/transactions/new/income" element={<Protected><TransactionEntryPage type="INCOME" /></Protected>} />
            <Route path="/ledgers/:ledgerId/transactions/new" element={<Protected><TransactionEntryPage /></Protected>} />
            <Route path="/ledgers/:ledgerId/transactions/:versionId" element={<Protected><TransactionDetailPage /></Protected>} />
            <Route path="/ledgers/:ledgerId/transactions/:versionId/edit" element={<Protected><TransactionEntryPage /></Protected>} />
            <Route path="*" element={<div className="grid gap-4"><h1 className="page-title">页面不存在</h1><Link to="/ledgers" className="text-primary">返回我的账本</Link></div>} />
          </Routes></div>}
    </main>
    <footer className="mx-auto max-w-4xl border-t px-5 py-6 text-xs text-muted-foreground sm:px-8">
      <Link to="/prototype" className="underline underline-offset-4">查看界面原型（演示数据）</Link>
    </footer>
  </div>;
}

export default function App() {
  const { pathname } = useLocation();
  const prototype = ["/prototype", "/entry", "/review", "/settlement", "/admin", "/components", "/design"]
    .some(path => pathname === path || pathname.startsWith(`${path}/`));
  return prototype ? <Suspense fallback={<p role="status" className="p-8">正在打开原型…</p>}>
    <PrototypeApp />
  </Suspense> : <SessionProvider><ConnectedApp /></SessionProvider>;
}
