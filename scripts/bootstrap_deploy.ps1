<#
.SYNOPSIS
Explicitly provisions AURA deployment configuration, generated secrets (without printing them),
pinned CPU embedding cache volume, and Ollama model verification/pulling before ordinary startup.
#>
[CmdletBinding()]
param(
    [string]$EnvFile = "infra/.env.deploy",
    [switch]$Https,
    [switch]$SkipBuild,
    [switch]$PullOllamaModels,
    [switch]$PortableOllama
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

function New-RandomHex([int]$ByteCount = 32) {
    $bytes = New-Object byte[] $ByteCount
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    } finally {
        $rng.Dispose()
    }
    return ([System.BitConverter]::ToString($bytes)).Replace("-", "").ToLowerInvariant()
}

# 1. Prerequisites check
Write-Host "[1/5] Checking Docker Engine and Compose prerequisites..."
docker version | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Docker Engine is not reachable. Start Docker Desktop first." }
docker compose version | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Docker Compose v2 plugin is required." }

# 2. Create deployment env file only if missing; never overwrite existing secrets
$TargetEnvPath = if ([System.IO.Path]::IsPathRooted($EnvFile)) { $EnvFile } else { Join-Path $RepoRoot $EnvFile }
$TemplatePath = Join-Path $RepoRoot ($(if ($Https) { "infra/.env.https.example" } else { "infra/.env.deploy.example" }))

if (-not (Test-Path $TargetEnvPath)) {
    Write-Host "[2/5] Creating deployment env file from template (secrets generated silently)..."
    $content = Get-Content -Raw -Path $TemplatePath
    $pgPass = New-RandomHex 24
    $authSecret = New-RandomHex 32
    $content = $content.Replace("replace_with_generated_postgres_password", $pgPass)
    $content = $content.Replace("replace_with_generated_64_char_hex_secret", $authSecret)
    if ($PortableOllama) {
        $content = $content.Replace("OLLAMA_BASE_URL=http://host.docker.internal:11434", "OLLAMA_BASE_URL=http://ollama:11434")
    }
    $parent = Split-Path -Parent $TargetEnvPath
    if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    [System.IO.File]::WriteAllText($TargetEnvPath, $content, (New-Object System.Text.UTF8Encoding($false)))
} else {
    Write-Host "[2/5] Existing env file found at '$TargetEnvPath' — preserving existing configuration and secrets."
}

# Parse non-secret values from env file without echoing secrets
$envVars = @{}
foreach ($line in (Get-Content -Path $TargetEnvPath)) {
    $trimmed = $line.Trim()
    if ($trimmed -eq "" -or $trimmed.StartsWith("#")) { continue }
    $idx = $trimmed.IndexOf("=")
    if ($idx -gt 0) {
        $k = $trimmed.Substring(0, $idx).Trim()
        $v = $trimmed.Substring($idx + 1).Trim()
        $envVars[$k] = $v
    }
}

foreach ($reqKey in @("POSTGRES_PASSWORD", "AUTH_SECRET_KEY")) {
    $val = $envVars[$reqKey]
    if (-not $val -or $val.StartsWith("replace_with_")) {
        throw "Env file '$TargetEnvPath' still contains placeholder or empty value for $reqKey."
    }
}

$ComposeArgs = @("--env-file", $TargetEnvPath, "-f", "infra/docker-compose.deploy.yml")
if ($Https) { $ComposeArgs += @("-f", "infra/docker-compose.https.yml") }
if ($PortableOllama) { $ComposeArgs += @("-f", "infra/docker-compose.portable-ollama.yml") }

# 3. Build reproducible images
if (-not $SkipBuild) {
    Write-Host "[3/5] Building reproducible AURA API and web gateway images..."
    & docker compose @ComposeArgs build api web
    if ($LASTEXITCODE -ne 0) { throw "Docker image build failed." }
} else {
    Write-Host "[3/5] Skipping image build (-SkipBuild)."
}

# 4. Explicitly provision pinned CPU embedding snapshot into volume
$EmbModel = if ($envVars.ContainsKey("EMBEDDING_MODEL_NAME")) { $envVars["EMBEDDING_MODEL_NAME"] } else { "sentence-transformers/all-MiniLM-L6-v2" }
$EmbRev = if ($envVars.ContainsKey("EMBEDDING_MODEL_REVISION")) { $envVars["EMBEDDING_MODEL_REVISION"] } else { "1110a243fdf4706b3f48f1d95db1a4f5529b4d41" }
Write-Host "[4/5] Provisioning pinned CPU embedding snapshot ($EmbModel @ $EmbRev) into HF cache volume..."
$EmbScript = "import os; from sentence_transformers import SentenceTransformer; m = SentenceTransformer('$EmbModel', revision='$EmbRev', device='cpu', local_files_only=False); print('EMBEDDING_PROVISIONED dim=' + str(m.get_sentence_embedding_dimension()))"
& docker compose @ComposeArgs run --rm --no-deps -e EMBEDDING_LOCAL_FILES_ONLY=false api python -c $EmbScript
if ($LASTEXITCODE -ne 0) {
    throw "Failed to provision pinned embedding snapshot '$EmbModel' ($EmbRev)."
}

# 5. Check / provision Ollama models
$OllamaUrl = if ($PortableOllama) {
    "http://ollama:11434"
} elseif ($envVars.ContainsKey("OLLAMA_BASE_URL")) {
    $envVars["OLLAMA_BASE_URL"]
} else {
    "http://host.docker.internal:11434"
}
$ActiveModel = if ($envVars.ContainsKey("OLLAMA_ACTIVE_MODEL")) { $envVars["OLLAMA_ACTIVE_MODEL"] } else { "qwen2.5:1.5b" }
Write-Host "[5/5] Verifying container-to-Ollama connectivity ($OllamaUrl) and model '$ActiveModel'..."

if ($PortableOllama) {
    & docker compose @ComposeArgs up -d ollama
    if ($LASTEXITCODE -ne 0) { throw "Failed to start portable ollama container." }
    for ($i = 0; $i -lt 30; $i++) {
        & docker compose @ComposeArgs exec -T ollama ollama list 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { break }
        Start-Sleep -Seconds 1
    }
    if ($PullOllamaModels) {
        & docker compose @ComposeArgs exec -T ollama ollama pull $ActiveModel
        if ($LASTEXITCODE -ne 0) { throw "Failed to pull Ollama model '$ActiveModel' inside container." }
    }
}

$CheckPy = "import json, sys, urllib.request; url = '$OllamaUrl'.rstrip('/') + '/api/tags'; r = urllib.request.urlopen(url, timeout=5); data = json.loads(r.read().decode('utf-8')); names = {m.get('name') or m.get('model') for m in data.get('models', [])}; print('OLLAMA_REACHABLE models=' + ','.join(sorted(n for n in names if n))); sys.exit(0 if '$ActiveModel' in names else 3)"

& docker compose @ComposeArgs run --rm --no-deps -T api python -c $CheckPy
$rc = $LASTEXITCODE
if ($rc -eq 3 -and $PullOllamaModels -and -not $PortableOllama) {
    Write-Host "Pulling missing host Ollama model '$ActiveModel' via host CLI..."
    ollama pull $ActiveModel
    if ($LASTEXITCODE -ne 0) { throw "Failed to pull '$ActiveModel' on host Ollama." }
} elseif ($rc -ne 0) {
    Write-Warning "Ollama check returned exit code $rc. Verify host Ollama is running (e.g. OLLAMA_HOST=127.0.0.1:11434 ollama serve) or pass -PullOllamaModels / -PortableOllama."
    exit $rc
}

Write-Host "AURA deployment bootstrap complete. Start services with:"
Write-Host "  docker compose --env-file $EnvFile -f infra/docker-compose.deploy.yml $(if ($Https) { '-f infra/docker-compose.https.yml ' })$(if ($PortableOllama) { '-f infra/docker-compose.portable-ollama.yml ' })up -d"
