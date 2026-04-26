import clsx from "clsx";

export function SectionHeading({
  children,
  accent = false,
  className = "",
  count,
}: {
  children: React.ReactNode;
  accent?: boolean;
  className?: string;
  count?: number;
}) {
  return (
    <h2
      className={clsx(
        "font-display text-xs tracking-[0.22em] uppercase",
        accent ? "text-ember" : "text-paper-muted",
        className,
      )}
      style={{ fontVariationSettings: '"SOFT" 0, "WONK" 0, "opsz" 14' }}
    >
      {children}
      {count !== undefined && (
        <span className="ml-2 font-mono opacity-60 normal-case tracking-normal">
          ( {count} )
        </span>
      )}
    </h2>
  );
}
