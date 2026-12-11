# AURA Infrastructure (`infra/docker-compose.yml`)

Always target `d:\AURA\infra\docker-compose.yml` explicitly with `-f` so the preserved root-level prototype `d:\AURA\docker-compose.yml` is never invoked by mistake.

---

## Port Selection Note

Local host inspection showed `postgresql-x64-18` already listening on `127.0.0.1:5432` (without the `pgvector` extension installed).  
To avoid port collisions, the AURA Compose PostgreSQL service binds strictly to loopback on port **`5433`** by default (`127.0.0.1:${POSTGRES_PORT:-5433}:5432`).

---

## Services

- **`postgres`**: Pinned `pgvector/pgvector:0.8.7-pg16` with persistent named volume `aura_postgres_data` and `pg_isready` health check.
- **`ollama`** *(profile `ollama`, Module 4+)*: Containerized Ollama server bound to `127.0.0.1:11434`.

---

## Dedicated Environment File

Create and maintain `d:\AURA\infra\.env` (gitignored) from `d:\AURA\.env.example`.  
Both `docker compose --env-file d:\AURA\infra\.env -f d:\AURA\infra\docker-compose.yml ...` and the backend `Settings` loader (`apps/api/app/core/config.py`) read `d:\AURA\infra\.env`, leaving the preserved root prototype `d:\AURA\.env` untouched.

---

## PowerShell Service Commands

### Start PostgreSQL (`pgvector`)
```powershell
docker compose --env-file d:\AURA\infra\.env -f d:\AURA\infra\docker-compose.yml up -d postgres
```

### Check Service Status & Logs
```powershell
docker compose --env-file d:\AURA\infra\.env -f d:\AURA\infra\docker-compose.yml ps
docker compose --env-file d:\AURA\infra\.env -f d:\AURA\infra\docker-compose.yml logs --tail 50 postgres
```

### Stop Service (Preserves Data Volume)
Stopping or bringing down the container without `-v` **preserves** `aura_postgres_data`:
```powershell
docker compose --env-file d:\AURA\infra\.env -f d:\AURA\infra\docker-compose.yml stop postgres
# Or remove only the container/network while keeping the volume:
docker compose --env-file d:\AURA\infra\.env -f d:\AURA\infra\docker-compose.yml down
```

### Destroy Service AND Delete Data Volume (Destructive)
> [!CAUTION]
> Adding `-v` permanently deletes the `aura_postgres_data` volume and all stored database records.
```powershell
docker compose --env-file d:\AURA\infra\.env -f d:\AURA\infra\docker-compose.yml down -v
```

---

## Alternative: External PostgreSQL with `pgvector`

If Docker Desktop is unavailable and you install `pgvector` into an existing PostgreSQL instance, point `DATABASE_URL` in `.env` (or `apps/api/.env`) to that database and ensure the target role can run `CREATE EXTENSION IF NOT EXISTS vector;`:

```dotenv
DATABASE_URL=postgresql+psycopg://<user>:<password>@127.0.0.1:5432/aura_db
```
