import clsx from "clsx";

const SEGMENTS = 20;

export function StageBar({
  progress,
  status,
  className = "",
}: {
  progress: number;
  status: "pending" | "running" | "completed" | "failed" | "skipped" | string;
  className?: string;
}) {
  const fillColor =
    status === "failed" ? "bg-crimson" :
    status === "completed" ? "bg-moss" :
    status === "running" ? "bg-ember" :
    "bg-rule";
  const filled = Math.max(0, Math.min(SEGMENTS, Math.round(progress * SEGMENTS)));

  return (
    <div
      role="progressbar"
      aria-valuenow={Math.round(progress * 100)}
      aria-valuemin={0}
      aria-valuemax={100}
      className={clsx("flex gap-[1px] h-[2px]", className)}
    >
      {Array.from({ length: SEGMENTS }).map((_, i) => (
        <span
          key={i}
          className={clsx("flex-1", i < filled ? fillColor : "bg-rule/40")}
        />
      ))}
    </div>
  );
}
