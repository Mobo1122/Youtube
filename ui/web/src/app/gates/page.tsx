import Link from "next/link";
import { api } from "@/lib/api";
import { displayNameOf, getChannelDisplayMap } from "@/lib/channels";
import { AwaitingBlock, Hairline } from "@/components/primitives";

export const dynamic = "force-dynamic";

const GATE_LABELS: Record<string, string> = {
  script_approval: "script approval",
  thumbnail_approval: "thumbnail approval",
};

export default async function GatesPage() {
  const [{ data, error }, displayNames] = await Promise.all([
    api.GET("/api/gates/pending"),
    getChannelDisplayMap(),
  ]);

  return (
    <main className="max-w-4xl mx-auto px-8 py-10">
      <nav className="font-mono text-xs text-paper-muted">
        <Link href="/" className="hover:text-ember transition-colors">
          ← home
        </Link>
      </nav>

      <h1
        className="mt-6 font-display text-5xl text-paper"
        style={{ fontVariationSettings: '"SOFT" 30, "WONK" 1, "opsz" 72' }}
      >
        Awaiting <span className="text-paper-muted">your call.</span>
      </h1>

      <Hairline className="my-8" />

      {error && (
        <p className="font-mono text-xs text-crimson">
          Could not load pending gates: {JSON.stringify(error)}
        </p>
      )}

      {data && data.length === 0 && (
        <p className="font-display italic text-paper-muted text-center py-16">
          Nothing paused. Everything is flowing.
        </p>
      )}

      {data && data.length > 0 && (
        <ul className="space-y-3">
          {data.map((run) => (
            <li key={run.video_id}>
              <Link href={`/run/${run.video_id}`} className="block group">
                <AwaitingBlock className="group-hover:border-l-[3px] transition-all">
                  <div className="flex items-baseline justify-between gap-4">
                    <div>
                      <div className="font-mono text-xs text-paper-muted">
                        {displayNameOf(displayNames, run.channel)} ·{" "}
                        {GATE_LABELS[run.gate_blocked_on ?? ""] ??
                          run.gate_blocked_on}
                      </div>
                      <div className="font-display text-lg text-paper mt-0.5">
                        &ldquo;{run.topic}&rdquo;
                      </div>
                    </div>
                    <span className="text-ember text-xl leading-none group-hover:translate-x-0.5 transition-transform">
                      →
                    </span>
                  </div>
                </AwaitingBlock>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
