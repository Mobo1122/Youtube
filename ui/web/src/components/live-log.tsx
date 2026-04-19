"use client";

import { useEffect, useRef, useState } from "react";
import clsx from "clsx";

import { API_BASE } from "@/lib/api";

const MAX_LINES = 5000;

export function LiveLog({ videoId }: { videoId: string }) {
  const [lines, setLines] = useState<string[]>([]);
  const [connected, setConnected] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);
  const pinnedRef = useRef(true);

  useEffect(() => {
    const es = new EventSource(`${API_BASE}/api/runs/${videoId}/logs/stream`);
    es.onopen = () => setConnected(true);
    es.onmessage = (e) => {
      setLines((prev) => {
        const next = [...prev, e.data];
        return next.length > MAX_LINES ? next.slice(next.length - MAX_LINES) : next;
      });
    };
    es.onerror = () => setConnected(false);
    return () => es.close();
  }, [videoId]);

  useEffect(() => {
    if (pinnedRef.current && boxRef.current) {
      boxRef.current.scrollTop = boxRef.current.scrollHeight;
    }
  }, [lines]);

  function onScroll() {
    const el = boxRef.current;
    if (!el) return;
    pinnedRef.current = el.scrollTop + el.clientHeight >= el.scrollHeight - 10;
  }

  return (
    <div className="hairline-t hairline-b bg-ink-raised">
      <div className="flex items-baseline justify-between px-4 py-2 border-b border-rule">
        <span className="font-display text-xs tracking-[0.22em] uppercase text-paper-muted">
          Live Log
        </span>
        <span className="font-mono text-xs text-paper-muted">
          {connected ? (
            <span className="text-moss">● connected</span>
          ) : (
            <span className="text-crimson">● disconnected</span>
          )}{" "}
          · {lines.length} lines
        </span>
      </div>
      <div
        ref={boxRef}
        onScroll={onScroll}
        className="font-mono text-[11px] leading-[1.5] max-h-96 overflow-auto px-4 py-2 tabular-nums"
      >
        {lines.length === 0 ? (
          <div className="text-paper-muted italic font-body">awaiting log output…</div>
        ) : (
          lines.map((l, i) => <LogLine key={i} raw={l} />)
        )}
      </div>
    </div>
  );
}

function LogLine({ raw }: { raw: string }) {
  const color =
    /\bERROR\b/i.test(raw) ? "text-crimson" :
    /\bWARN(ING)?\b/i.test(raw) ? "text-ember" :
    /\bINFO\b/i.test(raw) ? "text-paper" :
    "text-paper-muted";
  return <div className={clsx("whitespace-pre-wrap", color)}>{raw}</div>;
}
