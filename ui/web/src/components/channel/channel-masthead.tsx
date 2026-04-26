export function ChannelMasthead({
  slug,
  displayName,
  runCount,
  monthCount,
  totalSpent,
}: {
  slug: string;
  displayName: string;
  runCount: number;
  monthCount: number;
  totalSpent: number;
}) {
  // Split display name into two words for big stacked display
  const words = displayName.trim().split(/\s+/);
  const firstLine = words[0] ?? "";
  const restLine = words.slice(1).join(" ");

  return (
    <div className="mt-6">
      <div className="font-mono text-xs text-paper-muted uppercase tracking-[0.2em]">
        {slug}
      </div>
      <h1
        className="mt-4 font-display leading-[0.9] text-paper"
        style={{ fontVariationSettings: '"SOFT" 40, "WONK" 1, "opsz" 144' }}
      >
        <div className="text-6xl sm:text-7xl lg:text-8xl">{firstLine}</div>
        {restLine && (
          <div className="text-5xl sm:text-6xl lg:text-7xl text-paper-muted mt-1">
            {restLine}
          </div>
        )}
      </h1>
      <p className="mt-6 font-mono text-sm text-paper-muted tabular-nums">
        <span className="text-paper">{runCount}</span> runs ·{" "}
        <span className="text-paper">{monthCount}</span> this month ·{" "}
        <span className="text-paper">${totalSpent.toFixed(2)}</span> spent
      </p>
    </div>
  );
}
