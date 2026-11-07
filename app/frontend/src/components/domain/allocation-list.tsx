import { memberName, type MemberSummary, type Allocation } from "@/domain/ledger";
import { MemberAvatar } from "./member-avatar";
import { MoneyText } from "./money-text";

export function AllocationList({
  allocations,
  members,
  currentMemberId,
}: {
  allocations: readonly Allocation[];
  members: readonly MemberSummary[];
  currentMemberId?: string;
}) {
  return (
    <ul className="divide-y rounded-md border px-4">
      {allocations.map((item) => (
        <li
          key={item.memberId}
          className="flex items-center justify-between gap-3 py-3"
        >
          <div className="flex min-w-0 items-center gap-3">
            <MemberAvatar
              member={members.find((member) => member.id === item.memberId)}
            />
            <span>
              {memberName(members, item.memberId)}
              {item.memberId === currentMemberId && (
                <span className="ml-2 text-xs text-muted-foreground">我</span>
              )}
            </span>
          </div>
          <MoneyText cents={item.cents} />
        </li>
      ))}
    </ul>
  );
}
