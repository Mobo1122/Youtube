import type { MonthRollup } from "@/lib/api";
import { SectionHeading } from "@/components/primitives";

export function MonthRollupStrip({ rollup }: { rollup: MonthRollup }) {
  return (
    <div>
      <SectionHeading>This Month</SectionHeading>
      <div className="mt-4 flex flex-wrap items-baseline gap-x-8 gap-y-2 font-mono tabular-nums">
        <Stat label="published" value={rollup.videos_published.toString()} />
        <Separator />
        <Stat label="spent" value={`$${rollup.total_cost_usd.toFixed(2)}`} />
        <Separator />
        <Stat label="runs completed" value={rollup.runs_completed.toString()} />
      </div>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <span>
      <span className="text-paper text-2xl">{value}</span>
      <span className="text-paper-muted text-xs ml-2 uppercase tracking-wider">{label}</span>
    </span>
  );
}

function Separator() {
  return <span className="text-paper-muted opacity-40">&middot;</span>;
}
