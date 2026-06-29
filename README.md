# Minecraft Modpack Server Manager

Self-hosted manager for running multiple CurseForge modpack servers on one Linux/Mac machine. Each modpack runs in its own `itzg/minecraft-server` Docker container. The web panel handles start/stop, automatic updates with player countdown warnings, backup/restore, and automatic rollback if an update causes a crash-loop.

---

## Requirements

- Docker Desktop (or Docker Engine on Linux) with at least **6 GB** of memory allocated
- Python 3.11+
- A CurseForge API key from [console.curseforge.com/api-keys](https://console.curseforge.com/api-keys)

---

## First-time setup

```bash
# 1. Pull the Minecraft images for the Java versions you need
docker pull itzg/minecraft-server:java21   # MC 1.21+ / NeoForge / modern Fabric
docker pull itzg/minecraft-server:java17   # MC 1.18–1.20 / Forge / Fabric
docker pull itzg/minecraft-server:java8    # MC 1.16 and older

# 2. Create the virtualenv and install dependencies
cd manager
python3.11 -m venv ../.venv
../.venv/bin/pip install -r requirements.txt

# 3. Create the admin user (change the password!)
../.venv/bin/python seed_admin.py admin yourpassword

# 4. Start the manager
../.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8080
```

Open **http://localhost:8080** in your browser and log in.

Go to **Settings** and paste your CurseForge API key.

---

## Adding a modpack

1. Dashboard → **+ Add Modpack**
2. Fill in:
   - **Name** — a human-readable label (e.g. `All The Mods 9`)
   - **CurseForge Project ID** — find it on the modpack's CurseForge page (right column)
   - **CurseForge Slug** — the URL slug (e.g. `all-the-mods-9`)
   - **File ID** — leave blank to use the latest file, or pin to a specific one
   - **Java Version** — pick based on the Minecraft version the modpack targets:
     - `java21` — MC 1.21+ (NeoForge, modern Fabric) ← default
     - `java17` — MC 1.18–1.20 (Forge, Fabric)
     - `java8`  — MC 1.16 and older
   - **Memory Limit** — how much RAM to give the server (e.g. `4G`). Must be less than Docker's memory limit.
   - **Game Port / RCON Port** — must be unique per modpack if running multiple
3. Click **Add Modpack**, then **Start** on the detail page.

The container will download the modpack automatically (first start can take 5–20 minutes).

---

## Updating a modpack

Automatic checks run every 6 hours (configurable in Settings). When an update is found:

- A yellow badge appears on the dashboard card and detail page.
- Click **Apply update** to start the workflow:
  1. Players are warned in-game at 15m, 10m, 5m, 1m, 30s before restart
  2. Server stops and a backup is taken
  3. Container is recreated with the new file ID
  4. Manager waits up to 10 minutes for the server to report "Done"
  5. Monitors for crash-loops for 5 minutes
  6. **On success:** `current_file_id` is updated, players get a success message
  7. **On failure:** backup is restored, old file ID reverted, server restarted automatically

You can also click **Check for update** any time to run an immediate check.

---

## Backup & restore

- **Backup now** — on the detail page or the Backups page, creates a `tar.gz` of the entire `/data` volume.
- **Restore** — stops the server, replaces the data directory from the selected archive, restarts.
- Retention is configurable per modpack (default: 5 backups). Oldest are pruned automatically.

---

## Manual recovery — if the manager crashes mid-update

If the manager process dies while an update is in progress, the server instance may be stuck in a non-`stopped` status in the DB. To recover:

1. Check what state the Docker container is in:
   ```bash
   docker ps -a | grep mc_
   ```

2. If the container is running and the world looks good, just update the DB status:
   ```bash
   cd manager
   ../.venv/bin/python - <<'EOF'
   import asyncio
   from app.core.database import AsyncSessionLocal
   from app.models.models import ServerInstance
   from sqlalchemy import select

   async def fix():
       async with AsyncSessionLocal() as db:
           result = await db.execute(select(ServerInstance))
           for inst in result.scalars():
               print(inst.container_name, inst.status)
               inst.status = "running"   # or "stopped"
           await db.commit()

   asyncio.run(fix())
   EOF
   ```

3. If the container is in a broken state, stop and remove it manually, then restore from a backup via the panel:
   ```bash
   docker stop mc_<modpack_name>
   docker rm mc_<modpack_name>
   ```
   Then use the **Backups** page to restore and **Start** the server again.

4. If there is no backup, the world data is still on disk at `servers/<modpack-name>/data/`. You can start a fresh container pointing at the same volume — it will not overwrite existing world data.

---

## Running as a service (Linux — systemd)

A unit file is provided at `server-manager.service`. To install it:

```bash
# 1. Edit the User= and WorkingDirectory= / ExecStart= paths in the file first
nano server-manager.service

# 2. Copy to systemd and enable
sudo cp server-manager.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable server-manager   # auto-start on boot
sudo systemctl start server-manager

# Check status / logs
sudo systemctl status server-manager
sudo journalctl -u server-manager -f
```

**What survives a host reboot:**
- `manager/manager.db` — all modpack configs, backup records, update history
- `manager/.secret_key` — session secret, so existing browser sessions stay valid
- `servers/<name>/data/` — world data (Docker volumes are on local disk)
- `backups/<name>/*.tar.gz` — all backups

**What does NOT auto-start on reboot:**
- The Minecraft containers — per the project requirement, servers are started manually via the panel. Only the manager itself auto-restarts.

After a reboot, open the panel, and start each server you want running.

---

## Directory layout

```
project/
  manager/           # the FastAPI app (run this)
    app/
    manager.db       # SQLite database
    .secret_key      # persisted session secret (auto-generated, keep private)
  servers/
    <modpack-name>/
      data/          # mounted into the container as /data
  backups/
    <modpack-name>/
      YYYYMMDD_HHMMSS.tar.gz
```

---

## Security notes

- The panel is intended for **LAN use only**. Do not expose port 8080 to the internet.
- The session cookie uses `SameSite=Strict` and `HttpOnly`.
- Login is rate-limited to 5 attempts per IP per 60 seconds.
- RCON ports are bound to `127.0.0.1` only.
- If you ever want internet access, put the panel behind a reverse proxy (Caddy/nginx) with TLS and a VPN.
