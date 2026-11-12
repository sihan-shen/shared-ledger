import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { errorMessage, type LedgerInfo } from "@/api/ledger-api";
import { CreateLedgerForm } from "@/components/domain/create-ledger-form";
import { EmptyState } from "@/components/domain/empty-state";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useSession } from "@/state/session";

const roles: Record<string, string> = { ADMIN: "管理员", MEMBER: "普通成员", REVIEWER: "审核员" };

function LedgerMetadata({ ledger }: { ledger: LedgerInfo }) {
  return <div className="grid gap-3 text-sm">
    <div className="flex flex-wrap gap-2"><Badge variant="outline">{ledger.status === "ARCHIVED" ? "已归档" : "使用中"}</Badge>
      {ledger.roles.map(role => <Badge key={role} variant="secondary">{roles[role] ?? role}</Badge>)}</div>
    <p className="whitespace-pre-wrap break-words text-muted-foreground">{ledger.purpose || "未填写用途"}</p>
    <p className="text-muted-foreground">币种：人民币（{ledger.currency}）</p>
  </div>;
}

export function LedgerListPage() {
  const { api, checkFailure } = useSession();
  const [ledgers, setLedgers] = useState<LedgerInfo[]>();
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true;
    setError("");
    setLedgers(undefined);
    api.listLedgers().then(value => { if (active) setLedgers(value); }).catch(failure => {
      if (active) { setError(errorMessage(failure)); checkFailure(failure); }
    });
    return () => { active = false; };
  }, [api, checkFailure, revision]);

  return <div className="page-stack">
    <div className="flex flex-wrap items-center justify-between gap-4"><h1 className="page-title">我的账本</h1>
      <Button asChild><Link to="/ledgers/new">创建账本</Link></Button></div>
    {error ? <div className="grid gap-4"><p role="alert" className="text-destructive">{error}</p>
      <Button variant="outline" className="justify-self-start" onClick={() => setRevision(value => value + 1)}>重新加载</Button></div>
      : ledgers === undefined ? <p role="status">正在读取账本…</p>
        : ledgers.length === 0 ? <EmptyState title="还没有账本" description="创建一个账本，开始记录共同开销。" />
          : <ul className="grid gap-4 sm:grid-cols-2">{ledgers.map(ledger => <li key={ledger.id} className="min-w-0">
            <Link to={`/ledgers/${ledger.id}`} className="grid h-full gap-4 rounded-md border bg-card p-6 hover:border-primary focus-visible:outline-primary">
              <h2 className="section-title break-words">{ledger.name}</h2><LedgerMetadata ledger={ledger} />
              <span className="text-sm text-primary">查看账本 →</span>
            </Link></li>)}</ul>}
  </div>;
}

export function LedgerCreatePage() {
  const { api, session, checkFailure } = useSession();
  const navigate = useNavigate();
  if (!session) return null;
  return <section className="mx-auto grid max-w-lg gap-6 rounded-md border bg-card p-6 sm:p-8">
    <h1 className="page-title">创建账本</h1>
    <CreateLedgerForm key={session.user_id} userId={session.user_id} create={command => api.createLedger(command)}
      onCreated={ledger => navigate(`/ledgers/${ledger.id}`, { replace: true })} onFailure={checkFailure} />
    <Link to="/ledgers" className="text-sm text-primary underline underline-offset-4">返回我的账本</Link>
  </section>;
}

export function LedgerDetailPage() {
  const { api, checkFailure } = useSession();
  const { ledgerId = "" } = useParams();
  const [ledger, setLedger] = useState<LedgerInfo>();
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true;
    setLedger(undefined);
    setError("");
    api.getLedger(ledgerId).then(value => { if (active) setLedger(value); }).catch(failure => {
      if (active) { setError(errorMessage(failure)); checkFailure(failure); }
    });
    return () => { active = false; };
  }, [api, checkFailure, ledgerId, revision]);
  return <div className="page-stack">
    <Link to="/ledgers" className="text-sm text-primary underline underline-offset-4">← 我的账本</Link>
    {error ? <div className="grid gap-4"><p role="alert" className="text-destructive">{error}</p>
      <Button variant="outline" className="justify-self-start" onClick={() => setRevision(value => value + 1)}>重新加载</Button></div>
      : ledger ? <section className="grid gap-6 rounded-md border bg-card p-6 sm:p-8"><h1 className="page-title break-words">{ledger.name}</h1>
        <LedgerMetadata ledger={ledger} />
        <Button asChild variant="outline"><Link to={`/ledgers/${ledger.id}/members`}>查看成员与邀请</Link></Button>
        <Button asChild><Link to={`/ledgers/${ledger.id}/transactions`}>收支与审核</Link></Button>
        <Button asChild variant="outline"><Link to={`/ledgers/${ledger.id}/settlement`}>余额与还款</Link></Button>
      </section> : <p role="status">正在读取账本…</p>}
  </div>;
}
