<#
.SYNOPSIS
Verifies checksums and restores a quiesced AURA backup (PostgreSQL + uploads) into a target deployment.
Use an isolated target -EnvFile during verification so existing data is never overwritten unintentionally.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$BackupDir,
    [string]$EnvFile = "infra/.env.deploy",
    [switch]$Https,
    [switch]$PortableOllama,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

$ResolvedBackup = if ([System.IO.Path]::IsPathRooted($BackupDir)) { $BackupDir } else { Join-Path $RepoRoot $BackupDir }
$MetaPath = Join-Path $ResolvedBackup "metadata.json"
$DumpPath = Join-Path $ResolvedBackup "database.dump"
$UploadsTarPath = Join-Path $ResolvedBackup "uploads.tar.gz"

foreach ($f in @($MetaPath, $DumpPath, $UploadsTarPath)) {
    if (-not (Test-Path $f)) { throw "Required backup artifact missing: $f" }
}

$Meta = Get-Content -Raw -Path $MetaPath | ConvertFrom-Json
Write-Host "[1/5] Verifying SHA-256 integrity of backup artifacts..."
$ActualDumpHash = (Get-FileHash -Path $DumpPath -Algorithm SHA256).Hash.ToLowerInvariant()
$ActualUploadsHash = (Get-FileHash -Path $UploadsTarPath -Algorithm SHA256).Hash.ToLowerInvariant()
if ($ActualDumpHash -ne $Meta.sha256_database_dump) {
    throw "Checksum mismatch on database.dump ($ActualDumpHash != $($Meta.sha256_database_dump))"
}
if ($ActualUploadsHash -ne $Meta.sha256_uploads_tar) {
    throw "Checksum mismatch on uploads.tar.gz ($ActualUploadsHash != $($Meta.sha256_uploads_tar))"
}

$TargetEnvPath = if ([System.IO.Path]::IsPathRooted($EnvFile)) { $EnvFile } else { Join-Path $RepoRoot $EnvFile }
if (-not (Test-Path $TargetEnvPath)) { throw "Target env file not found: $TargetEnvPath" }

$envVars = @{}
foreach ($line in (Get-Content -Path $TargetEnvPath)) {
    $trimmed = $line.Trim()
    if ($trimmed -eq "" -or $trimmed.StartsWith("#")) { continue }
    $idx = $trimmed.IndexOf("=")
    if ($idx -gt 0) {
        $envVars[$trimmed.Substring(0, $idx).Trim()] = $trimmed.Substring($idx + 1).Trim()
    }
}
$PgUser = if ($envVars.ContainsKey("POSTGRES_USER")) { $envVars["POSTGRES_USER"] } else { "aura_deploy_user" }
$PgDb = if ($envVars.ContainsKey("POSTGRES_DB")) { $envVars["POSTGRES_DB"] } else { "aura_deploy_db" }

if (-not $Force -and $envVars["COMPOSE_PROJECT_NAME"] -eq "aura_deploy") {
    throw "Refusing to overwrite primary 'aura_deploy' without -Force. Supply an isolated -EnvFile or pass -Force."
}

$ComposeArgs = @("--env-file", $TargetEnvPath, "-f", "infra/docker-compose.deploy.yml")
if ($Https) { $ComposeArgs += @("-f", "infra/docker-compose.https.yml") }
if ($PortableOllama) { $ComposeArgs += @("-f", "infra/docker-compose.portable-ollama.yml") }

Write-Host "[2/5] Stopping api/worker/web and ensuring postgres is healthy..."
& docker compose @ComposeArgs stop api worker web 2>$null | Out-Null
& docker compose @ComposeArgs up -d postgres | Out-Null
for ($i = 0; $i -lt 30; $i++) {
    & docker compose @ComposeArgs exec -T postgres pg_isready -U $PgUser -d $PgDb 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { break }
    Start-Sleep -Seconds 1
}

Write-Host "[3/5] Restoring PostgreSQL database '$PgDb' cleanly..."
# Ensure clean public schema with pgvector before pg_restore
$ResetSql = "DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public; CREATE EXTENSION IF NOT EXISTS vector;"
& docker compose @ComposeArgs exec -T postgres psql -U $PgUser -d $PgDb -c $ResetSql | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Failed to reset target schema for restore." }

& cmd /c "docker compose $($ComposeArgs -join ' ') exec -T postgres pg_restore -U $PgUser -d $PgDb --no-owner --no-acl < `"$DumpPath`""
if ($LASTEXITCODE -ne 0) { throw "pg_restore failed with exit code $LASTEXITCODE" }

Write-Host "[4/5] Restoring uploaded document binaries into /var/lib/aura/uploads..."
$RestoreFilesCmd = "rm -rf /var/lib/aura/uploads/* && tar -xzf /var/lib/aura/backups/uploads.tar.gz -C /var/lib/aura/uploads"
$BackupMount = "${ResolvedBackup}:/var/lib/aura/backups:ro"
& docker compose @ComposeArgs run --rm --no-deps --entrypoint sh -v $BackupMount api -c $RestoreFilesCmd
if ($LASTEXITCODE -ne 0) { throw "Failed to restore uploads archive." }

Write-Host "[5/5] Verifying forward migrations and bringing up restored services..."
& docker compose @ComposeArgs run --rm migrate
if ($LASTEXITCODE -ne 0) { throw "Migration verification after restore failed." }
& docker compose @ComposeArgs up -d
if ($LASTEXITCODE -ne 0) { throw "Failed to start restored services." }

Write-Host "RESTORE_COMPLETE target_db=$PgDb source_revision=$($Meta.alembic_revision)"
