import clsx from "clsx";

export function CostLine({
  label,
  amount,
  emphasis = false,
  className = "",
}: {
  label: string;
  amount: number;
  emphasis?: boolean;
  className?: string;
}) {
  return (
    <div
      className={clsx(
        "flex justify-between font-mono text-sm tabular-nums",
        emphasis && "text-paper",
        !emphasis && "text-paper-muted",
        className,
      )}
    >
      <span>{label}</span>
      <span className={emphasis ? "text-paper" : ""}>${amount.toFixed(2)}</span>
    </div>
  );
}
