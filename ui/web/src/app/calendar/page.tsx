import Link from "next/link";
import { api } from "@/lib/api";
import { Hairline } from "@/components/primitives";

export const dynamic = "force-dynamic";

const CHANNEL_SHORT: Record<string, string> = {
  reddit_sleep: "reddit",
  philosophy_sleep: "philosophy",
  horror_sleep: "horror",
  mythology_sleep: "mythology",
  science_sleep: "science",
  historian_sleep: "historian",
  history_sleep: "history",
};

const WEEKS = 4;

export default async function CalendarPage({
  searchParams,
}: {
  searchParams: Promise<{ start?: string }>;
}) {
  const { start: startParam } = await searchParams;
  const anchor = startParam ? parseDayUTC(startParam) : startOfDay(new Date());
  const monday = mondayOf(anchor);
  const end = new Date(monday);
  end.setUTCDate(end.getUTCDate() + WEEKS * 7);

  const { data, error } = await api.GET("/api/calendar", {
    params: {
      query: { from: monday.toISOString(), to: end.toISOString() },
    },
  });

  const entries = data ?? [];

  const byDay = new Map<string, typeof entries>();
  for (const e of entries) {
    const day = new Date(e.scheduled_at).toISOString().slice(0, 10);
    if (!byDay.has(day)) byDay.set(day, []);
    byDay.get(day)!.push(e);
  }

  const days: Date[] = [];
  for (let i = 0; i < WEEKS * 7; i++) {
    const d = new Date(monday);
    d.setUTCDate(monday.getUTCDate() + i);
    days.push(d);
  }

  const todayKey = startOfDay(new Date()).toISOString().slice(0, 10);

  const prev = new Date(monday);
  prev.setUTCDate(prev.getUTCDate() - WEEKS * 7);
  const next = new Date(monday);
  next.setUTCDate(next.getUTCDate() + WEEKS * 7);
  const isCurrentWindow =
    monday.toISOString().slice(0, 10) ===
    mondayOf(startOfDay(new Date())).toISOString().slice(0, 10);

  const fmtDay = (d: Date) =>
    d.toLocaleDateString("en-US", {
      month: "short",
      day: "2-digit",
      timeZone: "UTC",
    });
  const rangeLabel = `${fmtDay(monday)} – ${fmtDay(
    new Date(end.getTime() - 86_400_000),
  )}`;

  return (
    <main className="max-w-6xl mx-auto px-8 py-10">
      <nav className="font-mono text-xs text-paper-muted">
        <Link href="/" className="hover:text-ember transition-colors">
          ← home
        </Link>
      </nav>

      <div className="mt-6 flex items-baseline justify-between gap-6 flex-wrap">
        <h1
          className="font-display text-5xl text-paper"
          style={{ fontVariationSettings: '"SOFT" 30, "WONK" 1, "opsz" 72' }}
        >
          Upcoming
        </h1>
        <div className="flex items-baseline gap-3 font-mono text-xs uppercase tracking-[0.2em] text-paper-muted">
          <Link
            href={`/calendar?start=${prev.toISOString().slice(0, 10)}`}
            className="hover:text-ember transition-colors"
          >
            ← prev
          </Link>
          {!isCurrentWindow && (
            <Link href="/calendar" className="hover:text-ember transition-colors">
              today
            </Link>
          )}
          <span className="text-paper">{rangeLabel}</span>
          <Link
            href={`/calendar?start=${next.toISOString().slice(0, 10)}`}
            className="hover:text-ember transition-colors"
          >
            next →
          </Link>
        </div>
      </div>
      <p className="mt-2 font-mono text-xs text-paper-muted uppercase tracking-[0.2em]">
        {WEEKS} weeks · {entries.length} scheduled in window
      </p>

      <Hairline className="my-8" />

      {error && (
        <p className="font-mono text-xs text-crimson">could not load calendar</p>
      )}

      <div className="grid grid-cols-7 gap-[1px] bg-rule/40">
        {["mon", "tue", "wed", "thu", "fri", "sat", "sun"].map((d) => (
          <div
            key={d}
            className="bg-ink font-mono text-[10px] tracking-[0.2em] uppercase text-paper-muted px-2 py-2 text-center"
          >
            {d}
          </div>
        ))}
        {days.map((cell) => {
          const key = cell.toISOString().slice(0, 10);
          const dayEntries = byDay.get(key) ?? [];
          const isToday = key === todayKey;
          return (
            <div key={key} className="bg-ink min-h-[88px] p-1.5">
              <div
                className={`font-mono text-[10px] tabular-nums ${
                  isToday ? "text-ember" : "text-paper-muted"
                }`}
              >
                {cell.getUTCDate()}
              </div>
              {dayEntries.length > 0 && (
                <ul className="mt-1 space-y-0.5">
                  {dayEntries.map((e, j) => (
                    <li
                      key={j}
                      className="font-mono text-[10px] text-paper border-l-2 border-ember pl-1.5 truncate"
                      title={`${e.channel} · ${e.topic}`}
                    >
                      {CHANNEL_SHORT[e.channel] ?? e.channel}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          );
        })}
      </div>

      {entries.length === 0 && !error && (
        <p className="mt-10 font-display italic text-paper-muted text-center py-8">
          Nothing scheduled in this window.
        </p>
      )}
    </main>
  );
}

function startOfDay(d: Date): Date {
  const x = new Date(d);
  x.setUTCHours(0, 0, 0, 0);
  return x;
}

function parseDayUTC(s: string): Date {
  const parts = s.split("-");
  if (parts.length !== 3) return startOfDay(new Date());
  const [y, m, d] = parts.map((p) => Number.parseInt(p, 10));
  if (!y || !m || !d) return startOfDay(new Date());
  return new Date(Date.UTC(y, m - 1, d));
}

function mondayOf(d: Date): Date {
  const dow = d.getUTCDay();
  const offset = (dow + 6) % 7;
  const m = new Date(d);
  m.setUTCDate(m.getUTCDate() - offset);
  return startOfDay(m);
}
