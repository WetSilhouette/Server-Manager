# Build tasks — Minecraft Modpack Server Manager

Work top to bottom. Each phase produces something testable before moving on —
don't jump ahead to the update/rollback logic before basic container control
works end to end.

## Phase 0 — Environment prep
- [ ] Install Docker + Docker Compose on the host
- [ ] Install Python 3.11+, create a virtualenv for the manager
- [ ] Register a CurseForge API key at console.curseforge.com/api-keys
- [ ] Pick and create the host directory layout (`manager/`, `servers/`, `backups/`)
- [ ] Manually run one `itzg/minecraft-server` container by hand with
      `TYPE=AUTO_CURSEFORGE` for a modpack you know, just to confirm the image
      behaves as expected on your hardware before writing any code

## Phase 1 — Core skeleton
- [ ] Init git repo, basic project structure (`app/api`, `app/core`, `app/models`)
- [ ] FastAPI app skeleton with a `/health` route
- [ ] SQLAlchemy models for all tables (modpacks, server_instances, backups,
      update_history, admin_user) + a script to create the DB
- [ ] Seed script to create the single admin user (hashed password)
- [ ] Login page + session-based auth, protect all other routes

## Phase 2 — Docker orchestration (manual control first)
- [ ] Docker SDK wrapper: create / start / stop / remove containers
- [ ] Container template generator: given a `modpacks` row, produce the right
      env vars (`EULA`, `TYPE=AUTO_CURSEFORGE`, `CF_API_KEY`, `CF_SLUG`,
      `CF_FILE_ID`, `MEMORY`, `ENABLE_RCON`, `RCON_PASSWORD`) and port mappings
- [ ] CRUD API + UI for modpack configs (add/edit/delete a modpack entry)
- [ ] Wire manual start/stop/restart buttons in the UI to the Docker wrapper
- [ ] **Test checkpoint:** add a real modpack through the UI, start it, confirm
      it comes up correctly, stop it

## Phase 3 — RCON & live console
- [ ] RCON client wrapper (connect, send command, read response)
- [ ] WebSocket endpoint that tails `docker logs --follow` for a container
- [ ] Console page: log viewer (WebSocket) + command input (RCON)
- [ ] Broadcast helper (`say`/`title` commands) for use by the notification step later
- [ ] **Test checkpoint:** send a command from the panel, see it take effect
      in-game; confirm live logs stream correctly

## Phase 4 — CurseForge update detection
- [ ] CurseForge API client: fetch latest file for a project/slug, filtered by
      game version + release channel
- [ ] Comparison logic against `current_file_id`
- [ ] APScheduler periodic job (configurable interval) + manual "check now" endpoint
- [ ] Dashboard indicator showing "update available" per modpack
- [ ] **Test checkpoint:** confirm detection correctly flags a real pending update

## Phase 5 — Backup system
- [ ] Backup function: tar.gz the data volume with a timestamped filename
- [ ] Retention pruning: delete oldest backups beyond configured N
- [ ] Manual "backup now" button
- [ ] Backup listing UI + manual "restore this backup" action
- [ ] **Test checkpoint:** take a backup, intentionally corrupt the world,
      restore from backup, confirm recovery

## Phase 6 — Update & rollback workflow (the core feature)
- [ ] Implement the state machine: idle → checking → notifying → backing_up →
      updating → starting → healthy/rolling_back
- [ ] Countdown broadcast step using Phase 3's broadcast helper
- [ ] Update step: stop container → backup → change `CF_FILE_ID` → recreate → start
- [ ] Readiness detection: watch logs for the "Done" string within a timeout
- [ ] Crash-loop detection: count container exits within the health-check window
- [ ] Rollback logic: stop, restore backup over data dir, revert env var, restart
- [ ] `update_history` logging + a timeline view in the UI
- [ ] **Test checkpoint #1 (happy path):** trigger a real update on a test
      modpack, confirm full notify → backup → update → success flow
- [ ] **Test checkpoint #2 (failure path):** force a bad `CF_FILE_ID` to
      simulate a failed update, confirm automatic rollback restores the server

## Phase 7 — Web panel polish
- [ ] Dashboard cards with live status (poll or push status updates)
- [ ] Per-modpack settings page (memory, release channel, auto-apply toggle,
      countdown schedule override)
- [ ] Global settings page (CF API key, default check interval, default
      countdown schedule, default retention count, change admin password)
- [ ] Toast/notification UI for events (update started, success, rollback)

## Phase 8 — Hardening & testing
- [ ] Run the full happy-path and failure-path tests again on every modpack
      you plan to actually run
- [ ] Confirm backup retention pruning works correctly over many cycles
- [ ] Security pass: password hashing, session cookie flags, login rate
      limiting, confirm Docker socket and RCON ports aren't exposed beyond
      what's needed
- [ ] Write a short README/runbook: how to add a modpack, how to recover
      manually if the manager itself crashes mid-update

## Phase 9 — Deployment
- [ ] systemd unit file for the manager process itself (the manager can
      auto-restart on boot — only the *Minecraft* containers stay manual per
      your requirement)
- [ ] Confirm the manager's own DB/config survives a host reboot
- [ ] Final pass through the README
