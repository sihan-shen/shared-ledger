import type { ChangeCommand, ChangeInfo } from "@/api/ledger-api";
import { usePendingCommand } from "@/state/pending-command";
import { useSession } from "@/state/session";

export function useChangeCommand(ledgerId: string, target: string, onSuccess: (value: ChangeInfo) => void) {
  const {api,session,checkFailure}=useSession();
  return usePendingCommand<ChangeCommand,ChangeInfo>(`change:${session!.user_id}:${ledgerId}:${target}`,
    command => api.writeChange(ledgerId,command),onSuccess,checkFailure);
}
