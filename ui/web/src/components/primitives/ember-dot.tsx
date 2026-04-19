import clsx from "clsx";

export function EmberDot({ pulsing = false, className = "" }: {
  pulsing?: boolean;
  className?: string;
}) {
  return (
    <span
      aria-hidden
      className={clsx(
        "inline-block w-2 h-2 rounded-full bg-ember align-middle",
        pulsing && "ember-pulse",
        className,
      )}
    />
  );
}
