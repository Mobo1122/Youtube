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

export default async function CalendarPage() {
  const today = startOfDay(new Date());
  const end = new Date(today);
  end.setUTCDate(end.getUTCDate() + 28);

  const { data, error } = await api.GET("/api/calendar", {
    params: {
      query: { from: today.toISOString(), to: end.toISOString() },
    },
  });

  const entries = data ?? [];

  const byDay = new Map<string, typeof entries>();
  for (const e of entries) {
    const day = new Date(e.scheduled_at).toISOString().slice(0, 10);
    if (!byDay.has(day)) byDay.set(day, []);
    byDay.get(day)!.push(e);
  }

  // Build 4 weeks of days
  const days: Date[] = [];
  for (let i = 0; i < 28; i++) {
    const d = new Date(today);
    d.setUTCDate(today.getUTCDate() + i);
    days.push(d);
  }

  const cells = padToMondayStart(days);
  const todayKey = today.toISOString().slice(0, 10);

  return (
    <main className="max-w-6xl mx-auto px-8 py-10">
      <nav className="font-mono text-xs text-paper-muted">
        <Link href="/" className="hover:text-ember transition-colors">
          ← home
        </Link>
      </nav>

      <h1
        className="mt-6 font-display text-5xl text-paper"
        style={{ fontVariationSettings: '"SOFT" 30, "WONK" 1, "opsz" 72' }}
      >
        Upcoming
      </h1>
      <p className="mt-2 font-mono text-xs text-paper-muted uppercase tracking-[0.2em]">
        next 4 weeks · {entries.length} scheduled
      </p>

      <Hairline className="my-8" />

      {error && (
        <p className="font-mono text-xs text-crimson">
          could not load calendar
        </p>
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
        {cells.map((cell, i) => {
          if (!cell) {
            return <div className="bg-ink min-h-[80px]" key={`pad-${i}`} />;
          }
          const key = cell.toISOString().slice(0, 10);
          const dayEntries = byDay.get(key) ?? [];
          const isToday = key === todayKey;
          return (
            <div key={key} className="bg-ink min-h-[80px] p-1.5">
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
          Nothing scheduled. Populate{" "}
          <span className="font-mono text-xs not-italic">
            studio/calendar.json
          </span>{" "}
          to see upcoming runs here.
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

function padToMondayStart(days: Date[]): (Date | null)[] {
  // JS Date.getUTCDay(): 0 = Sun, 1 = Mon, ..., 6 = Sat
  // We want the first row to start on Monday. If day 0 is not Monday, pad with nulls.
  const first = days[0];
  const dow = first.getUTCDay(); // 0 = Sun, 1 = Mon, ...
  const pad = (dow + 6) % 7; // 0 if Mon, 1 if Tue, ..., 6 if Sun
  return [...Array(pad).fill(null), ...days];
}
