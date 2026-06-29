# Minecraft Modpack Server Manager — Project Plan

## 1. What this is

A self-hosted manager for running several Minecraft modpack servers on one Linux
machine. It:

- Runs each modpack in its own isolated Docker container
- Checks CurseForge for modpack updates (on a schedule and on demand)
- Before applying an update: warns players in-game with a countdown, then backs
  up the server
- Applies the update, watches the server come back up, and **automatically
  rolls back to the backup** if the new version crashes or fails to start
- Provides a web control panel (single admin login, LAN-only) with server
  status, start/stop/backup/rollback controls, and a live RCON console

## 2. Confirmed requirements (from project scoping)

| Decision | Choice |
|---|---|
| Host | Single Linux device, multiple modpacks |
| Modpack source | CurseForge |
| Process isolation | Docker, one container per modpack |
| Player notification | In-game broadcast only, with countdown before restart |
| Tech stack | Python (FastAPI) |
| Backup storage | Local disk |
| Backup retention | Keep last N backups (default 5, configurable) |
| Rollback trigger | Server crashes / crash-loops shortly after update |
| Update detection | Scheduled auto-check + manual "check now" |
| Web panel access | Single admin login, LAN only |
| Web panel features | Live console + RCON command input |
| Server autostart | Manual only — admin starts servers via the panel, not on boot |

## 3. Key design decision: use `itzg/docker-minecraft-server`

Don't write your own Forge/Fabric/NeoForge/Quilt installer or CurseForge
download logic. The community-maintained Docker image
**`itzg/docker-minecraft-server`** already does this:

- `TYPE=AUTO_CURSEFORGE` + `CF_API_KEY` + `CF_SLUG` (or `CF_PAGE_URL`) +
  `CF_FILE_ID` → the image downloads the exact modpack file, detects the mod
  loader automatically, and installs everything
- `EULA=TRUE` handles the Mojang EULA requirement
- `ENABLE_RCON=true` + `RCON_PASSWORD` exposes RCON for your manager to use
- Memory, Java args, and most server.properties values are configurable via
  env vars

This means "update a modpack" reduces to: **stop container → back up the data
volume → change the `CF_FILE_ID` env var → recreate the container**. You are
not writing a modpack installer at all — you're writing an orchestrator
around an image that already installs modpacks.

This is the single biggest scope-reduction available to you. Build everything
else around this fact.

## 4. Architecture

(See the diagram above.)

- **Manager service (FastAPI, Python)** — the only thing you build. Contains:
  - **Web API & UI** — auth, dashboard, REST endpoints, WebSocket for live console
  - **Scheduler** — periodic CurseForge version checks (APScheduler)
  - **Docker + RCON control** — creates/starts/stops containers (Docker SDK for
    Python), sends RCON commands (broadcast messages, console commands)
  - **Backup manager** — tars the data volume, prunes old backups, restores on
    rollback
- **Docker containers** — one `itzg/minecraft-server` container per modpack,
  each with its own data volume, game port, and RCON port
- **Local disk** — backups, manager's own SQLite database, config

## 5. Tech stack

| Layer | Choice | Why |
|---|---|---|
| Backend framework | FastAPI + Uvicorn | Async, good WebSocket support, minimal boilerplate |
| Database | SQLite + SQLAlchemy | Single admin, single host — no need for a DB server |
| Scheduler | APScheduler | In-process cron-like jobs, no external broker needed |
| Docker control | `docker` (Docker SDK for Python) | Talks to the Docker socket directly |
| RCON | `mctools` or `mcrcon` (pip) | Both are small, well-tested RCON clients |
| Minecraft server image | `itzg/docker-minecraft-server` | See section 3 |
| Frontend | Jinja2 templates + vanilla JS/WebSocket (or htmx) | Single-admin, LAN-only panel doesn't need a SPA build pipeline — keep it simple |
| Auth | Session cookie + bcrypt-hashed password | One admin user, no need for OAuth/JWT complexity |

If you're comfortable with React later, the API is REST/WebSocket-based
either way, so the frontend can be swapped without touching the backend.

## 6. Data model (SQLite tables)

```
modpacks
  id, name, cf_project_id, cf_slug, current_file_id,
  release_channel (release/beta/alpha), memory_limit,
  auto_apply (bool), countdown_schedule_json, retention_count

server_instances
  id, modpack_id, container_name, game_port, rcon_port,
  rcon_password, status (stopped/starting/running/updating/rolling_back)

backups
  id, modpack_id, filepath, file_id_snapshot, created_at, size_bytes

update_history
  id, modpack_id, old_file_id, new_file_id, status (success/rolled_back/failed),
  started_at, finished_at, log_text

admin_user
  username, password_hash
```

## 7. Folder / volume layout

```
manager/
  app/
    main.py
    api/            # FastAPI routers
    core/
      docker_manager.py
      backup_manager.py
      update_checker.py
      rcon_client.py
      scheduler.py
    models/         # SQLAlchemy models
    templates/       # Jinja2 HTML
    static/
  manager.db        # SQLite

servers/
  <modpack-name>/
    data/           # mounted into the container as /data — world, mods, configs

backups/
  <modpack-name>/
    <timestamp>.tar.gz
```

## 8. Update & rollback workflow (the core logic)

1. **Detect** — scheduled job or manual "check now" calls the CurseForge API
   for the mod project, finds the latest file matching the configured release
   channel and game version, compares its file ID to `current_file_id`.
2. **If a new version exists:**
   a. Broadcast countdown messages via RCON (`say` / `title` commands) at
      configured intervals — default: 15m, 10m, 5m, 1m, 30s
   b. Stop the container
   c. Back up the data volume (`tar.gz`), record it in `backups`, prune beyond
      retention count N
   d. Update the container's `CF_FILE_ID` env var (and `FORCE_REDOWNLOAD=true`
      if needed) and recreate the container
   e. Start it, tail the logs watching for the "Done (X.XXXs)! For help, type
      help" readiness string, and count crashes/restarts within a configurable
      health-check window (default: 5 minutes, max 2 restarts tolerated)
   f. **Success** → mark `current_file_id` updated, log to `update_history`,
      optional success broadcast
   g. **Failure** (crash-loop or readiness timeout) → stop the container,
      extract the backup back over the data directory, revert `CF_FILE_ID` to
      the previous value, restart the old version, log the rollback, broadcast
      "update failed, server restored" once it's back up

Treat this as a state machine (`idle → checking → notifying → backing_up →
updating → starting → healthy/rolling_back`) so the dashboard can show exactly
where each modpack is at any time, and so an interrupted manager restart can
resume or fail safely instead of leaving a container half-updated.

## 9. Web panel

- **Login** — single admin, session cookie, CSRF protection, basic login rate
  limiting
- **Dashboard** — a card per modpack: status, current version, last backup
  time, quick actions (start/stop/restart, check update now, backup now)
- **Server detail page** — live console (WebSocket-streamed container logs +
  RCON command input box), backup history with manual "restore this backup"
  action, per-modpack settings (memory limit, release channel, auto-apply
  toggle, countdown schedule override)
- **Settings page** — CurseForge API key, default check interval, default
  countdown schedule, default retention count, change admin password

## 10. Security notes (even for LAN-only)

- Hash the admin password (bcrypt or argon2) — never store plaintext
- Session cookie should be `HttpOnly` + `SameSite=Lax` at minimum
- Rate-limit login attempts
- The Docker socket is powerful — only the manager process should touch it;
  don't expose any endpoint that lets an authenticated-but-unprivileged
  request run arbitrary Docker commands
- Bind RCON ports to localhost/internal Docker network, not to `0.0.0.0`
- If you ever want to expose the panel beyond LAN: put it behind a reverse
  proxy (Caddy is the easiest) with TLS and ideally a VPN — don't just open
  the port

## 11. Required external setup

- **CurseForge API key** — register at console.curseforge.com/api-keys (the
  "Eternal" API). Needed both for the `itzg` image's `AUTO_CURSEFORGE` mode
  and for your own polling/version-check calls.
- **Docker + Docker Compose** on the host
- **Python 3.11+** for the manager (runs directly on the host, or in its own
  container with the Docker socket mounted in — your choice)

## 12. Sensible defaults (all configurable later)

- Update check interval: every 6 hours
- Countdown schedule: 15m, 10m, 5m, 1m, 30s before restart
- Crash-loop window: 5 minutes, rollback after 2 failed restarts
- Backup retention: 5 backups per modpack

## 13. Out of scope for v1 (possible later additions)

- Multiple admin accounts / roles
- Discord or email notifications
- Multiple remote devices / agent-based architecture
- Live player count via the query protocol
- Scheduled (not just update-triggered) restarts
- Internet-facing access with TLS
- Metrics/observability (Grafana, etc.)
