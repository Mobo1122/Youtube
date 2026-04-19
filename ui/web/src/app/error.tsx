"use client";

import { useEffect } from "react";
import Link from "next/link";

export default function Error({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <main className="min-h-screen flex flex-col items-center justify-center px-8 py-10">
      <div className="max-w-2xl w-full border-l-2 border-crimson pl-6 py-4 bg-ink-raised">
        <p className="font-display text-xs tracking-[0.22em] uppercase text-crimson">
          Transmission Failure
        </p>
        <p className="mt-3 font-display text-2xl text-paper">Something went wrong.</p>
        {error.message && (
          <pre className="mt-4 font-mono text-xs text-paper-muted whitespace-pre-wrap overflow-auto max-h-48">
            {error.message}
          </pre>
        )}
        {error.digest && (
          <p className="mt-4 font-mono text-[10px] text-paper-muted opacity-50">
            digest: {error.digest}
          </p>
        )}
      </div>
      <div className="mt-8 flex gap-4">
        <button
          onClick={reset}
          className="font-mono text-sm text-paper border border-rule px-4 py-2 hover:border-ember hover:text-ember transition-colors"
        >
          retry
        </button>
        <Link
          href="/"
          className="font-mono text-sm text-paper-muted hover:text-ember transition-colors px-4 py-2"
        >
          return to the board
        </Link>
      </div>
    </main>
  );
}
