import Link from "next/link";
import type { RunDetail } from "@/lib/api";
import { EmberDot, MonoTimestamp, StatusPill } from "@/components/primitives";

export function RunMasthead({
  run,
  channelDisplayName,
}: {
  run: RunDetail;
  channelDisplayName?: string;
}) {
  const isRunning = run.status === "running";
  return (
    <div>
      <div className="flex items-baseline gap-3 font-mono text-xs text-paper-muted">
        <Link href="/" className="hover:text-ember transition-colors">
          home
        </Link>
        <span className="opacity-50">/</span>
        <Link href={`/channel/${run.channel}`} className="hover:text-ember transition-colors">
          {channelDisplayName ?? run.channel}
        </Link>
      </div>
      <div className="mt-3 flex items-baseline gap-4 flex-wrap">
        {isRunning && <EmberDot pulsing />}
        <h1
          className="font-display text-4xl tracking-tight"
          style={{ fontVariationSettings: '"SOFT" 30, "WONK" 1, "opsz" 96' }}
        >
          {runTitleSlug(run.video_id)}
        </h1>
        <StatusPill status={run.status} />
      </div>
      <div className="mt-2 font-mono text-xs text-paper-muted flex flex-wrap gap-x-6 gap-y-1">
        <span>
          video_id <span className="text-paper">{run.video_id}</span>
        </span>
        <span>
          started <MonoTimestamp unix={run.created_at} format="datetime" />
        </span>
        {run.finished_at && (
          <span>
            finished <MonoTimestamp unix={run.finished_at} format="datetime" />
          </span>
        )}
      </div>
    </div>
  );
}

function runTitleSlug(videoId: string): string {
  // video_id is like "20260415_120000_abc123" — turn into "0xAC123" style slug.
  const tail = videoId.split("_").at(-1) ?? videoId;
  return `0x${tail.toUpperCase()}`;
}
