import Link from "next/link";
import type { RunSummary } from "@/lib/api";
import { SectionHeading, MonoTimestamp, StatusPill } from "@/components/primitives";

export function RunHistoryTable({ runs }: { runs: RunSummary[] }) {
  if (runs.length === 0) {
    return (
      <div>
        <SectionHeading>History</SectionHeading>
        <p className="mt-6 font-display italic text-paper-muted text-center py-12">
          No runs on the wire yet.
        </p>
      </div>
    );
  }

  return (
    <div>
      <SectionHeading count={runs.length}>History</SectionHeading>
      <div className="mt-6">
        <div className="grid grid-cols-[auto_1fr_auto_auto] gap-x-6 gap-y-0 font-mono text-[11px] tracking-wider uppercase text-paper-muted pb-2 border-b border-rule">
          <span>Date</span>
          <span>Topic</span>
          <span className="text-right">Status</span>
          <span className="text-right">Cost</span>
        </div>
        <ul>
          {runs.map((run) => (
            <li key={run.video_id}>
              <Link
                href={`/run/${run.video_id}`}
                className="grid grid-cols-[auto_1fr_auto_auto] gap-x-6 py-3 border-b border-rule/40 hover:bg-ink-raised group items-baseline"
              >
                <MonoTimestamp unix={run.created_at} format="date" className="text-xs" />
                <span className="font-body text-sm text-paper truncate group-hover:text-ember transition-colors">
                  {run.topic || <em className="text-paper-muted italic">(no topic)</em>}
                </span>
                <span className="text-right">
                  <StatusPill status={run.status} />
                </span>
                <span className="font-mono text-xs tabular-nums text-right self-center">
                  ${run.total_cost_usd.toFixed(2)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
