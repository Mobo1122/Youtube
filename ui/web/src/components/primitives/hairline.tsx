import clsx from "clsx";

export function Hairline({
  orientation = "h",
  className = "",
}: {
  orientation?: "h" | "v";
  className?: string;
}) {
  if (orientation === "h") {
    return <hr className={clsx("border-0 border-t border-rule", className)} />;
  }
  return (
    <span
      aria-hidden
      className={clsx("inline-block border-0 border-l border-rule h-full", className)}
    />
  );
}
