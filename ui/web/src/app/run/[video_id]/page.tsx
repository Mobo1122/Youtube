import { notFound } from "next/navigation";
import { api } from "@/lib/api";
import { displayNameOf, getChannelDisplayMap } from "@/lib/channels";
import { RunMasthead } from "@/components/run/run-masthead";
import { RunActions } from "@/components/run/run-actions";
import { GatePanel } from "@/components/run/gate-panel";
import { StageList } from "@/components/run/stage-list";
import { CostPanel } from "@/components/run/cost-panel";
import { ArtifactsPanel } from "@/components/run/artifacts-panel";
import { ScriptPanel } from "@/components/run/script-panel";
import { PreviewPanel } from "@/components/run/preview-panel";
import { LiveLog } from "@/components/live-log";
import { Hairline, SectionHeading } from "@/components/primitives";

export const dynamic = "force-dynamic";

export default async function RunDetailPage({
  params,
}: {
  params: Promise<{ video_id: string }>;
}) {
  const { video_id } = await params;
  const [{ data: run, error }, displayNames] = await Promise.all([
    api.GET("/api/runs/{video_id}", { params: { path: { video_id } } }),
    getChannelDisplayMap(),
  ]);

  if (error || !run) {
    notFound();
  }

  const channelDisplayName = displayNameOf(displayNames, run.channel);

  return (
    <main className="max-w-6xl mx-auto px-8 py-10">
      <RunMasthead run={run} channelDisplayName={channelDisplayName} />
      <div className="mt-4">
        <RunActions videoId={run.video_id} status={run.status} />
      </div>
      <Hairline className="my-8" />

      <div className="grid grid-cols-1 lg:grid-cols-[2fr_1fr] gap-10">
        <section className="min-w-0">
          {run.gate_blocked_on && (
            <GatePanel videoId={run.video_id} gate={run.gate_blocked_on} />
          )}
          {run.failed_stage && (
            <div className="mb-6 border-l-2 border-crimson pl-4 py-3 bg-ink-raised">
              <div className="font-display text-xs tracking-[0.22em] uppercase text-crimson">
                Failure
              </div>
              <div className="font-mono text-xs text-paper-muted mt-1">
                at stage: <span className="text-paper">{run.failed_stage}</span>
              </div>
            </div>
          )}

          <SectionHeading>Topic</SectionHeading>
          <p
            className="mt-3 font-display text-3xl leading-snug"
            style={{ fontVariationSettings: '"SOFT" 40, "WONK" 1, "opsz" 72' }}
          >
            {run.topic}
          </p>

          {run.youtube_video_id && (
            <p className="mt-6 font-mono text-xs text-paper-muted">
              youtube id:{" "}
              <a
                href={`https://youtu.be/${run.youtube_video_id}`}
                target="_blank"
                rel="noopener"
                className="text-ember hover:underline"
              >
                {run.youtube_video_id}
              </a>
            </p>
          )}

          <PreviewPanel videoId={run.video_id} artifacts={run.artifacts} />

          {run.artifacts.includes("script.json") && (
            <ScriptPanel videoId={run.video_id} />
          )}
        </section>

        <aside className="space-y-8 lg:border-l lg:border-rule lg:pl-10">
          <StageList stages={run.stages} />
          <CostPanel costs={run.costs} total={run.total_cost_usd} />
          <ArtifactsPanel videoId={run.video_id} artifacts={run.artifacts} />
        </aside>
      </div>

      <div className="mt-10">
        <LiveLog videoId={run.video_id} />
      </div>
    </main>
  );
}
