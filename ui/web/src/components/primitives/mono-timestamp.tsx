import clsx from "clsx";

type Format = "time" | "date" | "datetime" | "relative" | "duration";

export function MonoTimestamp({
  unix,
  format = "time",
  className = "",
}: {
  unix: number;
  format?: Format;
  className?: string;
}) {
  const d = new Date(unix * 1000);
  let formatted: string;
  switch (format) {
    case "time":
      formatted = d.toLocaleTimeString("en-US", { hour12: false });
      break;
    case "date":
      formatted = d.toLocaleDateString("en-US", { year: "numeric", month: "short", day: "2-digit" });
      break;
    case "datetime":
      formatted = d.toLocaleString("en-US", { hour12: false });
      break;
    case "duration":
      formatted = formatDuration(unix);
      break;
    case "relative":
      formatted = relative(d);
      break;
  }
  return (
    <time
      className={clsx("font-mono text-paper-muted tabular-nums", className)}
      dateTime={d.toISOString()}
    >
      {formatted}
    </time>
  );
}

function relative(d: Date): string {
  const s = (Date.now() - d.getTime()) / 1000;
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

function formatDuration(totalSeconds: number): string {
  const h = Math.floor(totalSeconds / 3600);
  const m = Math.floor((totalSeconds % 3600) / 60);
  const s = Math.floor(totalSeconds % 60);
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  if (m > 0) return `${m}m ${String(s).padStart(2, "0")}s`;
  return `${s}s`;
}
