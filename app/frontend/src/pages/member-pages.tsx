import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { errorMessage, type CategoryInfo, type InvitationInfo, type InvitationPreview, type LedgerInfo, type MemberInfo } from "@/api/ledger-api";
import { MemberRolesForm, roleLabels } from "@/components/domain/member-roles-form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useSession } from "@/state/session";

function invitationStatus(invitation: InvitationInfo): string {
  return invitation.used_at ? "已使用" : invitation.revoked_at ? "已撤销" : Date.parse(invitation.expires_at) <= Date.now() ? "已过期" : "有效";
}

export function MembersPage() {
  const { ledgerId = "" } = useParams();
  const { api, session, checkFailure } = useSession();
  const [data, setData] = useState<{ ledger: LedgerInfo; members: MemberInfo[]; invitations: InvitationInfo[]; categories: CategoryInfo[] }>();
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [newLink, setNewLink] = useState("");
  useEffect(() => {
    let active = true;
    setData(undefined);
    setError("");
    Promise.all([api.getLedger(ledgerId), api.members(ledgerId), api.categories(ledgerId)])
      .then(async ([ledger, members, categories]) => {
        const invitations = ledger.roles.includes("ADMIN") ? await api.invitations(ledgerId) : [];
        if (active) setData({ ledger, members, invitations, categories });
      }).catch(failure => { if (active) { setError(errorMessage(failure)); checkFailure(failure); } });
    return () => { active = false; };
  }, [api, checkFailure, ledgerId, revision]);

  async function act(operation: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try { await operation(); setRevision(value => value + 1); }
    catch (failure) { setError(errorMessage(failure)); checkFailure(failure); }
    finally { setBusy(false); }
  }

  async function createInvitation() {
    const storageKey = `invitation-create:${session!.user_id}:${ledgerId}`;
    const key = sessionStorage.getItem(storageKey) ?? crypto.randomUUID();
    sessionStorage.setItem(storageKey, key);
    const invitation = await api.createInvitation(ledgerId, key);
    sessionStorage.removeItem(storageKey);
    setNewLink(invitation.token ? `${window.location.origin}${window.location.pathname}#/join/${invitation.token}` : "");
    setNotice(invitation.token ? "邀请已生成，七天内可成功使用一次。请将链接交给受邀人。"
      : `此前邀请 ${invitation.id.slice(0,8)} 已生成。链接仅生成时显示；如未收到，请撤销对应邀请后重新生成。`);
  }

  const admin = data?.ledger.roles.includes("ADMIN");
  const writable = data?.ledger.status === "ACTIVE";
  return <div className="page-stack">
    <Link to={`/ledgers/${ledgerId}`} className="text-sm text-primary underline underline-offset-4">← 返回账本</Link>
    <h1 className="page-title">成员与邀请</h1>
    {error && <p role="alert" className="text-destructive">{error}</p>}
    {notice && <p role="status" className="text-sm">{notice}</p>}
    <Button className="self-start" variant="outline" disabled={busy} onClick={() => setRevision(value => value + 1)}>刷新成员与权限</Button>
    {!data ? !error && <p role="status">正在读取成员…</p> : <>
      <section className="grid gap-5 rounded-md border bg-card p-5">
        <h2 className="section-title">{data.ledger.name} · 成员</h2>
        <p className="text-sm text-muted-foreground">管理员与审核员分别授权；不能撤销最后一位管理员或审核员。</p>
        <ul className="divide-y">{data.members.map(member => <li key={member.id} className="grid gap-3 py-4">
          <p className="font-medium">{member.display_name ?? "历史成员"}<span className="ml-3 text-xs text-muted-foreground">加入顺序 {member.join_seq} · {member.status === "ACTIVE" ? "在册" : "已退出"}</span></p>
          <p className="text-sm">{member.roles.map(role => roleLabels[role]).join("、") || "无有效角色"}</p>
          {admin && member.status === "ACTIVE" && <MemberRolesForm key={`${member.id}:${member.row_revision}`} member={member} disabled={busy || !writable}
            onSave={roles => void act(async () => { await api.changeRoles(ledgerId, member, roles); setNewLink(""); setNotice("角色已保存。"); })} />}
        </li>)}</ul>
      </section>
      {admin && <section className="grid gap-5 rounded-md border bg-card p-5">
        <h2 className="section-title">邀请成员</h2>
        <Button className="justify-self-start" disabled={busy || !writable} onClick={() => void act(createInvitation)}>生成邀请链接</Button>
        {newLink && <div className="grid gap-2"><Label htmlFor="new-invitation">新邀请链接（仅本次显示）</Label><Input id="new-invitation" value={newLink} readOnly /></div>}
        <ul className="divide-y">{data.invitations.map(invitation => <li key={invitation.id} className="flex flex-wrap items-center justify-between gap-3 py-4">
          <div className="text-sm"><p>邀请 {invitation.id.slice(0,8)} · {invitationStatus(invitation)}</p><p className="mt-1 text-xs text-muted-foreground">创建于 {new Date(invitation.created_at).toLocaleString()} · 到期 {new Date(invitation.expires_at).toLocaleString()}</p></div>
          <Button size="sm" variant="outline" disabled={busy || !writable || !!invitation.used_at || !!invitation.revoked_at}
            onClick={() => void act(async () => { await api.revokeInvitation(ledgerId, invitation.id); setNewLink(""); setNotice("邀请已撤销。"); })}>撤销邀请</Button>
        </li>)}</ul>
        {!data.invitations.length && <p className="text-sm text-muted-foreground">暂无邀请。</p>}
      </section>}
      <section className="grid gap-3 rounded-md border bg-card p-5"><h2 className="section-title">账本分类</h2>
        <ul className="grid gap-2 text-sm">{data.categories.map(category => <li key={category.id}>{category.name ?? "未记录分类名称"} · {category.type === "EXPENSE" ? "支出" : "收入"} · {category.enabled ? "启用" : "停用"}</li>)}</ul>
      </section>
    </>}
  </div>;
}

export function JoinPage() {
  const { invitationToken = "" } = useParams();
  const { api, checkFailure } = useSession();
  const navigate = useNavigate();
  const [preview, setPreview] = useState<InvitationPreview>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true;
    setPreview(undefined);
    setError("");
    api.inspectInvitation(invitationToken).then(value => { if (active) setPreview(value); })
      .catch(failure => { if (active) { setError(errorMessage(failure)); checkFailure(failure); } });
    return () => { active = false; };
  }, [api, checkFailure, invitationToken, revision]);
  async function join() {
    if (busy || !preview) return;
    setBusy(true);
    setError("");
    try {
      const result = await api.acceptInvitation(invitationToken);
      navigate(`/ledgers/${result.ledger_id}`, { replace: true });
    } catch (failure) { setError(errorMessage(failure)); checkFailure(failure); }
    finally { setBusy(false); }
  }
  return <section className="mx-auto grid max-w-lg gap-5 rounded-md border bg-card p-6 sm:p-8">
    <h1 className="page-title">加入账本</h1>
    {error && <p role="alert" className="text-destructive">{error}</p>}
    {preview ? <>
      <h2 className="section-title">{preview.name ?? "受邀账本"}</h2>
      <p className="text-sm">邀请人：{preview.inviter ?? "未记录显示名"}</p>
      <p className="text-sm text-muted-foreground">到期时间：{new Date(preview.expires_at).toLocaleString()}</p>
      <p>{preview.already_member ? "你已加入此账本，不会消耗有效邀请。" : "确认后以普通成员身份加入；曾有的管理员或审核员权限不会自动恢复。"}</p>
      <Button disabled={busy} onClick={() => void join()}>{busy ? "正在确认…" : preview.already_member ? "打开账本" : "确认加入"}</Button>
    </> : !error && <p role="status">正在检查邀请…</p>}
    {error && <Button variant="outline" disabled={busy} onClick={() => setRevision(value => value + 1)}>重新检查邀请</Button>}
    <Link to="/ledgers" className="text-sm text-primary underline underline-offset-4">返回我的账本</Link>
  </section>;
}
