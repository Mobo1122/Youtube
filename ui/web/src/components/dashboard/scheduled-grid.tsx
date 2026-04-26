import Link from "next/link";
import type { ChannelCard } from "@/lib/api";
import { SectionHeading, Hairline } from "@/components/primitives";

export function ScheduledGrid({ cards }: { cards: ChannelCard[] }) {
  // For v1 we don't have a real calendar feed — show all channels as tiles with
  // their current_run or a quiet "queued" state. Phase 5 wires in the real
  // schedule from studio/calendar.json.
  return (
    <div>
      <SectionHeading>Channels</SectionHeading>
      <ul className="mt-3 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
        {cards.map((c) => (
          <li key={c.name} className="hairline px-4 py-3">
            <Link href={`/channel/${c.name}`} className="block group">
              <div className="font-mono text-[10px] tracking-[0.2em] uppercase text-paper-muted">
                {c.name}
              </div>
              <div className="font-display text-lg mt-0.5 group-hover:text-ember transition-colors">
                {c.display_name}
              </div>
              <Hairline className="my-2 opacity-40" />
              {c.current_run ? (
                <div>
                  <div className="font-mono text-xs text-paper-muted truncate">
                    {c.current_run.topic}
                  </div>
                  <div className="font-mono text-[10px] text-ember mt-0.5">
                    {c.current_run.status}
                  </div>
                </div>
              ) : (
                <div className="font-mono text-xs text-paper-muted italic">idle</div>
              )}
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
