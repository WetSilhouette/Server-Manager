# PRD: Minecraft Server Manager (MSM)

**Version:** 1.1 — Draft  
**Date:** May 8, 2026  
**Author:** [Product Owner Name]  
**Status:** Draft

---

## Table of Contents

1. [Introduction](#1-introduction)
2. [Customer & Market Information](#2-customer--market-information)
3. [System Architecture](#3-system-architecture)
4. [Server Type Runner System](#4-server-type-runner-system)
5. [Instance Storage Model](#5-instance-storage-model)
6. [Data Model](#6-data-model)
7. [Source Plugin System](#7-source-plugin-system)
8. [Update Procedure](#8-update-procedure)
9. [REST API Contract](#9-rest-api-contract)
10. [Configuration](#10-configuration)
11. [Notification Behavior](#11-notification-behavior)
12. [Observability](#12-observability)
13. [Non-Functional Requirements](#13-non-functional-requirements)
14. [Error Handling Strategy](#14-error-handling-strategy)
15. [Out of Scope (v1)](#15-out-of-scope-v1)
16. [Resolved Design Decisions](#16-resolved-design-decisions)

---

## 1. Introduction

The Minecraft Server Manager (MSM) is a Linux daemon that manages the full lifecycle of Minecraft server instances on a single machine. It automates version detection from pluggable sources, graceful player notification via RCON, pre-update full version snapshot backup, server update with file migration, post-update health verification, and automatic rollback on failure. All administrative operations are exposed through a REST API. Runtime state is persisted in PostgreSQL.

This document specifies the system's architecture, data structures, behavioral contracts, and operational characteristics. It describes **what** the system should do and **how it should behave**, without prescribing specific implementation details. It is intended for the development team as the primary reference during design and implementation.

---

## 2. Customer & Market Information

### Target Users

- Server administrators managing Minecraft instances on dedicated Linux hosts who want to automate the repetitive update-backup-restart cycle.
- Community operators running multiple servers who need reliable, player-friendly update flows with guaranteed data safety.
- Small hosting providers who need programmatic instance control through a standardized API.

### Problem Statement

Updating a Minecraft server is a manual, multi-step process: poll for new releases across different distribution channels (Mojang API, CurseForge, Git), download the artifact, stop the server, copy world and configuration files, start the new version, and verify it works. Each server type (Vanilla, Paper/Spigot, Forge/Fabric) has different sources, file layouts, launch mechanisms, and stop procedures. Failures during this process can cause world corruption or extended downtime if no backup exists. Players receive no warning before disconnection.

No existing lightweight, self-hosted tool automates this full lifecycle across all major server types with pluggable sources, server-type-aware launch strategies, RCON-based player notification, and automatic rollback.

---

## 3. System Architecture

### Overview

MSM runs as a single systemd service. Internally it is composed of the following cooperating components:

- **API Server** — HTTP server exposing the REST API on a configurable host and port. Handles request validation and delegates to other components.
- **Instance Supervisor** — manages Minecraft server child processes. Delegates to the appropriate **Server Type Runner** for launch, stop, and file layout logic.
- **Server Type Runner Registry** — manages runner implementations for each server type (Vanilla, Paper, Forge, Fabric, etc.). Each runner encapsulates the full strategy for how that server type is launched, stopped, health-checked, and what its file layout looks like.
- **Update Scheduler** — per-instance timers that invoke the configured source plugin at the configured polling interval.
- **Update Orchestrator** — executes the update procedure as a state machine (see Section 8). Coordinates all other components during an update.
- **Source Plugin Registry** — discovers, loads, and manages update source plugins from a configurable directory.
- **Backup Engine** — creates full version directory snapshot archives before each update, enforces retention policies, records metadata.
- **Notification Dispatcher** — sends in-game messages via RCON or stdin and admin alerts via webhooks (configuration stored per-instance in the database).
- **Health Checker** — validates a newly started server is operational. Delegates to the Server Type Runner for default health check behavior, with per-instance overrides.
- **Metrics Exporter** — exposes a Prometheus-compatible `/metrics` endpoint.

### Component Interaction Diagram

```plantuml
@startuml
skinparam backgroundColor white
skinparam componentStyle rectangle
skinparam defaultFontSize 13
skinparam shadowing false
skinparam ArrowColor #555555
skinparam ComponentBorderColor #2E5090
skinparam ComponentBackgroundColor #E8F0FE
skinparam DatabaseBackgroundColor #FFF3E0
skinparam DatabaseBorderColor #E65100
skinparam NodeBackgroundColor #F3E5F5
skinparam NodeBorderColor #6A1B9A
skinparam PackageBorderColor #999999
skinparam PackageBackgroundColor #FAFAFA

title MSM — Component Interaction

package "MSM Daemon (systemd service)" {
  [REST API Server] as API
  [Instance Supervisor] as IS
  [Server Type Runner Registry] as STR
  [Update Scheduler] as US
  [Update Orchestrator] as UO
  [Backup Engine] as BE
  [Notification Dispatcher] as ND
  [Health Checker] as HC
  [Metrics Exporter] as ME
}

package "Source Plugins" as SP {
  [Mojang Plugin] as PM
  [CurseForge Plugin] as PC
  [Git Repo Plugin] as PG
}

package "Server Type Runners" as RUNNERS {
  [Vanilla Runner] as RV
  [Paper Runner] as RP
  [Forge Runner] as RF
  [Fabric Runner] as RFB
}

database "PostgreSQL" as DB
node "Minecraft Server\nProcesses" as MC
cloud "External Services" as EXT {
  [Discord / Webhook] as DW
  [Mojang API] as MA
  [CurseForge API] as CA
  [Git Remote] as GR
}

API --> IS : start / stop / restart
API --> UO : trigger manual update
API --> BE : list / download backups
API --> DB : query state
API --> ME : expose /metrics

IS --> STR : resolve runner for server type
STR --> RUNNERS
IS --> MC : manage child processes

US --> SP : poll for new versions
US --> UO : new version detected

UO --> ND : notify players (pre-shutdown)
UO --> BE : create full snapshot (pre-update)
UO --> SP : download artifact
UO --> IS : stop old / start new
UO --> HC : verify health (post-start)
UO --> DB : record update history

HC --> STR : get default health check strategy
HC --> MC : TCP probe / RCON ping / log pattern

ND --> MC : RCON / stdin (in-game messages)
ND --> DW : HTTP POST (admin alerts)

PM --> MA
PC --> CA
PG --> GR

BE --> DB : backup metadata
HC --> DB : health check results
IS --> DB : update instance state
ND --> DB : read webhook config
@enduml
```

---

## 4. Server Type Runner System

Different Minecraft server types have fundamentally different operational characteristics. A Vanilla server is started with `java -jar server.jar`, while a Forge server typically uses a `run.sh` script that sets up classpaths and arguments. File layouts, stop mechanisms, and health check expectations also differ. The Server Type Runner system abstracts these differences behind a common interface.

### Runner Interface

Each runner implementation provides a full operational strategy for its server type:

- **name** — unique identifier for the server type (e.g. `"vanilla"`, `"paper"`, `"forge"`, `"fabric"`).
- **launch(instance_dir, jvm_args)** — returns the command and arguments needed to start the server process. For Vanilla/Paper this is a `java -jar` invocation; for Forge/Fabric this may be a shell script.
- **stop(process, rcon_config)** — sends the appropriate stop signal to the server. Typically `/stop` via RCON or stdin, but some server types may require different shutdown sequences.
- **get_file_layout()** — describes where key files and directories live within a version directory: world directories, configuration files, server artifact, and any server-type-specific paths (e.g. `mods/`, `config/` for modded servers).
- **get_migratable_paths()** — returns the list of paths that should be carried over from the old version to the new one during an update. This is server-type-specific: Vanilla only needs world dirs and a few config files; Forge/Fabric may also need `mods/`, `config/`, `kubejs/`, etc.
- **default_health_check()** — returns the recommended health check configuration for this server type (method, initial delay, log pattern, etc.). Can be overridden per-instance.
- **detect_version(instance_dir)** — reads the currently installed version from the version directory (e.g. parse the JAR manifest, check a version file, etc.).

### Runner Class Diagram

```plantuml
@startuml
skinparam backgroundColor white
skinparam shadowing false
skinparam defaultFontSize 12
skinparam ClassBorderColor #2E5090
skinparam ClassBackgroundColor #F5F8FF
skinparam InterfaceBorderColor #6A1B9A
skinparam InterfaceBackgroundColor #F3E5F5
skinparam ArrowColor #555555

title MSM — Server Type Runner Interface

interface "BaseServerRunner" as BSR {
  + name : string {read-only}
  + launch(instance_dir: path, jvm_args: string) : Command
  + stop(process: Process, rcon_config: RconConfig?) : void
  + get_file_layout() : FileLayout
  + get_migratable_paths() : list<string>
  + default_health_check() : HealthCheckConfig
  + detect_version(instance_dir: path) : string
}

class "FileLayout" as FL <<dataclass>> {
  + server_artifact : string
  + world_dirs : list<string>
  + config_files : list<string>
  + extra_dirs : list<string>
}

class "VanillaRunner" as VR {
  + name = "vanilla"
  --
  Launch: java -jar server.jar nogui
  Worlds: world/, world_nether/, world_the_end/
  Config: server.properties, ops.json, etc.
  Stop: /stop via RCON or stdin
}

class "PaperRunner" as PR {
  + name = "paper"
  --
  Launch: java -jar paper.jar nogui
  Worlds: world/, world_nether/, world_the_end/
  Config: server.properties, paper.yml, etc.
  Stop: /stop via RCON or stdin
}

class "ForgeRunner" as FR {
  + name = "forge"
  --
  Launch: ./run.sh (shell script)
  Worlds: world/ (dimensions embedded)
  Config: server.properties + config/ + mods/
  Stop: /stop via RCON or stdin
}

class "FabricRunner" as FBR {
  + name = "fabric"
  --
  Launch: ./start.sh or java -jar
  Worlds: world/ (dimensions embedded)
  Config: server.properties + config/ + mods/
  Stop: /stop via RCON or stdin
}

class "ServerRunnerRegistry" as SRR {
  + register(runner: BaseServerRunner) : void
  + get(server_type: string) : BaseServerRunner
  + list_all() : list<BaseServerRunner>
}

BSR <|.. VR
BSR <|.. PR
BSR <|.. FR
BSR <|.. FBR
BSR ..> FL : returns
SRR o-- BSR : manages
@enduml
```

### Built-in Runners

| Runner | Launch Method | World Layout | Extra Migratable Paths | Stop Method |
|--------|--------------|--------------|----------------------|-------------|
| `vanilla` | `java -jar server.jar nogui` | `world/`, `world_nether/`, `world_the_end/` | — | `/stop` via RCON or stdin |
| `paper` | `java -jar paper.jar nogui` | `world/`, `world_nether/`, `world_the_end/` | `plugins/` (if present) | `/stop` via RCON or stdin |
| `forge` | `./run.sh` (shell script) | `world/` (all dimensions inside) | `mods/`, `config/`, `kubejs/` | `/stop` via RCON or stdin |
| `fabric` | `./start.sh` or `java -jar` | `world/` (all dimensions inside) | `mods/`, `config/` | `/stop` via RCON or stdin |

The runner abstraction means that when the Update Orchestrator needs to stop a server, migrate files, or start a new version, it asks the runner "how do I do this for your server type?" rather than hardcoding the logic. New server types can be supported by adding a new runner implementation.

---

## 5. Instance Storage Model

All instance data lives under a configurable root directory (default: `/var/lib/msm/`). The key design principle is **version isolation**: each server version occupies its own directory, and a `current` symlink points to the active one. Updates create a new version directory and atomically swap the symlink. Rollbacks revert the symlink.

### Directory Structure

```
/var/lib/msm/
├── config.yaml                              # Global MSM configuration
├── plugins/                                 # Source plugin adapters
│   ├── mojang.py
│   ├── curseforge.py
│   └── git_repo.py
│
└── instances/
    ├── survival/                            # Instance "survival" (Vanilla)
    │   ├── instance.yaml                    # Per-instance configuration
    │   ├── current -> versions/1.21.4       # Symlink to active version
    │   │
    │   ├── versions/
    │   │   ├── 1.21.3/                      # Previous version (retained per policy)
    │   │   │   ├── server.jar
    │   │   │   ├── server.properties
    │   │   │   ├── ops.json
    │   │   │   ├── whitelist.json
    │   │   │   ├── world/
    │   │   │   ├── world_nether/
    │   │   │   └── world_the_end/
    │   │   │
    │   │   └── 1.21.4/                      # Active version (current -> here)
    │   │       ├── server.jar
    │   │       ├── server.properties
    │   │       ├── ops.json
    │   │       ├── whitelist.json
    │   │       ├── world/
    │   │       ├── world_nether/
    │   │       └── world_the_end/
    │   │
    │   └── backups/                         # Full version snapshots
    │       ├── 2026-05-01_1.21.3.tar.gz     # Complete snapshot of versions/1.21.3/
    │       └── 2026-05-08_1.21.4.tar.gz     # Complete snapshot of versions/1.21.4/
    │
    ├── modded-forge/                        # Instance "modded-forge" (Forge)
    │   ├── instance.yaml
    │   ├── current -> versions/1.20.1-47.2.0
    │   │
    │   ├── versions/
    │   │   └── 1.20.1-47.2.0/
    │   │       ├── run.sh                   # Forge startup script
    │   │       ├── forge-server.jar
    │   │       ├── server.properties
    │   │       ├── mods/                    # Mod JARs
    │   │       ├── config/                  # Mod configuration
    │   │       └── world/                   # All dimensions inside
    │   │
    │   └── backups/
    │       └── 2026-05-07_1.20.1-47.1.0.tar.gz
    │
    └── creative/                            # Instance "creative" (Paper)
        ├── instance.yaml
        ├── current -> versions/1.21.4-b123
        ├── versions/
        │   └── 1.21.4-b123/
        │       ├── paper.jar
        │       ├── server.properties
        │       ├── paper.yml
        │       ├── plugins/
        │       ├── world/
        │       ├── world_nether/
        │       └── world_the_end/
        └── backups/
```

### Storage Rules

1. **One directory per instance** — named by the instance name (e.g. `survival`, `modded-forge`). Contains the instance config, all versions, and all backups for that instance.

2. **One subdirectory per version** — under `versions/`, named by the version string. Contains **everything** needed to run that version: server artifact, startup scripts, configuration files, world directories, mods, plugins, and any other server-type-specific content. The Server Type Runner determines what belongs here.

3. **`current` symlink** — always points to the active version directory. This is the directory the server process runs from. The symlink swap is the atomic commit point of an update:
   - Before swap: old version is active.
   - After swap: new version is active.
   - On rollback: symlink reverts to the previous version.

4. **Backups are full version snapshots** — each backup is a complete compressed archive (`tar.gz`) of an entire version directory, including the server artifact, configuration, world data, mods, plugins, scripts — everything. This ensures that any backup can fully restore the server to its exact prior state.

5. **Retention** — old version directories and backup archives are retained or purged according to the instance's configurable retention policy (time-based, count-based, or size-based).

6. **No shared state between instances** — each instance is fully isolated. Deleting an instance means deleting its directory (and optionally its database records).

---

## 6. Data Model

All runtime state is persisted in PostgreSQL. The data model consists of six entities. All tables include `created_at` and `updated_at` timestamp columns.

### Entity Relationship Diagram

```plantuml
@startuml
skinparam backgroundColor white
skinparam shadowing false
skinparam defaultFontSize 12
skinparam ClassBorderColor #2E5090
skinparam ClassBackgroundColor #F5F8FF
skinparam ArrowColor #555555

title MSM — Entity Relationship Diagram

hide circle
skinparam linetype ortho

entity "instances" as inst {
  * **id** : UUID <<PK>>
  --
  **Identity:**
  * name : VARCHAR(128) <<UNIQUE>>
  * display_name : VARCHAR(255)
  * server_type : VARCHAR(32)
  * source_plugin : VARCHAR(64)
  * source_config : JSONB
  * source_url : TEXT
  description : TEXT <<NULLABLE>>
  --
  **Runtime state:**
  * state : ENUM(stopped, starting, running,
    stopping, updating, rolling_back, failed)
  * current_version : VARCHAR(64)
  blocked_version : VARCHAR(64) <<NULLABLE>>
  pid : INTEGER <<NULLABLE>>
  --
  **Operational config:**
  * poll_interval_sec : INTEGER
  * grace_period_sec : INTEGER
  * rcon_host : VARCHAR(255)
  * rcon_port : INTEGER
  * rcon_password : VARCHAR(255)
  * jvm_args : TEXT
  * retention_policy : JSONB
  --
  * created_at : TIMESTAMPTZ
  * updated_at : TIMESTAMPTZ
}

entity "instance_metadata" as meta {
  * **id** : UUID <<PK>>
  --
  * instance_id : UUID <<FK>> <<UNIQUE>>
  * minecraft_version : VARCHAR(64)
  modloader_type : VARCHAR(32) <<NULLABLE>>
  modloader_version : VARCHAR(64) <<NULLABLE>>
  modpack_name : VARCHAR(255) <<NULLABLE>>
  modpack_version : VARCHAR(64) <<NULLABLE>>
  * mod_list : JSONB
  * server_jar_name : VARCHAR(255)
  startup_script : VARCHAR(255) <<NULLABLE>>
  extra_metadata : JSONB <<NULLABLE>>
  --
  * created_at : TIMESTAMPTZ
  * updated_at : TIMESTAMPTZ
}

entity "instance_webhooks" as wh {
  * **id** : UUID <<PK>>
  --
  * instance_id : UUID <<FK>> <<UNIQUE>>
  * webhook_url : TEXT
  * webhook_type : VARCHAR(32)
  * enabled : BOOLEAN
  * events : JSONB
  custom_username : VARCHAR(128) <<NULLABLE>>
  custom_avatar_url : TEXT <<NULLABLE>>
  * retry_count : INTEGER
  * retry_delay_sec : INTEGER
  --
  * created_at : TIMESTAMPTZ
  * updated_at : TIMESTAMPTZ
}

entity "update_history" as uh {
  * **id** : UUID <<PK>>
  --
  * instance_id : UUID <<FK>>
  * from_version : VARCHAR(64)
  * to_version : VARCHAR(64)
  * status : ENUM(in_progress, success,
    failed, rolled_back)
  * started_at : TIMESTAMPTZ
  completed_at : TIMESTAMPTZ <<NULLABLE>>
  error_message : TEXT <<NULLABLE>>
  backup_id : UUID <<FK>> <<NULLABLE>>
}

entity "backups" as bk {
  * **id** : UUID <<PK>>
  --
  * instance_id : UUID <<FK>>
  * version : VARCHAR(64)
  * file_path : TEXT
  * size_bytes : BIGINT
  * checksum_sha256 : CHAR(64)
  * backup_type : VARCHAR(32)
  * created_at : TIMESTAMPTZ
}

entity "version_checks" as vc {
  * **id** : UUID <<PK>>
  --
  * instance_id : UUID <<FK>>
  * checked_at : TIMESTAMPTZ
  * source_plugin : VARCHAR(64)
  latest_version : VARCHAR(64) <<NULLABLE>>
  * update_available : BOOLEAN
  error_message : TEXT <<NULLABLE>>
}

inst ||--|| meta : "has one"
inst ||--o| wh : "has zero or one"
inst ||--o{ uh : "has many"
inst ||--o{ bk : "has many"
inst ||--o{ vc : "has many"
uh }o--o| bk : "references"
@enduml
```

### Entity Descriptions

#### instances

The central entity. Each row represents a managed Minecraft server instance. The table is logically divided into three sections:

**Identity** — admin-defined information about the instance: its unique `name` (used as directory name), `display_name` (human-friendly label), `server_type` (which Server Type Runner to use), the update `source_plugin` and its `source_config`, and the `source_url` (link to the modpack/server project page for reference). Optional `description` for admin notes.

**Runtime state** — the current lifecycle `state` (stopped, starting, running, stopping, updating, rolling_back, failed), the `current_version` string, optionally a `blocked_version` (a version that failed update and should be skipped), and the OS `pid` of the running server process.

**Operational config** — polling interval, grace period, RCON credentials, JVM arguments, and backup retention policy.

#### instance_metadata

Describes the modpack or server distribution itself — information that comes from the modpack/server project rather than from the admin's operational choices. One row per instance (1:1 relationship).

- `minecraft_version` — the Minecraft version the server runs (e.g. `"1.20.1"`, `"1.21.4"`).
- `modloader_type` — the mod loader if applicable: `"forge"`, `"fabric"`, `"neoforge"`, or null for vanilla/paper.
- `modloader_version` — the mod loader version (e.g. `"47.2.0"` for Forge).
- `modpack_name` — name of the modpack (e.g. `"All the Mods 9"`, `"Better Minecraft"`), null if not a modpack.
- `modpack_version` — the modpack's own version string (distinct from the Minecraft version).
- `mod_list` — JSONB array of objects, each with at minimum `name` and `version` (e.g. `[{"name": "JEI", "version": "15.2.0"}, ...]`). Empty array for vanilla/paper.
- `server_jar_name` — the filename of the server artifact (e.g. `"server.jar"`, `"forge-server.jar"`).
- `startup_script` — the filename of the startup script if the server type uses one (e.g. `"run.sh"`), null if launched directly via java.
- `extra_metadata` — JSONB catch-all for any additional modpack/server-specific metadata.

This table is **automatically updated on every update** — the source plugin extracts modpack metadata from the downloaded artifact's manifest (e.g. CurseForge manifest.json, Fabric/Forge mod list files) and populates the fields. The admin can also manually edit metadata via API if the auto-parsing is incomplete or incorrect.

#### instance_webhooks

Webhook configuration for admin notifications, stored separately from the instance for clean separation. Zero or one row per instance.

- `webhook_url` — the full webhook endpoint URL.
- `webhook_type` — the webhook provider/format: `"discord"`, `"slack"`, `"generic"` (raw JSON POST). Determines payload formatting.
- `enabled` — boolean toggle to disable notifications without deleting the config.
- `events` — JSONB array of event types this webhook should fire for (e.g. `["update_started", "update_success", "update_failed", "rollback", "health_change"]`).
- `custom_username` — optional display name override for the webhook bot.
- `custom_avatar_url` — optional avatar URL override.
- `retry_count` — how many times to retry on failure (default: 3).
- `retry_delay_sec` — base delay between retries in seconds (default: 1, with exponential backoff).

#### update_history

Append-only audit log of all update attempts. Each row records which instance was updated, the source and target versions, the outcome (`in_progress`, `success`, `failed`, `rolled_back`), timestamps, and any error message. References the pre-update backup if one was created.

#### backups

Registry of all backup archives. Each row records the instance, the server version, the filesystem path to the archive, its size, a SHA-256 checksum for integrity, and the `backup_type` (`"full_snapshot"` — always a complete version directory snapshot in v1).

#### version_checks

Log of every source poll. Records which plugin was used, what version was found (if any), whether an update was available, and any error. Used for auditability and debugging.

---

## 7. Source Plugin System

Update source plugins are the mechanism by which MSM detects new server versions and downloads artifacts. The system uses a plugin architecture to support diverse and evolving sources without modifying core logic.

### Plugin Interface

All source plugins must conform to a common interface with three capabilities:

- **name** — a read-only unique identifier string (e.g. `"mojang"`, `"curseforge"`, `"git_repo"`).
- **get_latest_version(config)** — accepts the instance's source-specific configuration (as a dictionary) and returns a `VersionInfo` structure describing the latest available version, or null if the check fails.
- **download_artifact(version_info, destination)** — downloads the server artifact for the given version to the specified directory. Returns the path to the downloaded file. Raises an error on failure.

The `VersionInfo` structure contains: version string, download URL, artifact filename, and optional changelog URL and metadata dictionary (which can include modpack metadata for populating `instance_metadata`).

### Plugin Class Diagram

```plantuml
@startuml
skinparam backgroundColor white
skinparam shadowing false
skinparam defaultFontSize 12
skinparam ClassBorderColor #2E5090
skinparam ClassBackgroundColor #F5F8FF
skinparam InterfaceBorderColor #6A1B9A
skinparam InterfaceBackgroundColor #F3E5F5
skinparam ArrowColor #555555

title MSM — Source Plugin Interface

interface "BaseSourcePlugin" as BSP {
  + name : string {read-only}
  + get_latest_version(config: dict) : VersionInfo?
  + download_artifact(version: VersionInfo, dest: path) : path
}

class "VersionInfo" as VI <<dataclass>> {
  + version : string
  + download_url : string
  + artifact_filename : string
  + changelog_url : string?
  + metadata : dict?
}

class "MojangPlugin" as MP {
  + name = "mojang"
  --
  Polls Mojang Version Manifest API
  Config: release_channel
}

class "CurseForgePlugin" as CFP {
  + name = "curseforge"
  --
  Polls CurseForge API v2
  Config: api_key, project_id
}

class "GitRepoPlugin" as GRP {
  + name = "git_repo"
  --
  Polls Git tags / releases
  Config: repo_url, tag_pattern
}

class "SourcePluginRegistry" as SPR {
  + discover(plugin_dir: path) : void
  + get(name: string) : BaseSourcePlugin
  + list_all() : list<BaseSourcePlugin>
}

BSP <|.. MP
BSP <|.. CFP
BSP <|.. GRP
BSP ..> VI : returns
SPR o-- BSP : manages
@enduml
```

### Built-in Plugins

| Plugin | Source | Configuration Keys |
|--------|--------|--------------------|
| `mojang` | Mojang Version Manifest API | `release_channel`: `"release"` or `"snapshot"` |
| `curseforge` | CurseForge API v2 | `project_id`, `api_key` (optional, overrides global default), `game_version_filter` (optional) |
| `git_repo` | Git repository (tag-based releases) | `repo_url`, `branch`, `tag_pattern` (regex), `artifact_path` |

### Plugin Discovery

On startup, the Source Plugin Registry scans the configured plugin directory for files that export a conforming plugin class. Plugins are registered by their `name` property. If a plugin fails to load (e.g. missing dependencies), the service logs a warning and continues; instances referencing the failed plugin will have their update scheduler paused until the issue is resolved.

---

## 8. Update Procedure

The Update Orchestrator executes the update as a linear state machine. Each step either succeeds (advancing to the next) or fails (triggering rollback from whatever point was reached). The instance's `state` field in the database reflects the current phase at all times. The orchestrator delegates to the instance's **Server Type Runner** for server-type-specific operations (launch, stop, file migration).

### State Machine Diagram

```plantuml
@startuml
skinparam backgroundColor white
skinparam shadowing false
skinparam defaultFontSize 12
skinparam StateBorderColor #2E5090
skinparam StateBackgroundColor #E8F0FE
skinparam ArrowColor #555555

title MSM — Update Procedure State Machine

[*] --> IDLE

IDLE --> NOTIFYING : New version detected\nor manual trigger

NOTIFYING --> BACKING_UP : Grace period elapsed\n(countdown reminders sent via RCON/stdin)

BACKING_UP --> DOWNLOADING : Full snapshot complete\n(entire version dir archived)
BACKING_UP --> FAILED : Backup failed\n(e.g. disk full)

DOWNLOADING --> STOPPING : Artifact downloaded\nfrom source plugin
DOWNLOADING --> FAILED : Download failed\n(network error, 404)

STOPPING --> MIGRATING : Server process exited\n(runner-specific stop)

MIGRATING --> STARTING : Migratable paths copied\n(runner determines which paths)
MIGRATING --> ROLLING_BACK : Copy failed

STARTING --> HEALTH_CHECKING : New server process launched\n(runner-specific launch)

HEALTH_CHECKING --> FINALIZING : Health check passed\n(runner-specific defaults)
HEALTH_CHECKING --> ROLLING_BACK : All retries exhausted

FINALIZING --> IDLE : Symlink swapped,\nold version archived,\nmetadata updated,\nwebhook: success

ROLLING_BACK --> IDLE : Previous snapshot restored,\nold version restarted,\nwebhook: rollback alert
ROLLING_BACK --> FAILED : Restored server also\nfailed health check

FAILED --> IDLE : Admin clears blocked\nversion via API

state FAILED {
  state "Requires manual\nintervention" as F1
}
@enduml
```

### Step Descriptions

#### 1. NOTIFYING

The system sends an in-game message to all connected players via RCON, informing them the server will shut down for an update. Countdown reminders are sent at configurable intervals (e.g. 5 minutes, 1 minute, 30 seconds before shutdown). If RCON is unavailable, the message is written to the server process's standard input. If both methods fail, the system logs a warning and proceeds — player notification is best-effort and must not block the update.

#### 2. BACKING_UP

The system creates a **full snapshot** of the entire current version directory — including the server artifact, configuration files, world data, mods, plugins, scripts, and everything else in the directory. The archive is a compressed `tar.gz` stored in the instance's `backups/` directory. A SHA-256 checksum is computed and metadata is recorded in the `backups` table. **If the backup fails for any reason (disk full, permission error), the update is aborted immediately.** The system must never proceed without a successful snapshot.

#### 3. DOWNLOADING

The system calls the configured source plugin's download method to fetch the new server artifact to a temporary location. It verifies the downloaded file exists and has non-zero size. On failure (network error, HTTP 404, timeout), the update is aborted, the status is set to `failed`, and a webhook alert is sent.

#### 4. STOPPING

The system delegates to the Server Type Runner's stop method. The runner sends the appropriate stop command (typically `/stop` via RCON or stdin, but server-type-specific). It waits for the process to exit within a configurable timeout (default: 60 seconds). If the process does not exit, it receives SIGTERM, followed by SIGKILL after an additional 10 seconds. The exit code is recorded.

#### 5. MIGRATING

The system creates a new version directory under `versions/`. The downloaded server artifact is placed in it. The Server Type Runner's `get_migratable_paths()` method determines which files and directories should be carried over from the old version (e.g. world dirs, config files, mods for modded servers). Only those paths are copied; the rest starts fresh. The `current` symlink is then swapped atomically to point to the new version directory.

#### 6. STARTING

The system delegates to the Server Type Runner's launch method. The runner returns the appropriate command for the server type (e.g. `java -jar server.jar nogui` for Vanilla, or `./run.sh` for Forge). Standard output and error are captured for logging. The process ID is recorded in the database. The `instance_metadata` table is updated with any new modpack/server information extracted from the new version.

#### 7. HEALTH_CHECKING

After an initial delay, the system performs health checks. The Server Type Runner provides default health check configuration for its server type, which can be overridden per-instance. Three methods are supported:

- **TCP probe** — attempt to open a TCP connection to the server port. Success = connection accepted.
- **RCON ping** — send a command via RCON and verify a response is received.
- **Log pattern match** — scan stdout for a configurable regex (default varies by server type).

The check is retried up to N times with a delay between retries. If all retries are exhausted, rollback is triggered.

#### 8a. FINALIZING (on success)

The instance's `current_version` is updated. The state is set to `running`. An `update_history` row is inserted with status `success`. The `instance_metadata` is updated with information from the new version. The retention policy is applied: expired backups and old version directories are deleted. A success notification is sent via the instance's configured webhook.

#### 8b. ROLLING_BACK (on failure)

The failed new server process is terminated. The `current` symlink is reverted to the previous version directory. The pre-update backup archive (full snapshot) is extracted, completely restoring the previous version directory to its exact prior state — server JARs, mods, configs, world data, everything. The previous server version is started using the runner's launch method and its health is verified. If the restored server also fails, the instance is set to `failed` state, a critical webhook alert is sent, and no further automatic action is taken. The failed version string is recorded in `blocked_version`.

---

## 9. REST API Contract

The REST API is the primary administration interface. It is served over HTTP on a configurable host and port, intended for access from localhost or a private network. **No authentication is required** — the API is not designed to be exposed publicly. All responses use JSON. Asynchronous operations (start, stop, update) return HTTP 202 and the caller polls instance state to track progress.

### Endpoints

| Method | Path | Description | Notes |
|--------|------|-------------|-------|
| GET | `/instances` | List all instances | Returns array with id, name, state, current_version, server_type |
| POST | `/instances` | Create instance | Body: name, server_type, source_plugin, source_config, etc. Returns 201 |
| GET | `/instances/{id}` | Instance detail | Full instance object including metadata and webhook config |
| PATCH | `/instances/{id}` | Update instance config | Partial update. Cannot change name or server_type |
| DELETE | `/instances/{id}` | Delete instance | Query: `?purge_backups=true\|false` |
| GET | `/instances/{id}/metadata` | Get modpack/server metadata | Returns instance_metadata |
| PATCH | `/instances/{id}/metadata` | Update metadata | Admin can manually correct metadata |
| GET | `/instances/{id}/webhook` | Get webhook config | Returns instance_webhooks |
| PUT | `/instances/{id}/webhook` | Set webhook config | Full replacement of webhook config |
| DELETE | `/instances/{id}/webhook` | Remove webhook | Deletes webhook config for this instance |
| POST | `/instances/{id}/start` | Start | Returns 202. Runner-specific launch |
| POST | `/instances/{id}/stop` | Stop | Returns 202. Runner-specific stop |
| POST | `/instances/{id}/restart` | Restart | Returns 202. Stop then start |
| POST | `/instances/{id}/update` | Trigger update | Returns 202. Checks source, applies if new version found |
| POST | `/instances/{id}/clear-block` | Clear blocked version | Clears `blocked_version` so auto-update can retry |
| GET | `/instances/{id}/backups` | List backups | Array of full snapshot backup objects |
| GET | `/instances/{id}/backups/{bid}` | Download backup | Returns the snapshot archive as binary stream |
| GET | `/instances/{id}/updates` | Update history | Paginated: `?limit` and `?offset` |
| GET | `/instances/{id}/logs` | Recent logs | Query: `?lines=100&source=msm\|minecraft` |
| GET | `/health` | Service health | Returns status, db connectivity, uptime |
| GET | `/metrics` | Prometheus metrics | Prometheus exposition format (text/plain) |

### Error Response Format

All errors follow a consistent JSON envelope with an error code, human-readable message, and optional details object:

| Status | Code | When |
|--------|------|------|
| 400 | `VALIDATION_ERROR` | Malformed request body or invalid parameters |
| 404 | `INSTANCE_NOT_FOUND` | Instance ID does not exist |
| 409 | `CONFLICT` | Instance in incompatible state (e.g. updating while already updating) |
| 500 | `INTERNAL_ERROR` | Unhandled server error |
| 503 | `SERVICE_UNAVAILABLE` | Database unreachable or service shutting down |

---

## 10. Configuration

All configuration is defined in YAML files with support for environment variable substitution using `${VAR_NAME}` syntax. Missing environment variables for required fields (database connection) cause a startup error. There are two levels: global (service-wide) and per-instance.

### Global Configuration

```yaml
# /var/lib/msm/config.yaml

api:
  host: 0.0.0.0
  port: 8420

database:
  dsn: postgresql://msm:${DB_PASSWORD}@localhost:5432/msm

logging:
  level: INFO                    # DEBUG | INFO | WARNING | ERROR
  format: json                   # json | text

plugins:
  directory: /var/lib/msm/plugins
  curseforge_api_key: ${CURSEFORGE_API_KEY}  # Global default, overridable per instance

instances:
  root_dir: /var/lib/msm/instances

defaults:
  poll_interval_sec: 3600
  grace_period_sec: 300
  shutdown_timeout_sec: 60
  health_check:
    method: tcp                  # tcp | rcon | log_pattern
    initial_delay_sec: 15
    retries: 5
    retry_delay_sec: 10
  retention:
    type: count                  # count | days | size_mb
    value: 10
```

### Per-Instance Configuration

```yaml
# /var/lib/msm/instances/modded-forge/instance.yaml

name: modded-forge
display_name: "All the Mods 9 Server"
server_type: forge

source:
  plugin: curseforge
  config:
    api_key: ${CURSEFORGE_API_KEY}
    project_id: 715572
  source_url: https://www.curseforge.com/minecraft/modpacks/all-the-mods-9
  poll_interval_sec: 1800

jvm:
  args: "-Xmx12G -Xms8G -XX:+UseG1GC"

rcon:
  port: 25575
  password: ${MODDED_RCON_PASSWORD}

update:
  grace_period_sec: 600
  shutdown_timeout_sec: 120      # Modded servers take longer to save

health_check:
  method: log_pattern            # Override: forge logs differently
  initial_delay_sec: 30          # Forge takes longer to start
  retries: 10

backup:
  retention:
    type: days
    value: 30

webhook:
  url: ${DISCORD_WEBHOOK_URL}
  type: discord
  events:
    - update_started
    - update_success
    - update_failed
    - rollback
    - health_change
```

---

## 11. Notification Behavior

### Player Notifications (RCON / stdin)

The system communicates with running Minecraft servers via the RCON protocol (TCP-based remote console) to send in-game chat messages. The connection uses the host, port, and password configured per instance. If RCON authentication fails or the port is unreachable (server has RCON disabled), the system falls back to writing commands directly to the server process's standard input. If both methods fail, the notification is logged as a warning and the update proceeds. Player notification is best-effort and must never block the update pipeline.

Countdown reminders should be sent at configurable intervals during the grace period (e.g. at 5 minutes, 1 minute, and 30 seconds remaining). The message template is configurable per instance and supports placeholders for version and countdown.

### Admin Notifications (Webhook)

Webhook configuration is stored in the `instance_webhooks` table. Each instance has at most one webhook configuration. The `webhook_type` field determines how the payload is formatted:

- **discord** — uses Discord's embed format with color-coded severity (green for success, red for failure, yellow for rollback).
- **slack** — uses Slack's Block Kit format.
- **generic** — sends a raw JSON POST with a standardized MSM event payload.

Each notification includes the instance name, old and new version strings, duration, and error details when applicable. The `events` field controls which event types trigger a notification — the system only fires the webhook for events in this list.

On HTTP failure (non-2xx response or timeout), the system retries up to `retry_count` times with exponential backoff starting from `retry_delay_sec`. Webhook notifications are best-effort; failures are logged but never block or abort the update procedure. If `enabled` is false, all notifications are silently skipped.

---

## 12. Observability

### Logging

- All logs are written as structured JSON to standard output for capture by systemd journal.
- Each entry includes: timestamp (ISO 8601), level, component name, instance ID (when applicable), and message.
- Log level is configurable globally: `DEBUG`, `INFO`, `WARNING`, `ERROR`.
- Sensitive data (RCON passwords, API keys, database credentials, webhook URLs) must never appear in log output.

### Prometheus Metrics

The `/metrics` endpoint exposes the following in Prometheus exposition format:

| Metric | Type | Description |
|--------|------|-------------|
| `msm_instances_total` | Gauge | Total registered instances |
| `msm_instances_by_state` | Gauge | Instances per state. Labels: `state` |
| `msm_updates_total` | Counter | Update attempts. Labels: `instance`, `status` |
| `msm_update_duration_seconds` | Histogram | Update procedure duration |
| `msm_rollbacks_total` | Counter | Rollback count. Labels: `instance` |
| `msm_backups_size_bytes` | Gauge | Total backup storage. Labels: `instance` |
| `msm_health_checks_total` | Counter | Health checks. Labels: `instance`, `result` |
| `msm_api_requests_total` | Counter | API requests. Labels: `method`, `endpoint`, `status` |
| `msm_api_request_duration_seconds` | Histogram | API response latency |
| `msm_source_checks_total` | Counter | Source polls. Labels: `instance`, `plugin`, `result` |

---

## 13. Non-Functional Requirements

| ID | Requirement | Priority | Notes |
|----|-------------|----------|-------|
| NFR-01 | Service startup to API-ready in under 10 seconds | Should | |
| NFR-02 | Instance process isolation: failure of one must not crash or block others | Must | |
| NFR-03 | API read latency under 500ms at p99 under normal load | Should | |
| NFR-04 | All secrets (database password, RCON passwords, webhook URLs) must be resolvable from environment variables | Must | |
| NFR-05 | Installable via standard package manager. Ships systemd unit file and sample config | Should | |
| NFR-06 | Test suite with minimum 80% line coverage (unit + integration) | Should | |
| NFR-07 | Database migrations managed by a migration tool. Minor upgrades require zero downtime | Should | |
| NFR-08 | Graceful shutdown: on SIGTERM, drain in-flight updates to safe checkpoint, then exit | Must | |
| NFR-09 | Full version snapshot for a 10 GB directory completes in under 120 seconds on SSD | Should | Full snapshots are larger than world-only |
| NFR-10 | All blocking file I/O must not block the main event loop or API responsiveness | Must | |

---

## 14. Error Handling Strategy

Every operation follows a fail-safe principle: when in doubt, protect the instance data and alert the admin.

| Failure Scenario | Behavior | Recovery |
|------------------|----------|----------|
| Source poll fails | Log warning. Retry at next poll interval | Automatic (next cycle) |
| Download fails | Abort update. Status = failed. Webhook alert | Manual retry via API or next auto-poll |
| Snapshot backup fails (disk full) | Abort immediately. Never proceed without snapshot | Admin frees disk, retriggers |
| Server won't stop (runner timeout) | SIGTERM → 10s → SIGKILL. Log forced kill | Automatic. World may have unsaved chunks |
| File migration fails | Rollback: revert symlink, restore from snapshot | Automatic rollback |
| New server fails health check | Full rollback: stop new, restore snapshot, restart | Automatic. `blocked_version` set |
| Rollback itself fails | State = `failed`. Critical webhook alert. No retry | Manual admin intervention required |
| PostgreSQL unreachable | API returns 503. Running instances continue | Auto-reconnect with backoff |
| Webhook delivery fails | Log error. Retry per webhook config | Best-effort. Never blocks update |
| RCON connection fails | Fall back to stdin. If both fail, log and continue | Best-effort. Never blocks update |

---

## 15. Out of Scope (v1)

- Web dashboard UI (future phase; will consume the REST API).
- Resource management: CPU/RAM limits, cgroups, dynamic allocation by player count.
- Direct Minecraft console access via API (admin uses SSH).
- Multi-user access control or role-based permissions (single admin, no authentication).
- Windows or macOS support.
- Docker / container deployment (bare metal or VM only).
- Scheduled backups outside of the update cycle.
- Incremental/differential backups (v1 always does full version snapshots).
- Automatic mod dependency resolution or mod update management.
- WebSocket subscriptions for real-time state or log streaming.
- Custom user-defined Server Type Runners (only built-in runners: vanilla, paper, forge, fabric).

---

## 16. Resolved Design Decisions

| Question | Decision | Rationale |
|----------|----------|-----------|
| WebSocket subscriptions for real-time state/log streaming? | **No.** Polling is sufficient for v1. | Reduces complexity. WebSocket support can be added in v2 if needed. |
| Incremental copy (rsync) for migration step? | **No.** Full directory copy. | Simpler and more reliable. Acceptable performance for v1 instance sizes. |
| CurseForge API key handling? | **Global default with per-instance override.** | Global key in config.yaml, individual instances can override in their `source_config`. |
| Docker container support? | **No.** Bare metal / VM only in v1. | Avoids PID 1 / signal forwarding complexity for child Minecraft processes. |
| Lock file to prevent multiple MSM instances? | **No.** Trust the admin. | Single-admin use case. Unnecessary complexity. |
| `instance_metadata.mod_list` population? | **Auto-parse from modpack manifest on every update.** | Source plugins extract mod list from the downloaded artifact automatically. |
| REST API authentication? | **None.** API is not exposed publicly. | The API is accessed only from localhost or a private network. No auth overhead needed. |
| Custom user-defined Server Type Runners? | **No.** Built-in runners only in v1. | Vanilla, Paper, Forge, and Fabric cover all target server types. |
