# Midnight Control — Deployment Runbook

Production deploy lives on a single DigitalOcean droplet (existing yt-studio host)
behind Caddy + Tailscale. No public internet exposure.

## Prerequisites (one-time per droplet)

1. Tailscale installed on the host and authenticated:
   ```sh
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up --ssh
   tailscale status | head -1   # note the tailnet hostname
   ```
2. Docker + Docker Compose already installed (they are, for the existing
   yt-studio container).
3. `.env` file present in the repo root with all provider keys (ANTHROPIC_API_KEY,
   ELEVENLABS_API_KEY, FAL_KEY, etc.) — same file the existing pipeline uses.

## One-time re-auth for YouTube Analytics (Phase 5)

Phase 5 added the `yt-analytics.readonly` OAuth scope. Existing tokens only have
`youtube.upload`, so analytics fetches will 403 until you re-authorize each
channel once:

```sh
# For each channel:
rm tokens/{channel}.json
# Then trigger any upload (or run the OAuth-only helper) — browser flow will
# prompt for the new scope.
python -m src.pipeline run --channel {channel} --topic "test" --upload
```

After re-auth, seed metrics:
```sh
python -m scripts.fetch_yt_metrics
```

## Bringing up the new services

### 1. Merge compose fragments

Open the existing `docker-compose.yml` (from the yt-studio branch on main)
and add the services defined in `deploy/docker-compose.phase6.yml`:
- `yt-ui-api`
- `yt-ui-web`
- `caddy`

Plus the `caddy_data` + `caddy_config` named volumes.

Ensure the existing `yt-studio` service mounts include `./studio:/app/studio`
so the API and watcher can share state.

### 2. Update entrypoint to include action_watcher

Point the `yt-studio` service's entrypoint at `deploy/entrypoint-watcher.sh`.

### 3. Configure Caddyfile

Edit `deploy/Caddyfile` and replace the `{$TAILNET_HOST}` placeholder with
your real tailnet hostname (e.g. `midnight.taildeadbeef.ts.net`). Or set
the env var in `.env`:

```
TAILNET_HOST=midnight.taildeadbeef.ts.net
```

Caddy's `network_mode: host` means it binds to the tailnet interface directly
for TLS. Verify with:

```sh
tailscale cert {TAILNET_HOST}   # should succeed
```

### 4. Schedule the DB backup

Add to the host's crontab (not inside the container):

```
5 3 * * * docker exec yt-studio /app/deploy/backup-db.sh >> /var/log/yt-backup.log 2>&1
```

### 5. Build + launch

From the repo root on the droplet:
```sh
docker compose build yt-ui-api yt-ui-web
docker compose up -d
```

### 6. Verify

From a tailnet-connected laptop:
- Open `https://{TAILNET_HOST}/` → Tonight's Board renders
- `/gates`, `/costs`, `/calendar`, `/metrics` all respond
- Click a live run → `/run/{video_id}` with streaming log

## Day-two operations

### Rollback

Images are tagged `latest`. For a safer rollback, tag per-deploy:

```sh
# On next deploy, after build:
git_sha=$(git rev-parse --short HEAD)
docker tag yt-ui-api:latest yt-ui-api:$git_sha
docker tag yt-ui-web:latest yt-ui-web:$git_sha
```

Then to roll back:
```sh
IMAGE_TAG=$git_sha docker compose up -d yt-ui-api yt-ui-web
```

### Migrations

SQLite migrations are additive-only (see `src/studio/migrations/`) and apply
automatically on API startup via lifespan. A destructive change would
require manual intervention — design explicitly avoids them.

### Logs

- API / Web: `docker logs yt-ui-api` / `docker logs yt-ui-web` — Docker
  rotates at 10MB × 3.
- Pipeline: `studio/logs/{channel}/{video_id}.log` — one file per run.
- Watcher: `studio/logs/action_watcher.log`.

### Hostname / DNS

Tailscale cert renewals are automatic. If the tailnet hostname ever
changes, update `.env.TAILNET_HOST` and restart caddy:
```sh
docker compose restart caddy
```

### Backups

`state-YYYY-MM-DD.db` in `/app/backups/` in the yt-studio container. These
are bind-mounted to the host; copy them elsewhere for offsite backup if
you care about DR. For disaster recovery, the DB is reconstructible from
`output/` via `python -m scripts.backfill_db`.

## What's NOT done (explicit non-goals)

- No public internet exposure. The API is tailnet-only by design.
- No multi-user auth. Tailscale handles access. One operator assumed.
- No zero-downtime deploys. 1–2s outage during `compose up -d` is
  acceptable for a single-operator console.
