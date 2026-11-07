import type { MemberSummary } from "@/domain/ledger";
import { cn } from "@/lib/utils";

export function MemberAvatar({
  member,
  className,
}: {
  member?: Pick<MemberSummary, "name" | "initial">;
  className?: string;
}) {
  return (
    <span
      aria-label={member?.name ?? "未知成员"}
      className={cn(
        "inline-flex size-9 shrink-0 items-center justify-center rounded-full text-sm font-semibold",
        "bg-accent text-accent-foreground",
        className,
      )}
    >
      {member?.initial ?? "?"}
    </span>
  );
}
