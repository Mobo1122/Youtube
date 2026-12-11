import { BROWSER_API_BASE } from "@/lib/api";
import { SectionHeading } from "@/components/primitives";

// Watch the finished video and review the thumbnails in-page. The API serves
// artifacts with HTTP range support, so the player streams and can seek
// without downloading the whole file first.
export function PreviewPanel({
  videoId,
  artifacts,
}: {
  videoId: string;
  artifacts: string[];
}) {
  const url = (path: string) => `${BROWSER_API_BASE}/api/runs/${videoId}/artifacts/${path}`;
  const video = artifacts.find((a) => a === "video/assembled.mp4");
  const short = artifacts.find((a) => a === "video/shorts.mp4");
  const thumbs = artifacts.filter((a) => a.startsWith("thumbnails/"));

  if (!video && !short && thumbs.length === 0) return null;

  return (
    <div className="mt-8">
      <SectionHeading>Preview</SectionHeading>
      {video && (
        <video
          controls
          preload="metadata"
          poster={thumbs[0] ? url(thumbs[0]) : undefined}
          src={url(video)}
          className="mt-4 w-full aspect-video bg-black"
        />
      )}
      {thumbs.length > 0 && (
        <div className="mt-4 grid grid-cols-1 sm:grid-cols-3 gap-3">
          {thumbs.map((t) => (
            <a key={t} href={url(t)} target="_blank" rel="noopener">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={url(t)}
                alt={t.replace("thumbnails/", "")}
                loading="lazy"
                className="w-full aspect-video object-cover border border-rule hover:border-ember"
              />
            </a>
          ))}
        </div>
      )}
      {short && (
        <details className="mt-4">
          <summary className="font-mono text-xs text-paper-muted cursor-pointer">
            short
          </summary>
          <video
            controls
            preload="none"
            src={url(short)}
            className="mt-3 max-h-[70vh] bg-black"
          />
        </details>
      )}
    </div>
  );
}
