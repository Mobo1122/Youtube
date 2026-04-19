import clsx from "clsx";

export function StatusPill({
  status,
  className = "",
}: {
  status: string;
  className?: string;
}) {
  const color =
    status === "failed" ? "text-crimson border-crimson" :
    status === "completed" ? "text-moss border-moss" :
    status === "running" ? "text-ember border-ember" :
    status === "paused" ? "text-ember-dim border-ember-dim" :
    status === "incomplete" ? "text-paper-muted border-paper-muted" :
    status === "cancelled" ? "text-paper-muted border-paper-muted opacity-60" :
    "text-paper-muted border-rule";

  return (
    <span
      className={clsx(
        "inline-block font-mono text-[10px] uppercase tracking-wider px-1.5 py-0.5 border",
        color,
        className,
      )}
    >
      {status}
    </span>
  );
}
