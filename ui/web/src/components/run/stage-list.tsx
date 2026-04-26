import type { StageInfo } from "@/lib/api";
import { SectionHeading, StageBar, MonoTimestamp } from "@/components/primitives";

const STAGE_ORDER = [
  "script_generation",
  "audio_production",
  "video_clip_generation",
  "video_assembly",
  "thumbnail_generation",
  "youtube_upload",
];

const STAGE_LABELS: Record<string, string> = {
  script_generation: "Script",
  audio_production: "Audio",
  video_clip_generation: "Clips",
  video_assembly: "Assembly",
  thumbnail_generation: "Thumbnails",
  youtube_upload: "Upload",
};

export function StageList({ stages }: { stages: StageInfo[] }) {
  const byName = new Map(stages.map((s) => [s.name, s]));
  return (
    <div>
      <SectionHeading>Stages</SectionHeading>
      <ul className="mt-4 space-y-4">
        {STAGE_ORDER.map((name) => {
          const s = byName.get(name);
          return (
            <li key={name}>
              <div className="flex items-baseline justify-between">
                <span className="font-display text-sm">{STAGE_LABELS[name]}</span>
                <span className="font-mono text-xs text-paper-muted uppercase tracking-wider">
                  {s?.status ?? "pending"}
                </span>
              </div>
              <StageBar
                progress={s?.progress ?? 0}
                status={s?.status ?? "pending"}
                className="mt-1.5"
              />
              {s?.message && (
                <div className="font-mono text-[11px] text-paper-muted mt-1 truncate">
                  {s.message}
                </div>
              )}
              {s?.started_at && (
                <div className="font-mono text-[11px] text-paper-muted mt-1">
                  <MonoTimestamp unix={s.started_at} format="time" />
                  {s.finished_at && (
                    <>
                      {" → "}
                      <MonoTimestamp unix={s.finished_at} format="time" />
                    </>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
