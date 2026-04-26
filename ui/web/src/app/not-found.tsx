import Link from "next/link";

export default function NotFound() {
  return (
    <main className="min-h-screen flex flex-col items-center justify-center px-8 py-10">
      <p className="font-mono text-xs tracking-[0.3em] uppercase text-paper-muted">
        404
      </p>
      <h1
        className="mt-6 font-display text-6xl sm:text-8xl text-paper text-center"
        style={{ fontVariationSettings: '"SOFT" 40, "WONK" 1, "opsz" 144' }}
      >
        Off Air
      </h1>
      <p className="mt-4 font-display italic text-paper-muted text-center">
        Nothing on this frequency.
      </p>
      <Link
        href="/"
        className="mt-10 font-mono text-sm text-ember border border-ember px-4 py-2 hover:bg-ember hover:text-ink transition-colors"
      >
        return to the board
      </Link>
    </main>
  );
}
