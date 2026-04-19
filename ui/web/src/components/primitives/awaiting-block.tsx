import clsx from "clsx";

export function AwaitingBlock({
  children,
  className = "",
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      className={clsx(
        "border-l-2 border-ember pl-4 py-3 bg-ink-raised",
        className,
      )}
    >
      {children}
    </div>
  );
}
