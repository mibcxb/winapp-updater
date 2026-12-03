param(
    [string]$OutDir = "backups"
)

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$path = Join-Path $OutDir "winapp-$stamp.sql"

cmd /c "docker compose -f deploy/docker-compose.yml exec -T db pg_dump -U app -d app > `"$path`""
if ($LASTEXITCODE -ne 0) {
    throw "pg_dump failed with exit code $LASTEXITCODE"
}

Get-Item $path | Select-Object FullName, Length
