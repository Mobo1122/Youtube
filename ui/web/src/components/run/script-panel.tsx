import { API_BASE } from "@/lib/api";
import { SectionHeading } from "@/components/primitives";

type Segment = {
  segment_index: number;
  segment_type?: string | null;
  narration_text: string;
};

type Script = {
  title?: string;
  description?: string;
  script_segments?: Segment[];
};

// Sleep narration is read slowly; ~130 wpm matches the 0.9x Kokoro speed.
const WORDS_PER_MINUTE = 150 // measured Kokoro narration pace;

async function loadScript(videoId: string): Promise<Script | null> {
  try {
    // Server component: API_BASE is the Docker-internal URL here, which is
    // right for a server-side fetch (never put it in an href).
    const res = await fetch(
      `${API_BASE}/api/runs/${videoId}/artifacts/script.json`,
      { cache: "no-store" },
    );
    if (!res.ok) return null;
    return (await res.json()) as Script;
  } catch {
    return null;
  }
}

export async function ScriptPanel({ videoId }: { videoId: string }) {
  const script = await loadScript(videoId);
  if (!script) {
    return (
      <p className="mt-4 font-mono text-xs text-paper-muted italic">
        script.json could not be loaded
      </p>
    );
  }

  const segments = script.script_segments ?? [];
  const words = segments.reduce(
    (n, s) => n + (s.narration_text?.split(/\s+/).filter(Boolean).length ?? 0),
    0,
  );

  return (
    <div className="mt-10">
      <SectionHeading>Script</SectionHeading>
      {script.title && (
        <p className="mt-3 font-display text-xl leading-snug">{script.title}</p>
      )}
      <p className="mt-2 font-mono text-xs text-paper-muted">
        {segments.length} segments · {words.toLocaleString()} words · ~
        {Math.round(words / WORDS_PER_MINUTE)} min narration
      </p>
      <div className="mt-4 space-y-2">
        {segments.map((seg, i) => (
          <details
            key={seg.segment_index}
            open={i === 0}
            className="border-l border-rule pl-4 py-1"
          >
            <summary className="cursor-pointer font-mono text-xs text-paper-muted">
              segment {seg.segment_index + 1}
              {seg.segment_type ? ` · ${seg.segment_type}` : ""}
              {" · "}
              {seg.narration_text.split(/\s+/).filter(Boolean).length} words
            </summary>
            <p className="mt-2 text-sm leading-relaxed whitespace-pre-line text-paper">
              {seg.narration_text}
            </p>
          </details>
        ))}
      </div>
    </div>
  );
}
