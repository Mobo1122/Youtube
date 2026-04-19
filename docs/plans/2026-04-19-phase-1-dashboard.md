# Phase 1 — Read-Only Dashboard Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Ship a production-grade, aesthetic-forward web dashboard that surfaces every pipeline run, stage, cost, and log entry in real time — read-only, no control actions yet.

**Architecture:** Next.js 15 (app router, TypeScript strict) at `ui/web/`, served on port 3000, talking to the existing FastAPI on port 8000. Server components for the data-fetching shell, client components for live log tailing (SSE) and interactive bits. OpenAPI types auto-generated from FastAPI for end-to-end type safety.

**Aesthetic:** "Midnight Control — After-Hours Newsroom." Warm-dark palette (`#0a0908` ink, `#ede4d1` paper, `#d97b2a` ember accent). Fraunces display, Geist UI, JetBrains Mono for data. No shadcn-default cards, no rounded corners >2px, no drop shadows except the "on-air" ember glow.

**Working directory:** `/Users/mobo/Youtube/.worktrees/pipeline-ui` (branch `feat/pipeline-ui`).

**Baseline:** 216 tests passing.

**Done when:**
1. `cd ui/web && pnpm dev` serves dashboard at http://localhost:3000
2. `/` shows Tonight's Board with live ON-AIR block, AWAITING YOU, scheduled upcoming runs, and month rollup
3. `/run/[video_id]` shows three-column detail with live log tail streaming via SSE
4. `/channel/[slug]` shows per-channel history and metrics
5. All API routes consumed with generated TypeScript types
6. Empty states + loading skeletons + error boundaries match the aesthetic
7. Full Python suite still ≥ 216 passing

---

## Ground Rules

- Commit after every task. Prefix: `feat(p1):`, `style(p1):`, `fix(p1):`, `chore(p1):`.
- Frontend tasks: visual verification, not TDD. Run dev server, hit endpoints, confirm look.
- Backend-additions tasks (T1–T3): TDD same as Phase 0.
- Type safety: every component takes typed props; no `any`.
- Aesthetic discipline: no emoji in UI, no lucide at default weight (use `strokeWidth={1.25}`), no rounded corners > `2px`, no drop shadows except ember glow.

---

## Task 1 — SSE log stream endpoint

**Files:**
- Modify: `src/ui_api/main.py` (add SSE endpoint)
- Create: `tests/ui_api/test_logs.py`

**Backend:** `GET /api/runs/{video_id}/logs/stream` — tails `studio/logs/{channel}/{video_id}.log` and pushes each new line as an SSE event. Also returns the last ~500 lines immediately on connect so viewers see recent context, then streams new lines.

**Implementation sketch:**

```python
from sse_starlette.sse import EventSourceResponse
import asyncio

@app.get("/api/runs/{video_id}/logs")
def get_logs(video_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Return raw log contents (non-streaming) for completed runs."""
    run = RunRepo(conn).get(video_id)
    if run is None:
        raise HTTPException(404, "run not found")
    log_path = _log_path_for(run)
    return {"lines": log_path.read_text().splitlines() if log_path.exists() else []}


@app.get("/api/runs/{video_id}/logs/stream")
async def stream_logs(video_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    run = RunRepo(conn).get(video_id)
    if run is None:
        raise HTTPException(404, "run not found")
    log_path = _log_path_for(run)

    async def event_gen():
        # Replay last N lines
        if log_path.exists():
            lines = log_path.read_text().splitlines()[-500:]
            for line in lines:
                yield {"data": line}
        # Tail new lines
        position = log_path.stat().st_size if log_path.exists() else 0
        while True:
            if log_path.exists() and log_path.stat().st_size > position:
                with log_path.open() as f:
                    f.seek(position)
                    for line in f:
                        yield {"data": line.rstrip("\n")}
                    position = f.tell()
            await asyncio.sleep(0.5)

    return EventSourceResponse(event_gen())


def _log_path_for(run) -> Path:
    from src.studio._paths import LOGS_DIR
    return LOGS_DIR / run.channel / f"{run.video_id}.log"
```

**Tests** — two (non-streaming endpoint + 404):

```python
# tests/ui_api/test_logs.py
from __future__ import annotations
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from src.studio import db as studio_db
from src.studio.recorder import StateRecorder
from src.ui_api.main import app
from src.ui_api import deps


@pytest.fixture
def client_with_log(tmp_path, monkeypatch):
    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="reddit_sleep", topic="t",
                    output_dir=str(tmp_path / "output" / "v1"))
    rec.close()
    # Write fake log
    log_dir = tmp_path / "logs" / "reddit_sleep"
    log_dir.mkdir(parents=True)
    (log_dir / "v1.log").write_text("line 1\nline 2\nline 3\n")
    monkeypatch.setattr("src.studio._paths.LOGS_DIR", tmp_path / "logs")
    def override():
        c = studio_db.connect(dbp)
        try: yield c
        finally: c.close()
    app.dependency_overrides[deps.get_conn] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_logs_endpoint_returns_lines(client_with_log):
    r = client_with_log.get("/api/runs/v1/logs")
    assert r.status_code == 200
    assert r.json()["lines"] == ["line 1", "line 2", "line 3"]


def test_logs_404_for_missing_run(client_with_log):
    assert client_with_log.get("/api/runs/nope/logs").status_code == 404
```

Run: `.venv/bin/python -m pytest tests/ui_api/test_logs.py -v` → 2 pass. Full suite: 218.
Commit: `feat(p1): SSE log stream + static log fetch endpoints`.

---

## Task 2 — Artifact streaming with Range support

**Files:**
- Modify: `src/ui_api/main.py`
- Create: `tests/ui_api/test_artifacts.py`

`GET /api/runs/{video_id}/artifacts/{path:path}` — streams files from the run's `output_dir`, supports HTTP Range (essential for browser `<audio>`/`<video>` scrubbing).

Use `fastapi.responses.FileResponse` which handles Range natively. Only allow paths within the run's `output_dir` (prevent directory traversal).

```python
from fastapi.responses import FileResponse

@app.get("/api/runs/{video_id}/artifacts/{path:path}")
def get_artifact(
    video_id: str, path: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    run = RunRepo(conn).get(video_id)
    if run is None:
        raise HTTPException(404, "run not found")
    base = _P(run.output_dir).resolve()
    target = (base / path).resolve()
    # Path traversal guard
    if not str(target).startswith(str(base) + "/") and target != base:
        raise HTTPException(400, "invalid path")
    if not target.is_file():
        raise HTTPException(404, "artifact not found")
    return FileResponse(target)
```

Tests (3): happy path, path traversal rejected, 404 on missing run.
Full suite: 221. Commit: `feat(p1): artifact streaming with Range + traversal guard`.

---

## Task 3 — Dashboard aggregate endpoint

`GET /api/dashboard` — one call that returns everything the home page needs: list of channels with their current run + next scheduled upload + month rollup. Keeps the home page to a single request.

Response shape:
```json
{
  "month_rollup": {
    "runs_completed": 42, "total_cost_usd": 487.22,
    "videos_published": 40, "month": "2026-04"
  },
  "channels": [
    {
      "name": "reddit_sleep",
      "display_name": "Midnight Redditor",
      "current_run": { "video_id": "...", "status": "running", ... } | null,
      "awaiting_gate": { "video_id": "...", "gate": "script_approval", "topic": "..." } | null
    }, ...
  ]
}
```

Implementation: compose existing queries. Tests (2): happy path with seeded data + empty state (no runs yet).
Full suite: 223. Commit: `feat(p1): dashboard aggregate endpoint`.

---

## Task 4 — OpenAPI export + Next.js type-gen script

**Files:**
- Create: `scripts/export_openapi.py`

Small helper:
```python
"""Dump the FastAPI OpenAPI spec for Next.js type generation."""
import json
from pathlib import Path
from src.ui_api.main import app

out = Path(__file__).resolve().parents[1] / "ui" / "web" / "openapi.json"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(app.openapi(), indent=2))
print(f"OpenAPI spec → {out}")

if __name__ == "__main__":
    pass  # runs on import above
```

Run: `.venv/bin/python scripts/export_openapi.py` — creates `ui/web/openapi.json`.
Commit: `chore(p1): openapi export helper for Next.js types`.

---

## Task 5 — Next.js 15 scaffold

**Files:**
- Create: `ui/web/` (via `create-next-app`)
- Create: `ui/web/.gitignore` addition for `node_modules/`
- Modify: `.gitignore` (repo root) to include `ui/web/node_modules/`, `ui/web/.next/`

```bash
mkdir -p ui
cd ui
pnpm create next-app@15 web \
  --typescript --tailwind --app \
  --src-dir --import-alias "@/*" \
  --no-eslint \
  --use-pnpm
cd web
pnpm add clsx tailwind-variants lucide-react openapi-fetch openapi-typescript
pnpm add -D @types/node
# Tailwind v4 setup (create-next-app gives us v4+ already with `pnpm create next-app@15`)
```

Remove the stock `src/app/page.tsx`, `src/app/layout.tsx` defaults — we'll replace with our own.

Verify `pnpm dev` serves 200 on http://localhost:3000 (stock page fine for now).
Commit: `chore(p1): scaffold Next.js 15 + TS + Tailwind in ui/web`.

---

## Task 6 — Fonts + base layout

**Files:**
- `ui/web/src/app/layout.tsx` (replace)
- `ui/web/src/lib/fonts.ts`

```tsx
// src/lib/fonts.ts
import { Fraunces, Geist, JetBrains_Mono } from "next/font/google";

export const fraunces = Fraunces({
  subsets: ["latin"],
  variable: "--font-display",
  axes: ["SOFT", "WONK", "opsz"],
  display: "swap",
});

export const geist = Geist({
  subsets: ["latin"],
  variable: "--font-body",
  display: "swap",
});

export const jbmono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
  display: "swap",
});
```

```tsx
// src/app/layout.tsx
import type { Metadata } from "next";
import { fraunces, geist, jbmono } from "@/lib/fonts";
import "./globals.css";

export const metadata: Metadata = {
  title: "Midnight Control",
  description: "Pipeline console for the Midnight channels.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${fraunces.variable} ${geist.variable} ${jbmono.variable}`}>
      <body className="min-h-screen bg-ink text-paper font-body antialiased">
        <GrainOverlay />
        {children}
      </body>
    </html>
  );
}

function GrainOverlay() {
  return (
    <div
      aria-hidden
      className="fixed inset-0 pointer-events-none z-50 opacity-[0.035] mix-blend-overlay"
      style={{
        backgroundImage: `url("data:image/svg+xml;utf8,${encodeURIComponent(`
<svg xmlns='http://www.w3.org/2000/svg' width='200' height='200'>
  <filter id='n'><feTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='2' stitchTiles='stitch'/></filter>
  <rect width='100%' height='100%' filter='url(#n)'/>
</svg>`)}")`,
      }}
    />
  );
}
```

Commit: `feat(p1): Fraunces/Geist/JetBrains Mono fonts + grain overlay`.

---

## Task 7 — Palette + base styles

**Files:**
- Modify: `ui/web/src/app/globals.css`

Tailwind v4 uses `@theme` directive for tokens. Replace stock globals.css:

```css
@import "tailwindcss";

@theme {
  /* Palette — warm-dark Midnight Control */
  --color-ink: #0a0908;
  --color-ink-raised: #141210;
  --color-rule: #2a241d;
  --color-paper: #ede4d1;
  --color-paper-muted: #8a8070;
  --color-ember: #d97b2a;
  --color-ember-dim: #7a4418;
  --color-crimson: #a02c3a;
  --color-moss: #5c6e52;

  /* Typography */
  --font-display: var(--font-display);
  --font-body: var(--font-body);
  --font-mono: var(--font-mono);

  /* Radius — enforce square design. Only `sm` (2px) is allowed on inputs. */
  --radius-sm: 2px;
  --radius-md: 0;
  --radius-lg: 0;
  --radius-xl: 0;
  --radius-2xl: 0;
  --radius-3xl: 0;
  --radius-full: 9999px; /* for circular ember dots only */
}

@layer base {
  html, body { background: var(--color-ink); color: var(--color-paper); }

  /* Fraunces display heading default */
  h1, h2, h3 {
    font-family: var(--font-display);
    font-variation-settings: "SOFT" 30, "WONK" 1, "opsz" 60;
    font-weight: 400;
    letter-spacing: -0.01em;
  }

  /* JetBrains Mono for <code>, <time>, <.mono> */
  code, time, .mono { font-family: var(--font-mono); font-feature-settings: normal; }

  /* Ember pulse for active runs */
  .ember-pulse {
    box-shadow: 0 0 0 0 rgba(217, 123, 42, 0.8);
    animation: ember 3s ease-in-out infinite;
  }
  @keyframes ember {
    0%, 100% { box-shadow: 0 0 0 0 rgba(217, 123, 42, 0.6); }
    50%      { box-shadow: 0 0 0 6px rgba(217, 123, 42, 0); }
  }

  /* Hairline utility */
  .hairline { border-color: var(--color-rule); border-width: 1px; }
  .hairline-t { border-top: 1px solid var(--color-rule); }
  .hairline-b { border-bottom: 1px solid var(--color-rule); }
}
```

Commit: `style(p1): Midnight Control palette, typography, grain, hairlines`.

---

## Task 8 — API client + generated types

**Files:**
- Create: `ui/web/src/lib/api.ts`
- Create: `ui/web/package.json` script `typegen`
- Generate: `ui/web/src/lib/api-types.ts`

```json
// package.json scripts add:
"typegen": "openapi-typescript ../../../ui/web/openapi.json -o src/lib/api-types.ts"
```

(Path assumes you run `pnpm typegen` from `ui/web/`; adjust if `openapi.json` path differs.)

Run from repo root: `.venv/bin/python scripts/export_openapi.py && cd ui/web && pnpm typegen`.

```ts
// src/lib/api.ts
import createClient from "openapi-fetch";
import type { paths } from "./api-types";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export const api = createClient<paths>({ baseUrl: API_BASE });

export type Run = paths["/api/runs/{video_id}"]["get"]["responses"]["200"]["content"]["application/json"];
export type RunSummary = paths["/api/runs"]["get"]["responses"]["200"]["content"]["application/json"][number];
export type Channel = paths["/api/channels"]["get"]["responses"]["200"]["content"]["application/json"][number];
```

Commit: `feat(p1): typed API client via openapi-fetch + typegen`.

---

## Task 9 — Shared primitive components

**Files:**
- Create: `ui/web/src/components/primitives/`
  - `ember-dot.tsx`
  - `hairline.tsx`
  - `mono-timestamp.tsx`
  - `cost-line.tsx`
  - `stage-bar.tsx`
  - `section-heading.tsx`
  - `awaiting-block.tsx`

Each is small, composable, type-safe. Examples:

```tsx
// ember-dot.tsx
export function EmberDot({ pulsing = false }: { pulsing?: boolean }) {
  return (
    <span
      aria-hidden
      className={`inline-block w-2 h-2 rounded-full bg-ember ${pulsing ? "ember-pulse" : ""}`}
    />
  );
}
```

```tsx
// hairline.tsx
export function Hairline({ orientation = "h", className = "" }: { orientation?: "h" | "v"; className?: string }) {
  return orientation === "h"
    ? <hr className={`border-0 border-t border-rule ${className}`} />
    : <span className={`inline-block border-0 border-l border-rule h-full ${className}`} />;
}
```

```tsx
// mono-timestamp.tsx
export function MonoTimestamp({ unix, format = "time" }: { unix: number; format?: "time" | "datetime" | "relative" }) {
  const d = new Date(unix * 1000);
  const formatted = format === "time"
    ? d.toLocaleTimeString("en-US", { hour12: false })
    : format === "datetime"
      ? d.toLocaleString("en-US", { hour12: false })
      : relative(d);
  return <time className="font-mono text-paper-muted text-sm tabular-nums" dateTime={d.toISOString()}>{formatted}</time>;
}
function relative(d: Date): string {
  const s = (Date.now() - d.getTime()) / 1000;
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s/60)}m ago`;
  if (s < 86400) return `${Math.floor(s/3600)}h ago`;
  return `${Math.floor(s/86400)}d ago`;
}
```

```tsx
// stage-bar.tsx
export function StageBar({ progress, status }: { progress: number; status: string }) {
  // VU-meter style: thin, square-ended, 20 segments
  const color = status === "failed" ? "bg-crimson" : status === "completed" ? "bg-moss" : "bg-ember";
  const segments = 20;
  const filled = Math.round(progress * segments);
  return (
    <div className="flex gap-0.5 h-[2px]" aria-label={`${Math.round(progress * 100)} percent`}>
      {Array.from({ length: segments }).map((_, i) => (
        <span key={i} className={`flex-1 ${i < filled ? color : "bg-rule"}`} />
      ))}
    </div>
  );
}
```

```tsx
// section-heading.tsx
export function SectionHeading({ children, accent = false }: { children: React.ReactNode; accent?: boolean }) {
  return (
    <h2 className={`font-display text-xs tracking-[0.2em] uppercase ${accent ? "text-ember" : "text-paper-muted"}`}>
      {children}
    </h2>
  );
}
```

```tsx
// cost-line.tsx
export function CostLine({ label, amount }: { label: string; amount: number }) {
  return (
    <div className="flex justify-between font-mono text-sm tabular-nums">
      <span className="text-paper-muted">{label}</span>
      <span>${amount.toFixed(2)}</span>
    </div>
  );
}
```

```tsx
// awaiting-block.tsx — the ember-bordered banner for script/thumbnail gates
export function AwaitingBlock({ children }: { children: React.ReactNode }) {
  return (
    <div className="border-l-2 border-ember pl-4 py-2 bg-ink-raised">
      {children}
    </div>
  );
}
```

Commit: `feat(p1): shared UI primitives (ember dot, stage bar, timestamp, hairline, cost line, awaiting block, section heading)`.

---

## Task 10 — Tonight's Board (home page)

**File:** `ui/web/src/app/page.tsx`

Server component. Fetches `/api/dashboard`. Layout:

1. Header row: `MIDNIGHT · CONTROL` (Fraunces 28px uppercase) + absolute-right mono clock
2. **ON AIR** section (ember dot + pulse) — list of channels with `current_run`
3. **AWAITING YOU ( N )** — ember-highlighted list of channels with `awaiting_gate`
4. **SCHEDULED · NEXT 72H** — small tiles per channel with next upload
5. **THIS MONTH** — big mono stats row (published count, spend, views, CTR)

Use `SectionHeading`, `EmberDot`, `StageBar`, `AwaitingBlock`. Hairlines between sections.

Empty state when no channels configured: Fraunces italic "No channels configured yet." centered in paper-muted.

Commit: `feat(p1): Tonight's Board page with sections for on-air, awaiting, scheduled, rollup`.

---

## Task 11 — Run Detail page

**File:** `ui/web/src/app/run/[video_id]/page.tsx`

Server component. Three-column editorial layout:

- **Left (68%)**: masthead (Fraunces ep.NNN + topic as title, mono video_id + mono timestamps), then rendered script if present, artifacts inline
- **Right (32%)**: STAGES section with `StageBar` per stage + status text + mono durations, then COSTS THIS RUN (provider rows), then ARTIFACTS (download links)
- **Bottom strip**: `<LiveLog videoId={id} />` — client component, see next task

Responsive: stack columns below `lg:` breakpoint (at least it shouldn't break on narrower viewports).

Commit: `feat(p1): three-column run detail page with stages, costs, artifacts, live log`.

---

## Task 12 — Live Log component (SSE client)

**File:** `ui/web/src/components/live-log.tsx`

`"use client"` component. Uses `EventSource` to connect to `/api/runs/{video_id}/logs/stream`. Renders lines in a monospace, virtualized list (for now skip virtualization — use max-height + overflow-auto, good enough for ≤5k lines).

Features:
- Auto-scroll pin at bottom when user hasn't scrolled up (common IRC/terminal pattern)
- Timestamp column (parse from log line if structured JSON, else leave blank)
- Color rules: lines containing "ERROR" in crimson, "WARN" in ember, others paper-muted

```tsx
"use client";
import { useEffect, useRef, useState } from "react";

export function LiveLog({ videoId, apiBase }: { videoId: string; apiBase: string }) {
  const [lines, setLines] = useState<string[]>([]);
  const boxRef = useRef<HTMLDivElement>(null);
  const pinnedRef = useRef(true);

  useEffect(() => {
    const es = new EventSource(`${apiBase}/api/runs/${videoId}/logs/stream`);
    es.onmessage = (e) => setLines((prev) => [...prev.slice(-4999), e.data]);
    es.onerror = () => { /* transient; browser will auto-retry */ };
    return () => es.close();
  }, [videoId, apiBase]);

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
    <div
      ref={boxRef}
      onScroll={onScroll}
      className="font-mono text-xs leading-[1.45] max-h-96 overflow-auto hairline-t hairline-b bg-ink-raised px-4 py-2"
    >
      {lines.map((l, i) => <LogLine key={i} raw={l} />)}
    </div>
  );
}

function LogLine({ raw }: { raw: string }) {
  const color =
    /\bERROR\b/.test(raw) ? "text-crimson" :
    /\bWARN\b/.test(raw) ? "text-ember" :
    "text-paper-muted";
  return <div className={`whitespace-pre-wrap ${color}`}>{raw}</div>;
}
```

Commit: `feat(p1): LiveLog SSE component with auto-scroll pinning + level colors`.

---

## Task 13 — Channel Detail page

**File:** `ui/web/src/app/channel/[slug]/page.tsx`

Server component. Fetches `/api/runs?channel=<slug>` + `/api/channels`.

Layout:
- Masthead: Fraunces 72px display name ("Midnight Redditor"), small mono channel slug + count line ("147 runs · 42 this month")
- Run history table: mono columns for date, topic (sans), status badge, cost, runtime
- Hover state: subtle ember underline on topic

Commit: `feat(p1): channel detail page with masthead + run history table`.

---

## Task 14 — Polish pass

**Files:**
- `ui/web/src/app/not-found.tsx` (404 page)
- `ui/web/src/app/error.tsx` (error boundary)
- `ui/web/src/components/empty.tsx` (reusable empty-state)
- `ui/web/src/components/skeleton.tsx` (loading shimmer)

Empty states must match aesthetic: small italic Fraunces quote, paper-muted, centered.
Error page: hairline crimson border, mono stack trace in `<pre>`, no modal/toast.
404: "No such page." Fraunces 48px centered, `<Link>` back to / in mono.

Smoke test: run FastAPI + backfill some fake data + Next.js dev, hit every page, confirm no console errors, confirm aesthetic holds across all pages.

Commit: `feat(p1): empty states, error boundary, 404, loading skeletons`.

---

## Done-check

After Task 14:

1. `.venv/bin/python -m pytest` → ≥ 218 passed
2. `.venv/bin/uvicorn src.ui_api.main:app --port 8000 &` + `cd ui/web && pnpm dev` — both servers run
3. Open `http://localhost:3000/`:
   - Dashboard loads, fonts load, grain overlay visible, warm-dark palette correct
   - All four sections render (ON AIR / AWAITING / SCHEDULED / MONTH)
   - No console errors
4. Click through to a run detail: three-column layout, live log streams
5. Click through to a channel: masthead + history table
6. Refresh each page: no FOUC on fonts, SSR works
7. Phase 1 complete — ready for Phase 2 (action plumbing).

---

## Rollback procedure

```bash
git reset --hard d07983d   # pre-Phase-1 commit
rm -rf ui/                 # drop all Next.js code
```
