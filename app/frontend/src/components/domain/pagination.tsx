import { Button } from "@/components/ui/button";

export function Pagination({
  offset,
  nextOffset,
  onChange,
}: {
  offset: number;
  nextOffset: number | null;
  onChange: (offset: number) => void;
}) {
  return (
    <div className="flex gap-3">
      <Button
        variant="outline"
        disabled={offset === 0}
        onClick={() => onChange(Math.max(0, offset - 50))}
      >
        上一页
      </Button>
      <Button
        variant="outline"
        disabled={nextOffset === null}
        onClick={() => onChange(nextOffset!)}
      >
        下一页
      </Button>
    </div>
  );
}
