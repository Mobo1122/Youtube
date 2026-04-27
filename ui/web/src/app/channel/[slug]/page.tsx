import { notFound } from "next/navigation";
import Link from "next/link";

import { api } from "@/lib/api";
import { ChannelMasthead } from "@/components/channel/channel-masthead";
import { RunHistoryTable } from "@/components/channel/run-history-table";
import { UpcomingList } from "@/components/channel/upcoming-list";
import { Hairline } from "@/components/primitives";

export const dynamic = "force-dynamic";

export default async function ChannelDetailPage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;

  const now = new Date();
  const horizon = new Date(now);
  horizon.setMonth(horizon.getMonth() + 3); // upcoming = next 3 months

  const [channelsRes, runsRes, calRes] = await Promise.all([
    api.GET("/api/channels"),
    api.GET("/api/runs", { params: { query: { channel: slug, limit: 200 } } }),
    api.GET("/api/calendar", {
      params: { query: { from: now.toISOString(), to: horizon.toISOString() } },
    }),
  ]);

  if (channelsRes.error || runsRes.error) {
    notFound();
  }

  const channels = channelsRes.data ?? [];
  const channel = channels.find((c) => c.name === slug);
  const runs = runsRes.data ?? [];
  const upcoming = (calRes.data ?? [])
    .filter((e) => e.channel === slug)
    .sort((a, b) => a.scheduled_at.localeCompare(b.scheduled_at));

  // Only 404 if the channel slug doesn't exist at all (no YAML config AND
  // no historical run AND no scheduled entry). A configured-but-empty channel
  // should still render — useful for brand-new channels awaiting their first run.
  if (!channel && runs.length === 0 && upcoming.length === 0) {
    notFound();
  }
  const isEmpty = runs.length === 0 && upcoming.length === 0;

  const displayName = channel?.display_name ?? slug;

  // Stats
  const monthCount = countRunsInCurrentMonth(runs);
  const totalSpent = runs.reduce((sum, r) => sum + (r.total_cost_usd ?? 0), 0);

  return (
    <main className="max-w-6xl mx-auto px-8 py-10">
      <nav className="font-mono text-xs text-paper-muted">
        <Link href="/" className="hover:text-ember transition-colors">
          ← home
        </Link>
      </nav>

      <ChannelMasthead
        slug={slug}
        displayName={displayName}
        runCount={runs.length}
        monthCount={monthCount}
        totalSpent={totalSpent}
      />

      <Hairline className="my-8" />

      <UpcomingList entries={upcoming} />

      <Hairline className="my-10" />

      <RunHistoryTable runs={runs} />
    </main>
  );
}

function countRunsInCurrentMonth(runs: { created_at: number }[]): number {
  const now = new Date();
  const year = now.getUTCFullYear();
  const month = now.getUTCMonth();
  return runs.filter((r) => {
    const d = new Date(r.created_at * 1000);
    return d.getUTCFullYear() === year && d.getUTCMonth() === month;
  }).length;
}
