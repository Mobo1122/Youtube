import Link from "next/link";
import { api } from "@/lib/api";
import { displayNameOf, getChannelDisplayMap } from "@/lib/channels";
import { Hairline, SectionHeading } from "@/components/primitives";

export const dynamic = "force-dynamic";

export default async function MetricsPage() {
  const [{ data, error }, displayNames] = await Promise.all([
    api.GET("/api/metrics/youtube"),
    getChannelDisplayMap(),
  ]);

  const rows = data ?? [];
  const totalViews = rows.reduce((s, r) => s + r.total_views, 0);
  const totalWatch = rows.reduce((s, r) => s + r.total_watch_time_min, 0);

  return (
    <main className="max-w-5xl mx-auto px-8 py-10">
      <nav className="font-mono text-xs text-paper-muted">
        <Link href="/" className="hover:text-ember transition-colors">
          ← home
        </Link>
      </nav>

      <h1
        className="mt-6 font-display text-5xl text-paper"
        style={{ fontVariationSettings: '"SOFT" 30, "WONK" 1, "opsz" 72' }}
      >
        Audience
      </h1>

      <div className="mt-4 flex gap-x-8 font-mono tabular-nums">
        <Stat label="views" value={formatCompact(totalViews)} />
        <Stat label="watch min" value={formatCompact(totalWatch)} />
        <Stat label="videos tracked" value={rows.length.toString()} />
      </div>

      <Hairline className="my-8" />

      {error && (
        <p className="font-mono text-xs text-crimson">
          could not load metrics
        </p>
      )}

      {rows.length === 0 ? (
        <p className="font-display italic text-paper-muted text-center py-16">
          No metrics yet. Re-authenticate each channel (the new analytics
          scope requires it) and run{" "}
          <span className="font-mono text-xs not-italic">
            python -m scripts.fetch_yt_metrics
          </span>{" "}
          to populate this view.
        </p>
      ) : (
        <div>
          <SectionHeading count={rows.length}>Videos</SectionHeading>
          <div className="mt-6">
            <div className="grid grid-cols-[1fr_auto_auto_auto] gap-x-6 font-mono text-[11px] uppercase tracking-wider text-paper-muted border-b border-rule pb-2">
              <span>Topic / Channel</span>
              <span className="text-right">Views</span>
              <span className="text-right">Watch (min)</span>
              <span className="text-right">Days</span>
            </div>
            <ul>
              {rows.map((row) => (
                <li key={row.youtube_video_id}>
                  <Link
                    href={`/run/${row.video_id}`}
                    className="grid grid-cols-[1fr_auto_auto_auto] gap-x-6 py-3 border-b border-rule/40 hover:bg-ink-raised group items-baseline"
                  >
                    <div className="min-w-0">
                      <div className="font-body text-sm text-paper truncate group-hover:text-ember transition-colors">
                        {row.topic}
                      </div>
                      <div className="font-mono text-[10px] text-paper-muted uppercase tracking-wider">
                        {displayNameOf(displayNames, row.channel)} ·{" "}
                        <a
                          href={`https://youtu.be/${row.youtube_video_id}`}
                          target="_blank"
                          rel="noopener"
                          className="hover:text-ember"
                        >
                          yt
                        </a>
                      </div>
                    </div>
                    <span className="font-mono text-sm tabular-nums text-right self-center text-paper">
                      {formatCompact(row.total_views)}
                    </span>
                    <span className="font-mono text-sm tabular-nums text-right self-center text-paper-muted">
                      {formatCompact(row.total_watch_time_min)}
                    </span>
                    <span className="font-mono text-sm tabular-nums text-right self-center text-paper-muted">
                      {row.days_tracked}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </main>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <span>
      <span className="text-paper text-2xl">{value}</span>
      <span className="text-paper-muted text-xs ml-2 uppercase tracking-wider">
        {label}
      </span>
    </span>
  );
}

function formatCompact(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return n.toFixed(0);
}
