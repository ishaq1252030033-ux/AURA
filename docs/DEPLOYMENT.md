# AURA Deployment, Provisioning, Backup, & Rollback Runbook (Module 14)

This guide defines AURA's containerized deployment configurations, model provisioning, update/migration workflow, and quiesced backup/restore procedures.

> [!IMPORTANT]
> Always target `infra/docker-compose.deploy.yml` explicitly with `-f` and its isolated `--env-file`. Existing local development PostgreSQL (`infra/docker-compose.yml` on `127.0.0.1:5433`), legacy host PostgreSQL (`5432`), and legacy root `docker-compose.yml` / `.env` remain completely separate and untouched.

---

## 1. Deployment Topologies

### Configuration A — Local Deployment (Loopback HTTP Only)
- **Files**: `infra/docker-compose.deploy.yml` + `infra/.env.deploy` (from `infra/.env.deploy.example`)
- **Published host port**: **`127.0.0.1:8080`** ONLY (gateway container `web` running Caddy 2).
- **Internal services (zero published host ports)**:
  - `postgres` (`pgvector/pgvector:0.8.7-pg16`) → `aura_deploy_pgdata`
  - `migrate` (`aura-api:module14`, one-shot `python -m app.db.migrate_cli`)
  - `api` (`aura-api:module14`, `uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers`)
  - `worker` (`aura-api:module14`, canonical `python -m app.worker`, single replica / `OLLAMA_CONCURRENCY_LIMIT=1`)
- **Local HTTP cookie policy**: Uses explicit `AURA_ENV=development` and `AUTH_COOKIE_SECURE=false` bound strictly to `http://127.0.0.1:8080` / `http://localhost:8080` so loopback HTTP testing does not transmit `Secure`-only cookies while rejecting insecure production settings.
- **Host Ollama connectivity (Verified Supported Default — Containerized AURA API/worker using host Ollama)**: Windows host Ollama stays bound to `127.0.0.1:11434`; containers reach it safely via Docker Desktop `http://host.docker.internal:11434` (`extra_hosts: host-gateway`) without exposing Ollama on `0.0.0.0` or firewall interfaces.
- **Optional portable containerized Ollama (Containerized AURA API/worker using containerized Ollama — Compose-wired, live pull/inference UNVERIFIED on this host)**: Layer `infra/docker-compose.portable-ollama.yml` (`ollama/ollama:0.40.21@sha256:8079c3b9ed3c128e1eb2f5f59157f5ad895b7050eb8a9fcd4c06f496b282c3fd`, persistent `aura_deploy_ollama_data:/root/.ollama`, zero host ports) so BOTH `api` and `worker` receive `OLLAMA_BASE_URL=http://ollama:11434` instead of `host.docker.internal`. Runs on CPU by default; live containerized Ollama pull/inference remains unverified on this host due to `C:` drive disk limits (`~10.5 GB` free vs `3,312.3 MB` compressed image layers + `986 MB` `qwen2.5:1.5b` model), and GPU passthrough is unverified until explicitly configured and tested with NVIDIA Container Toolkit.

### Configuration B — HTTPS Deployment (TLS Termination + Secure Cookies)
- **Files**: `infra/docker-compose.deploy.yml` + `infra/docker-compose.https.yml` + `infra/.env.https` (from `infra/.env.https.example`)
- **Reverse Proxy**: Caddy 2 (`infra/proxy/Caddyfile.https`) terminating HTTPS (`:443`) using required `AURA_PUBLIC_HOST` and redirecting `:80` strictly to server-configured `{$AURA_PUBLIC_ORIGIN}{uri}` (`308`, preserving path, query string, and any non-default port while omitting `:443` when configured as `https://host`, never trusting the incoming `Host` header), setting HSTS + strict CSP + security headers, disabling SSE buffering (`flush_interval -1`), enforcing 15 MB request body ceiling, and forwarding `X-Forwarded-Proto: https`.
- **Production enforcement**: `AURA_ENV=production` **rejects** `AUTH_COOKIE_SECURE=false` (`Settings.validate_production_auth_secret`), requires a >=32-char non-placeholder `AUTH_SECRET_KEY`, trusts `X-Forwarded-For` ONLY from `TRUSTED_PROXY_CIDRS` (`172.28.0.0/24` by default), and publishes **zero** PostgreSQL, API, worker, or Ollama ports.

---

## 2. Explicit Bootstrap vs. Ordinary Startup (Windows PowerShell)

Ordinary service startup sets `EMBEDDING_LOCAL_FILES_ONLY=true` and never silently downloads models. Provision configuration, secrets, the pinned CPU embedding snapshot (`sentence-transformers/all-MiniLM-L6-v2` @ `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`), and Ollama models explicitly once:

```powershell
cd d:\AURA
powershell -ExecutionPolicy Bypass -File scripts/bootstrap_deploy.ps1 -EnvFile infra/.env.deploy
```

- **What bootstrap does**:
  1. Verifies Docker Engine + Compose v2.
  2. Creates `infra/.env.deploy` ONLY if missing (generates random `POSTGRES_PASSWORD` and `AUTH_SECRET_KEY` without printing them).
  3. Builds `aura-api:module14` (`python:3.13.1-slim-bookworm` + `uv==0.13.13` + CPU-only `torch 2.15.0+cpu` with zero NVIDIA/CUDA packages) and `aura-web:module14` (`node:24.24.0-alpine` build + `caddy:2.11.9-alpine`).
  4. Provisions `sentence-transformers/all-MiniLM-L6-v2` (`1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, ~90 MB) into `aura_deploy_hf_cache`.
  5. Verifies container-to-Ollama reachability and configured model (`qwen2.5:1.5b` `986,061,892` B; pass `-PullOllamaModels` if missing or `-PortableOllama` to configure `infra/docker-compose.portable-ollama.yml` targeting `http://ollama:11434`).

### One-Command Normal Start & Stop
```powershell
# Configuration A (Local HTTP + host Ollama default)
docker compose --env-file infra/.env.deploy -f infra/docker-compose.deploy.yml up -d

# Configuration A with Portable Containerized Ollama (Compose wiring verified; live pull/inference unverified on low-disk host)
docker compose --env-file infra/.env.deploy -f infra/docker-compose.deploy.yml -f infra/docker-compose.portable-ollama.yml up -d

# Configuration B (HTTPS override)
docker compose --env-file infra/.env.https -f infra/docker-compose.deploy.yml -f infra/docker-compose.https.yml up -d

# Stop containers cleanly without erasing volumes (30s grace period for worker/lease cleanup)
docker compose --env-file infra/.env.deploy -f infra/docker-compose.deploy.yml stop
```

---

## 3. Logs, Health & Readiness Checks
```powershell
docker compose --env-file infra/.env.deploy -f infra/docker-compose.deploy.yml ps
docker compose --env-file infra/.env.deploy -f infra/docker-compose.deploy.yml logs --tail 100 api worker web
Invoke-RestMethod http://127.0.0.1:8080/api/health
Invoke-RestMethod http://127.0.0.1:8080/api/health/ready | ConvertTo-Json -Depth 4
```
- `/api/health`: process liveness only (never blocks on PostgreSQL or Ollama).
- `/api/health/ready`: reports PostgreSQL connectivity + `pgvector` + Alembic revision, Ollama reachability + active model, CPU embedding snapshot presence, and `worker_heartbeats` status without auto-restarting services during temporary dependency outages.

---

## 4. Quiesced Backup & Restore

> [!CAUTION]
> Backups contain private user transcripts, preferences, uploaded documents, and experiment runs. Protect output folders cleanly. Model/embedding caches are reproducible via `bootstrap_deploy.ps1` and are intentionally excluded from logical backups.

### Create Consistent Quiesced Backup
Stops `api` and `worker` temporarily while `postgres` runs, takes `pg_dump -Fc` and `uploads.tar.gz`, computes SHA-256 checksums into `metadata.json` (no secrets), and restarts `api` + `worker`:
```powershell
cd d:\AURA
powershell -ExecutionPolicy Bypass -File scripts/backup_deploy.ps1 -EnvFile infra/.env.deploy
```

### Restore Into a Target Deployment (Verified on Isolated Target First)
```powershell
powershell -ExecutionPolicy Bypass -File scripts/restore_deploy.ps1 -BackupDir backups\<backup-folder> -EnvFile infra/.env.restore
```
*(Refuses to overwrite primary `aura_deploy` without `-Force`.)*

---

## 5. Application Updates, Rollback & Failure Recovery

### Rolling Forward (Application Update + Forward Migrations)
1. Take a quiesced backup (`scripts/backup_deploy.ps1`).
2. Build updated images and run migrations BEFORE starting app containers:
   ```powershell
   docker compose --env-file infra/.env.deploy -f infra/docker-compose.deploy.yml build api web
   docker compose --env-file infra/.env.deploy -f infra/docker-compose.deploy.yml up -d
   ```
   (`migrate` executes `python -m app.db.migrate_cli`; if migration fails, `api` and `worker` do not start.)

### Rollback Policy (Never Use Destructive Downgrades Universally)
- **Schema-compatible image rollback** (only code changed, no destructive schema drop): retag/deploy the prior `aura-api:<tag>` and `aura-web:<tag>` images and `up -d`.
- **Schema-incompatible rollback**: **restore the pre-upgrade quiesced backup** (`scripts/restore_deploy.ps1 -BackupDir ... -Force`) into a clean database schema rather than running destructive Alembic `downgrade` commands in production.

### Research Review Status Note
- **Dataset review** validates candidate cases, labels, and evidence before sealing a dataset release (permitting `validation` / `research` execution).
- **Answer-quality review** judges actual generated responses from a specific `Experiment`. No automated/manual experiment-judgment import workflow exists yet in Module 14; sealing a dataset NEVER marks experiment answers reviewed or populates rubric quality scores (`Pending human review`).

---

## 6. Pinned Registry Digests, Local Image IDs & Update Procedure

### Upstream Pinned Images (Multi-Arch Registry Index Digests)
| Role | Pinned Reference & Registry Index Digest | Observed Platforms (`docker buildx imagetools inspect`) |
| --- | --- | --- |
| API / Worker Base | `python:3.13.1-slim-bookworm@sha256:031ebf3cde9f3719d2db385233bcb18df5162038e9cda20e64e08f49f4b47a2f` | `linux/amd64` (`sha256:4888fbac...`), `linux/arm64/v8`, `linux/arm/v5`, `linux/arm/v7`, `linux/ppc64le`, `linux/s390x` |
| Web Build Base | `node:24.24.0-alpine@sha256:0b019592717d952c939500c73f855a8441f7b6d0b9ad4b4cdcaf086c7de477c4` | `linux/amd64` (`sha256:f20c1792...`), `linux/arm64/v8`, `linux/s390x` |
| Web Gateway | `caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0` | `linux/amd64` (`sha256:fc9cbc10...`), `linux/arm64/v8`, `linux/arm/v6`, `linux/arm/v7`, `linux/ppc64le`, `linux/riscv64`, `linux/s390x` |
| BuildKit Dockerfile Syntax | `docker/dockerfile:1.7@sha256:a57df69d0ea827fb7266491f2813635de6f17269be881f696fbfdf2d83dda33e` | Multi-arch BuildKit frontend |
| PostgreSQL + pgvector | `pgvector/pgvector:0.8.7-pg16@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f` (`647 MB`) | `linux/amd64` (`sha256:018b4a92...`), `linux/arm64` |
| Optional Portable Ollama | `ollama/ollama:0.40.21@sha256:8079c3b9ed3c128e1eb2f5f59157f5ad895b7050eb8a9fcd4c06f496b282c3fd` (`3,312.3 MB` compressed amd64 layers; live execution unverified on host) | `linux/amd64` (`sha256:0d86bde2...`), `linux/arm64` |

### Locally Built Service Images (Local Image IDs — Not Pushed Registry Digests)
- **`aura-api:module14`**: local image ID `sha256:a235b09ffcfd706730b2d3838f49c506b5104ce1eef5eec298b319291ad5ea18`, `python:3.13.1-slim-bookworm` + `uv==0.13.13`, non-root `uid=10001(aura)`, `torch==2.15.0+cpu` (`CUDA=False`, zero `nvidia-*`/`triton` packages).
- **`aura-web:module14`**: local image ID `sha256:1e383de89f8d6650dae149ec54934ce67d1ccec1eb20663a1c1e5a1828f27137` (`93.2 MB`), `node:24.24.0-alpine` builder + `caddy:2.11.9-alpine` gateway.

### Pinned Image Update Procedure
1. Resolve the target upstream version tag's multi-arch index digest via `docker buildx imagetools inspect <repo>:<tag>`.
2. Update the explicit `<repo>:<tag>@sha256:<digest>` literal in `apps/api/Dockerfile`, `apps/web/Dockerfile`, or `infra/docker-compose.deploy.yml` (never fall back to `:latest`).
3. Verify Caddy configs, rebuild `api` and `web`, and re-run `pytest tests/test_module14_deployment.py` plus gateway verification.

### Measured Frontend Bundle & Model Footprints
- **Frontend Production Bundle**: Entry chunk `dist/assets/index-CoP8uluF.js` = `490.24 kB` (`144.97 kB` gzip; down from `1,077.57 kB` / `298.45 kB` gzip), route-lazy `EvaluationPage-CLqsEAZj.js` (`73.31 kB`), dynamic `EvaluationChartsSection-Ct6v_AYG.js` (`443.79 kB` Recharts), `SettingsPage-DFZhBYKs.js` (`51.41 kB`), `DocumentsPage-C-Ap0-V5.js` (`23.73 kB`).
- **Model & Cache Footprints (Measured)**: Pinned CPU embedding snapshot `sentence-transformers/all-MiniLM-L6-v2` (`1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, `384d`); host Windows Ollama `127.0.0.1:11434` models `qwen2.5:1.5b` (`65ec06548149...`, `986,061,892` B) and `qwen2.5:3b` (`357c53fb659c...`, `1,929,912,432` B).
