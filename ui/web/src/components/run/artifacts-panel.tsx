import { BROWSER_API_BASE } from "@/lib/api";
import { SectionHeading } from "@/components/primitives";

export function ArtifactsPanel({
  videoId,
  artifacts,
}: {
  videoId: string;
  artifacts: string[];
}) {
  return (
    <div>
      <SectionHeading>Artifacts</SectionHeading>
      {artifacts.length === 0 ? (
        <p className="mt-4 font-mono text-xs text-paper-muted italic">nothing assembled yet</p>
      ) : (
        <ul className="mt-4 space-y-1">
          {artifacts.map((path) => (
            <li key={path} className="flex items-center justify-between font-mono text-xs">
              <span className="truncate text-paper-muted">{path}</span>
              <a
                href={`${BROWSER_API_BASE}/api/runs/${videoId}/artifacts/${path}`}
                target="_blank"
                rel="noopener"
                className="text-ember hover:underline ml-3"
              >
                ↓
              </a>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
