# Database Migrations (Alembic)

Alembic reads `DATABASE_URL` dynamically from `app.core.config.get_settings()` (or `-x db_url=...` / `ALEMBIC_DATABASE_URL`). Migrations must be run explicitly during setup and never implicitly on every API request.

## PowerShell Migration Commands

Run from `d:\AURA\apps\api`:

### Upgrade to Head
```powershell
python -m uv run alembic upgrade head
```

### Show Current Revision
```powershell
python -m uv run alembic current
```

### Check Pending Revisions (Heads vs. Current & Autogenerate Drift)
```powershell
python -m uv run alembic heads
python -m uv run alembic current
python -m uv run alembic check
```

### Generate a Future Revision
```powershell
python -m uv run alembic revision --autogenerate -m "describe_schema_change"
```

### Rollback (Disposable Test Database Only)
> [!CAUTION]
> Never run `downgrade` against a development or production database containing data you wish to keep.
```powershell
$env:ALEMBIC_DATABASE_URL="postgresql+psycopg://aura_user:change_me_local_dev_password@127.0.0.1:5433/aura_test_db"
python -m uv run alembic downgrade base
Remove-Item Env:ALEMBIC_DATABASE_URL
```
