import type { TransactionCommand, TransactionInfo } from "@/api/ledger-api";
import { usePendingCommand } from "@/state/pending-command";
import { useSession } from "@/state/session";

export function useTransactionCommand(ledgerId: string, target: string, onSuccess: (value: TransactionInfo) => void) {
  const { api, session, checkFailure } = useSession();
  return usePendingCommand<TransactionCommand, TransactionInfo>(
    `transaction:${session!.user_id}:${ledgerId}:${target}`,
    command => api.writeTransaction(ledgerId, command), onSuccess, checkFailure,
  );
}
