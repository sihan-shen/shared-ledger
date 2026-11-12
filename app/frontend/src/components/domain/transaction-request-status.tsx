import { Button } from "@/components/ui/button";

export function TransactionRequestStatus({ pending, busy, error, onRetry }: {
  pending: boolean; busy: boolean; error: string; onRetry: () => void;
}) {
  return <>
    {pending && <div role="status" className="grid gap-3 rounded-md border bg-accent p-4 text-sm">
      <p>{busy ? "正在确认操作结果…" : "操作结果尚未确认。当前内容已保留，请重试原请求。"}</p>
      <Button variant="outline" className="justify-self-start" disabled={busy} onClick={onRetry}>重试原请求</Button>
    </div>}
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
  </>;
}
