import Link from "next/link";
import type { ChannelCard } from "@/lib/api";
import { EmberDot, SectionHeading, StageBar, MonoTimestamp } from "@/components/primitives";

export function OnAirList({ cards }: { cards: ChannelCard[] }) {
  if (cards.length === 0) {
    return (
      <div>
        <SectionHeading>On Air</SectionHeading>
        <p className="mt-3 font-display italic text-paper-muted text-sm">
          The booth is dark. No runs in flight.
        </p>
      </div>
    );
  }

  return (
    <div>
      <SectionHeading>On Air</SectionHeading>
      <ul className="mt-3 space-y-5">
        {cards.map((c) => {
          const run = c.current_run!;
          const elapsed = run.created_at ? Math.floor(Date.now() / 1000 - run.created_at) : 0;
          return (
            <li key={c.name}>
              <Link
                href={`/run/${run.video_id}`}
                className="block hover:bg-ink-raised -mx-2 px-2 py-1 transition-colors"
              >
                <div className="flex items-baseline gap-3">
                  <EmberDot pulsing />
                  <span className="font-mono text-sm text-paper-muted">{c.display_name || c.name}</span>
                  <span className="font-display text-base">{run.topic}</span>
                </div>
                <div className="mt-2 pl-5 flex items-center gap-4">
                  <span className="font-mono text-xs text-paper-muted flex-shrink-0 w-44">
                    {run.failed_stage ?? "running"}
                  </span>
                  <StageBar progress={0.4} status={run.status} className="flex-1 max-w-xs" />
                  <MonoTimestamp unix={elapsed} format="duration" className="text-xs" />
                  <span className="font-mono text-xs tabular-nums">
                    ${run.total_cost_usd.toFixed(2)}
                  </span>
                </div>
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
