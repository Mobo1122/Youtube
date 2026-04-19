import Link from "next/link";
import type { ChannelCard } from "@/lib/api";
import { SectionHeading, AwaitingBlock } from "@/components/primitives";

const GATE_LABELS: Record<string, string> = {
  script_approval: "script approval",
  thumbnail_approval: "thumbnail approval",
};

type AwaitingGate = {
  gate: string;
  video_id: string;
  topic: string;
};

export function AwaitingList({ cards }: { cards: ChannelCard[] }) {
  return (
    <div>
      <SectionHeading accent count={cards.length}>
        Awaiting You
      </SectionHeading>
      <ul className="mt-3 space-y-2">
        {cards.map((c) => {
          const gate = c.awaiting_gate as unknown as AwaitingGate;
          return (
            <li key={c.name}>
              <Link href={`/run/${gate.video_id}`} className="block group">
                <AwaitingBlock className="group-hover:border-l-[3px] transition-all">
                  <div className="flex items-baseline justify-between gap-4">
                    <div>
                      <div className="font-mono text-xs text-paper-muted">
                        {c.name} &middot; {GATE_LABELS[gate.gate] ?? gate.gate}
                      </div>
                      <div className="font-display text-base text-paper mt-0.5">
                        &ldquo;{gate.topic}&rdquo;
                      </div>
                    </div>
                    <span className="text-ember text-xl leading-none group-hover:translate-x-0.5 transition-transform">
                      &rarr;
                    </span>
                  </div>
                </AwaitingBlock>
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
