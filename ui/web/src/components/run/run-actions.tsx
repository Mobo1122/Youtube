"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";

import { API_BASE } from "@/lib/api";

export function RunActions({
  videoId,
  status,
}: {
  videoId: string;
  status: string;
}) {
  const router = useRouter();
  const [isPending, startTransition] = useTransition();
  const [error, setError] = useState<string | null>(null);

  const canCancel = ["running", "paused", "queued"].includes(status);
  const canRetry = status === "failed";
  if (!canCancel && !canRetry) return null;

  async function act(endpoint: string) {
    setError(null);
    const res = await fetch(`${API_BASE}/api/runs/${videoId}/${endpoint}`, {
      method: "POST",
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      setError(body.detail || `${res.status} ${res.statusText}`);
      return;
    }
    startTransition(() => router.refresh());
  }

  return (
    <div className="flex flex-wrap gap-2 items-center">
      {canCancel && (
        <button
          onClick={() => act("cancel")}
          disabled={isPending}
          className="font-mono text-xs text-crimson border border-crimson uppercase tracking-wider px-3 py-1 hover:bg-crimson hover:text-ink transition-colors disabled:opacity-50"
        >
          cancel run
        </button>
      )}
      {canRetry && (
        <button
          onClick={() => act("retry")}
          disabled={isPending}
          className="font-mono text-xs text-ember border border-ember uppercase tracking-wider px-3 py-1 hover:bg-ember hover:text-ink transition-colors disabled:opacity-50"
        >
          retry from failed stage
        </button>
      )}
      {error && (
        <span className="font-mono text-xs text-crimson ml-2">{error}</span>
      )}
    </div>
  );
}
