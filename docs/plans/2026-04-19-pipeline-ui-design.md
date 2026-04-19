# Midnight Control — Pipeline UI Design

**Date:** 2026-04-19
**Status:** Design approved, ready for phased implementation
**Author:** mobo + Claude (brainstorming session)

## Summary

A production-grade web UI for the faceless YouTube video pipeline. Replaces
Slack-only visibility with a full observability + control plane for all 7
"Midnight" channels. Runs alongside the existing pipeline on the same
DigitalOcean droplet, reachable only over Tailscale.

## Scope (v1)

Features included in v1:

1. Dashboard — 7 channel cards, next scheduled upload, current run status
2. Run detail page — stages, progress, logs, artifacts (script, audio, thumbs, video)
3. History — past runs per channel, success/failure
4. Live log tail via SSE
5. Calendar view, read-only
6. Retry failed stage / cancel running pipeline
7. Manually trigger new run
8. Script approval gate — pause before audio cost is spent
9. Thumbnail approval gate — pause before upload
13. Cost tracking — ElevenLabs / Anthropic / FAL per run + monthly per channel
14. YouTube metrics — views / CTR / retention per video, pulled daily

Deferred to v2: drag-drop rescheduling, edit channel configs from UI,
regenerate individual assets, topic backlog inbox, quality agent view,
notification settings.

## Access & Auth

Tailscale-only. The UI binds to the tailnet IP (100.x.x.x) and is
unreachable from the public internet. Caddy serves HTTPS with a
tailnet-scoped cert (no Let's Encrypt). No login screen, no passwords.

## Tech Stack

- **Backend:** FastAPI (async, reuses Pydantic models from `src/models.py`)
- **Frontend:** Next.js 15 (app router, TypeScript strict, server components)
- **UI library:** shadcn/ui + custom Midnight Control theme
- **Real-time:** SSE for live log tail + progress events; HTTP polling (2–5s) for state
- **DB:** SQLite in WAL mode (`studio/state.db`) — secondary index over filesystem artifacts
- **Queue:** filesystem drop directory (`studio/actions/`) with atomic rename — no broker
- **Reverse proxy:** Caddy 2, `network_mode: host`, binds to tailnet IP

## Architecture

Two new services added to `docker-compose.yml` alongside the existing
`yt-studio` container:

- **`yt-ui-api`** — FastAPI, reads pipeline state + logs, writes actions
- **`yt-ui-web`** — Next.js 15 SSR
- **`caddy`** — HTTPS + tailnet binding

The pipeline writes primarily to JSON files and logs (unchanged). A new
`StateRecorder` helper hooks into `pipeline.py` at ~8 callsites and maintains
SQLite as a queryable index. If SQLite corrupts, we regenerate from files
via a backfill script.

Actions from the UI are written as JSON files to `studio/actions/` using
atomic `rename()`. Two consumers read from there:

1. **`studio/action_watcher.py`** (new daemon) — handles `trigger_run` and
   `retry_stage` by spawning pipeline subprocesses.
2. **Pipeline process inline polling** — while running, the pipeline
   process polls the DB for `cancel` / gate decisions targeting its own
   `video_id`. Cooperative only; no SIGTERM.

## Data Model

SQLite schema in `studio/state.db`:

- `runs` — one row per pipeline invocation (video_id PK, channel, topic, status, timestamps, failure info, total cost, youtube_video_id)
- `stages` — one row per (run, stage) (status, timestamps, progress 0-1, message)
- `costs` — per-API-call ledger (provider, units, unit_type, cost_usd)
- `yt_metrics_daily` — daily YouTube Analytics snapshot per published video
- `gate_decisions` — approve/reject/regenerate decisions with notes
- `actions` — audit trail of UI-issued actions (type, payload, result)

All migrations are **additive-only** — new columns nullable with defaults,
new tables standalone. No destructive migrations ever.

## API Surface (~12 endpoints)

```
GET    /api/channels                    list channels + next sched + current status
GET    /api/runs                        history + active, filterable
GET    /api/runs/{id}                   full detail
GET    /api/runs/{id}/logs              raw log file
GET    /api/runs/{id}/logs/stream       SSE stream (tail -f style)
GET    /api/runs/{id}/artifacts/{type}  stream artifact file (Range support)
GET    /api/calendar                    scheduled uploads
GET    /api/metrics/youtube             aggregated views/CTR/retention
GET    /api/costs/summary               per-channel cost rollup
POST   /api/runs                        trigger new run
POST   /api/runs/{id}/cancel            cooperative cancel
POST   /api/runs/{id}/retry             retry from failed stage
POST   /api/runs/{id}/gates/{gate}      approve | reject | regenerate
```

All `POST` endpoints return `202 Accepted` with an `action_id`. Clients
optimistically update UI, then revalidate via polling.

## Control-Plane Safety

- **Cooperative cancel only** — pipeline checks cancel flag between
  chunks; worst-case latency ~15s. No SIGTERM. Avoids leaving half-uploaded
  FAL images, unclosed ElevenLabs streams, or partial files.
- **Idempotent handlers** — every action handler re-reads DB state and
  no-ops if already applied.
- **Per-channel lock** — existing `studio/lockfile.py` enforces one active
  run per channel. `trigger_run` returns 409 if locked.
- **Heartbeat & reconcile** — pipeline writes `heartbeat_at` every 10s.
  Watcher marks runs `failed` if heartbeat stale > 60s.
- **Gates pause the whole pipeline process**, not exit-and-resume. This
  keeps implementation simple; cost of idle pause is near-zero CPU.
- **No delete / no edit-config** in v1. Channel YAMLs flow through git
  commits only.

## Aesthetic Direction

**"Midnight Control — After-Hours Newsroom"**

The brand is Midnight. These channels run at 2am. The UI should feel like
a late-night broadcast engineer's console at a small editorial newsroom —
not a SaaS dashboard.

**Palette** (warm-dark, not cool-dark):

```css
--ink:          #0a0908;   /* warm off-black — the night */
--ink-raised:   #141210;   /* card surface */
--rule:         #2a241d;   /* hairline rules */
--paper:        #ede4d1;   /* warm cream — primary text */
--paper-muted:  #8a8070;   /* faded paper — secondary */
--ember:        #d97b2a;   /* amber glow — active, on-air */
--ember-dim:    #7a4418;
--crimson:      #a02c3a;   /* failure */
--moss:         #5c6e52;   /* completed */
--grain-opacity: 0.035;    /* SVG noise overlay */
```

**Typography** (Google Fonts via `next/font`):

- **Display / headings:** Fraunces — variable serif, opsz + SOFT + WONK axes
- **UI body:** Geist Sans
- **Data / timestamps / IDs / logs:** JetBrains Mono (ligatures off)

**Non-negotiables:**

- No emoji icons. `lucide-react` at 14px, `stroke-width: 1.25`.
- No rounded corners > 2px. Square by default.
- No drop shadows except the ember glow on active runs.
- Depth conveyed by hairlines and typographic weight.
- Active runs pulse a soft ember shadow (3s ease) like an "ON AIR" lamp.
- Failures get a single `--crimson` hairline underline — no icons, no modals.

## Pages (v1)

```
/                        Tonight's Board — overview
/channel/[slug]          Channel detail + run history
/run/[video_id]          Run detail (stages / logs / artifacts / gates)
/gates                   Unified approval inbox
/calendar                Read-only 4-week schedule grid
/costs                   Cost ledger + monthly rollup
/metrics                 YouTube performance
```

**Key UX decisions:**

- **AWAITING YOU** block sits *above* active runs on the dashboard — the
  highest-value real estate goes to decisions the human needs to make.
- **Costs appear next to runs**, not in a separate billing tab — you feel
  every dollar in real time, so bad runs die faster.
- **Three-column layout on run detail** — script/artifacts (dominant) +
  stages/costs (sidebar) + live log (bottom strip).

## Deployment

Single DigitalOcean droplet (existing). Updated `docker-compose.yml` adds
`yt-ui-api`, `yt-ui-web`, and `caddy` services. Caddy with
`network_mode: host` binds to the tailscale IP.

```
┌─ DigitalOcean droplet (206.189.126.237) ───────────────────────────┐
│  yt-studio (existing) ─── shared /data ───  yt-ui-api (new)        │
│  writes state.db, logs,                     reads state.db, logs,  │
│  artifacts, heartbeat                       writes actions/        │
│                                                                    │
│                                             yt-ui-web (new)        │
│                                             Next.js 15             │
│                                                                    │
│                                             caddy (new)            │
│                                             binds tailnet IP :443  │
└─────────────────────────────────────────────────────────────────── ┘
       ▲ tailnet — reachable only from mobo's devices
```

Deploy flow extends existing `deploy/sync-to-vps.sh`:

```bash
./deploy/sync-to-vps.sh
docker compose build yt-ui-api yt-ui-web
docker compose up -d
```

Zero-downtime not required (single operator). Images tagged with git SHA
for rollback. Schema migrations additive-only, run manually via explicit
command, never on container start.

## Backups & Ops

- `studio/state.db` — nightly `.backup` to `/backups/state-YYYY-MM-DD.db`, 14 days retained
- `output/` — not backed up; artifacts are reproducible
- Log rotation — per-run pipeline logs are finite; container logs use Docker `json-file` with `max-size: 10m, max-file: 3`
- No Sentry / Prometheus / Grafana — single-operator, UI is the dashboard

## Build Sequence (7 phases, ~10–13 days)

Each phase ends at a shippable, demoable state.

### Phase 0 — Foundation (1–2 days)

- `src/studio/db.py` — SQLite schema + additive migration runner
- `src/studio/recorder.py` — `StateRecorder` helper
- Hook recorder into `src/pipeline.py` (~8 callsites)
- `scripts/backfill_db.py` — populate DB from existing `output/` dirs
- FastAPI scaffold with read-only endpoints
- Unit tests

**Exit:** `curl localhost:8000/api/runs` returns historical runs from SQLite.

### Phase 1 — Read-Only Dashboard (2–3 days)

- Next.js 15 scaffold, Fraunces/Geist/JetBrains Mono, CSS variables, grain overlay
- Shared components: `StageBar`, `EmberDot`, `MonoTimestamp`, `CostLine`, `Hairline`
- Pages: `/`, `/run/[id]`, `/channel/[slug]`
- SSE log stream endpoint + `<LiveLog>` virtualized component
- Artifact proxy with Range support

**Exit:** watch active runs from browser. Read-only, no controls yet.

### Phase 2 — Action Plumbing (1 day, no UI)

- `src/studio/action_watcher.py` daemon
- Atomic file-rename action queue
- Pipeline inline polling for cancel/gates
- Heartbeat writer + reconciler

**Exit:** drop a test JSON into `studio/actions/` → watcher consumes + logs.

### Phase 3 — Control Actions (2–3 days)

- POST endpoints: `trigger_run`, `cancel`, `retry_stage`
- Gate mechanism in pipeline (pause + poll)
- Gate decision endpoints + `/gates` UI page
- Optimistic UI updates + revalidation
- Failure handling: hairline crimson banner, no toast modals

**Exit:** full control-plane demo — trigger → script gate → approve → thumbnail gate → approve → upload.

### Phase 4 — Cost Tracking (1 day)

- `CostTracker` helper at each API callsite (Anthropic, ElevenLabs, FAL)
- `/api/costs/summary` endpoint
- `/costs` page with monthly rollup + per-channel breakdown
- Live cost display on active runs

**Exit:** monthly spend matches provider consoles within a few cents.

### Phase 5 — Calendar + YouTube Metrics (2–3 days)

- `/calendar` page (read-only grid from `studio/calendar.json`)
- Add `yt-analytics.readonly` OAuth scope → re-auth 7 channels (scripted)
- Daily metrics pull job in `action_watcher`
- `/metrics` page — per-video table with sparklines

**Exit:** dashboard shows real YouTube views/CTR, updated daily.

### Phase 6 — Deploy & Shake Down (1 day)

- Dockerfiles for `yt-ui-api` and `yt-ui-web`
- Updated `docker-compose.yml`, `deploy/Caddyfile`
- Nightly DB backup cron
- Healthchecks, smoke test over tailnet

**Exit:** `https://midnight.tail{net}.ts.net/` live, survives container restart.

### Phase 7 — Polish (1–2 days, ongoing)

- Empty states for every page
- Error boundaries matching aesthetic
- Keyboard shortcuts: `g d`, `g g`, `c`, `/`
- Artifact previews: audio waveform, video frame thumbs, script syntax
- Load test: 7 concurrent runs + polling + SSE

## Cross-Cutting

- **Tests:** per-phase, not batched at the end. DB writes unit-tested in P0. Endpoints integration-tested as they land.
- **Type safety:** Pydantic → OpenAPI → `openapi-typescript` → Next.js types. Single source of truth.
- **Docs:** `README.md` updated per phase.

## Open Decisions (not blockers)

- Hostname: `midnight.tail{net}.ts.net` — can change before Phase 6
- Whether to add Sentry in Phase 7 if self-debugging gets annoying
- SSE reconnect UX (auto-reconnect vs explicit "reconnect" button) — decide in Phase 1

## Non-Goals (explicit)

- No multi-user auth / RBAC
- No public internet exposure
- No mobile-first responsive — desktop-primary, usable on tablet, acceptable on phone
- No editing channel configs from the UI (git-only)
- No force-kill / SIGTERM path for running pipelines
- No blue/green deploy, canary, or zero-downtime requirement
