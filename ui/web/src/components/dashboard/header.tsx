import Link from "next/link";

export function Header() {
  const now = new Date();
  const weekday = now
    .toLocaleDateString("en-US", { weekday: "short" })
    .toUpperCase();
  const day = now
    .toLocaleDateString("en-US", { day: "2-digit", month: "short" })
    .toUpperCase();
  const time = now.toLocaleTimeString("en-US", { hour12: false });

  return (
    <div className="flex items-baseline justify-between">
      <h1
        className="font-display text-3xl tracking-tight"
        style={{ fontVariationSettings: '"SOFT" 30, "WONK" 1, "opsz" 72' }}
      >
        MIDNIGHT &middot; <span className="text-paper-muted">CONTROL</span>
      </h1>
      <div className="flex items-baseline gap-6">
        <Link
          href="/gates"
          className="font-mono text-xs text-paper-muted hover:text-ember uppercase tracking-[0.2em]"
        >
          gates
        </Link>
        <Link
          href="/costs"
          className="font-mono text-xs text-paper-muted hover:text-ember uppercase tracking-[0.2em]"
        >
          ledger
        </Link>
        <Link
          href="/calendar"
          className="font-mono text-xs text-paper-muted hover:text-ember uppercase tracking-[0.2em]"
        >
          calendar
        </Link>
        <Link
          href="/metrics"
          className="font-mono text-xs text-paper-muted hover:text-ember uppercase tracking-[0.2em]"
        >
          metrics
        </Link>
        <span className="font-mono text-sm text-paper-muted tabular-nums">
          {weekday} {day} &middot; {time}
        </span>
      </div>
    </div>
  );
}
