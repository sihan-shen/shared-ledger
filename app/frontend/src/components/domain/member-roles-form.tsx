import { useState, type FormEvent } from "react";
import type { MemberInfo, MembershipRole } from "@/api/ledger-api";
import { Button } from "@/components/ui/button";

export const roleLabels: Record<MembershipRole, string> = { MEMBER: "普通成员", ADMIN: "管理员", REVIEWER: "审核员" };

export function MemberRolesForm({ member, disabled, onSave }: {
  member: MemberInfo;
  disabled: boolean;
  onSave: (roles: MembershipRole[]) => void;
}) {
  const [roles, setRoles] = useState(member.roles);
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!disabled && roles.length) onSave(roles);
  }
  return <form onSubmit={submit} className="flex flex-wrap items-center gap-4" aria-label={`设置${member.display_name ?? "历史成员"}的角色`}>
    <fieldset disabled={disabled} className="flex flex-wrap gap-4">
      {(Object.keys(roleLabels) as MembershipRole[]).map(role => <label key={role} className="flex min-h-10 items-center gap-2 text-sm">
        <input type="checkbox" checked={roles.includes(role)} onChange={event => setRoles(current => event.target.checked ? [...current, role] : current.filter(value => value !== role))} />
        {roleLabels[role]}
      </label>)}
    </fieldset>
    <Button size="sm" variant="outline" disabled={disabled || !roles.length} type="submit">保存角色</Button>
  </form>;
}
