"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import clsx from "clsx";

import { API_BASE } from "@/lib/api";
import { AwaitingBlock } from "@/components/primitives";

const GATE_LABELS: Record<string, string> = {
  script_approval: "script approval",
  thumbnail_approval: "thumbnail approval",
};

export function GatePanel({
  videoId,
  gate,
}: {
  videoId: string;
  gate: string;
}) {
  const router = useRouter();
  const [isPending, startTransition] = useTransition();
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  async function send(decision: "approve" | "reject" | "regenerate") {
    if (sending) return;
    setError(null);
    setSending(true);
    const res = await fetch(
      `${API_BASE}/api/runs/${videoId}/gates/${gate}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision }),
      },
    );
    if (!res.ok && res.status !== 409) {
      const body = await res.json().catch(() => ({}));
      setError(body.detail || `${res.status} ${res.statusText}`);
      setSending(false);
      return;
    }
    // 409 = the gate was already decided (e.g. an earlier click) — just refresh.
    startTransition(() => router.refresh());
  }

  return (
    <AwaitingBlock className="my-6">
      <div className="font-display text-xs tracking-[0.22em] uppercase text-ember">
        Awaiting: {GATE_LABELS[gate] ?? gate}
      </div>
      <p className="font-mono text-xs text-paper-muted mt-2">
        This run is paused until you decide. Review the{" "}
        {gate === "script_approval" ? "script above" : "thumbnails above"} and
        choose.
      </p>
      <div className="mt-4 flex flex-wrap gap-2">
        <ActionButton
          onClick={() => send("approve")}
          disabled={isPending || sending}
          variant="primary"
        >
          approve &amp; continue
        </ActionButton>
        <ActionButton
          onClick={() => send("regenerate")}
          disabled={isPending || sending}
          variant="ghost"
        >
          regenerate
        </ActionButton>
        <ActionButton
          onClick={() => send("reject")}
          disabled={isPending || sending}
          variant="danger"
        >
          reject run
        </ActionButton>
      </div>
      {error && (
        <p className="font-mono text-xs text-crimson mt-3">error: {error}</p>
      )}
    </AwaitingBlock>
  );
}

function ActionButton({
  onClick,
  disabled,
  children,
  variant,
}: {
  onClick: () => void;
  disabled?: boolean;
  children: React.ReactNode;
  variant: "primary" | "ghost" | "danger";
}) {
  const styles =
    variant === "primary"
      ? "bg-ember text-ink border-ember hover:bg-ember-dim"
      : variant === "danger"
        ? "text-crimson border-crimson hover:bg-crimson hover:text-ink"
        : "text-paper-muted border-rule hover:text-ember hover:border-ember";
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={clsx(
        "font-mono text-sm px-3 py-1.5 border uppercase tracking-wider transition-colors",
        styles,
        disabled && "opacity-50 cursor-not-allowed",
      )}
    >
      {children}
    </button>
  );
}
