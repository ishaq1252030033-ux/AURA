<#
.SYNOPSIS
Creates a consistent, quiesced logical backup of AURA PostgreSQL data and uploaded files.
WARNING: Backup archives contain private user transcripts, preferences, documents, and experiment traces.
Store backups in an access-restricted location. Secrets (.env) are NOT embedded in metadata.json.
#>
[CmdletBinding()]
param(
    [string]$EnvFile = "infra/.env.deploy",
    [string]$OutputDir = "",
    [switch]$Https,
    [switch]$PortableOllama,
    [switch]$LeaveStopped
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

$TargetEnvPath = if ([System.IO.Path]::IsPathRooted($EnvFile)) { $EnvFile } else { Join-Path $RepoRoot $EnvFile }
if (-not (Test-Path $TargetEnvPath)) {
    throw "Env file not found: $TargetEnvPath"
}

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
$ComposeProject = if ($envVars.ContainsKey("COMPOSE_PROJECT_NAME")) { $envVars["COMPOSE_PROJECT_NAME"] } else { "aura_deploy" }

$Timestamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
$BackupRoot = if ($OutputDir) {
    if ([System.IO.Path]::IsPathRooted($OutputDir)) { $OutputDir } else { Join-Path $RepoRoot $OutputDir }
} else {
    Join-Path $RepoRoot "backups/aura-$ComposeProject-$Timestamp"
}
New-Item -ItemType Directory -Path $BackupRoot -Force | Out-Null

$ComposeArgs = @("--env-file", $TargetEnvPath, "-f", "infra/docker-compose.deploy.yml")
if ($Https) { $ComposeArgs += @("-f", "infra/docker-compose.https.yml") }
if ($PortableOllama) { $ComposeArgs += @("-f", "infra/docker-compose.portable-ollama.yml") }

Write-Host "[1/4] Ensuring PostgreSQL is running and quiescing api + worker for DB/upload consistency..."
& docker compose @ComposeArgs up -d postgres | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Failed to ensure postgres service is running." }

& docker compose @ComposeArgs stop api worker | Out-Null

try {
    $DumpPath = Join-Path $BackupRoot "database.dump"
    Write-Host "[2/4] Capturing logical PostgreSQL pg_dump (custom format)..."
    & cmd /c "docker compose $($ComposeArgs -join ' ') exec -T postgres pg_dump -U $PgUser -d $PgDb -Fc --no-owner --no-acl > `"$DumpPath`""
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $DumpPath) -or (Get-Item $DumpPath).Length -eq 0) {
        throw "pg_dump failed to write non-empty $DumpPath"
    }

    $UploadsTarPath = Join-Path $BackupRoot "uploads.tar.gz"
    Write-Host "[3/4] Archiving uploaded document storage volume..."
    $ArchiveCmd = "tar -czf /var/lib/aura/backups/uploads.tar.gz -C /var/lib/aura/uploads ."
    $BackupMount = "${BackupRoot}:/var/lib/aura/backups"
    & docker compose @ComposeArgs run --rm --no-deps --entrypoint sh -v $BackupMount api -c $ArchiveCmd
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $UploadsTarPath)) {
        throw "Failed to archive uploads volume to $UploadsTarPath"
    }

    Write-Host "[4/4] Writing non-secret backup metadata and SHA-256 checksums..."
    $DumpHash = (Get-FileHash -Path $DumpPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $UploadsHash = (Get-FileHash -Path $UploadsTarPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $RevOut = (& docker compose @ComposeArgs exec -T postgres psql -U $PgUser -d $PgDb -t -A -c "SELECT version_num FROM alembic_version LIMIT 1").Trim()

    $Meta = [ordered]@{
        backup_schema_version    = "aura-backup-v1.0.0"
        created_at_utc           = (Get-Date).ToUniversalTime().ToString("o")
        compose_project          = $ComposeProject
        database_name            = $PgDb
        alembic_revision         = $RevOut
        embedding_model_name     = $envVars["EMBEDDING_MODEL_NAME"]
        embedding_model_revision = $envVars["EMBEDDING_MODEL_REVISION"]
        ollama_active_model      = $envVars["OLLAMA_ACTIVE_MODEL"]
        sha256_database_dump     = $DumpHash
        sha256_uploads_tar       = $UploadsHash
        notes                    = "Contains private user data; reproducible model/HF caches excluded."
    }
    $MetaJson = $Meta | ConvertTo-Json -Depth 4
    [System.IO.File]::WriteAllText((Join-Path $BackupRoot "metadata.json"), $MetaJson, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "BACKUP_COMPLETE path=$BackupRoot alembic_revision=$RevOut"
} finally {
    if (-not $LeaveStopped) {
        Write-Host "Restarting api and worker after quiesced backup..."
        & docker compose @ComposeArgs start api worker | Out-Null
    }
}
