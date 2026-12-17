# Creates (or rebuilds) a private, password-less PostgreSQL cluster for the offline
# evaluation and restores a catalog dump into it. Listens on localhost only.
#
#   .\scripts\setup_eval_db.ps1 -Dump ..\SeriesArchitect_archive\full_backu.sql
#
# Then point the app at it for the evaluation run (env vars override .env):
#   $env:DB_HOST="localhost"; $env:DB_PORT="5440"; $env:DB_USER="postgres"; $env:DB_PASS=""
#   series-eval run --label baseline
param(
    [Parameter(Mandatory = $true)][string]$Dump,
    [string]$PgBin = "C:\Program Files\PostgreSQL\17\bin",
    [int]$Port = 5440,
    [string]$DbName = "series_architect"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$data = Join-Path $root ".evaldb\data"
$log = Join-Path $root ".evaldb\server.log"

if (-not (Test-Path $data)) {
    & "$PgBin\initdb.exe" -D $data -U postgres --auth=trust -E UTF8 --locale=C | Out-Null
}
& "$PgBin\pg_ctl.exe" -D $data status | Out-Null
if ($LASTEXITCODE -ne 0) {
    # Run this script directly, without piping its output: the server inherits the
    # console handles, so a pipe reading this script never closes.
    & "$PgBin\pg_ctl.exe" -D $data -o "-p $Port -c listen_addresses=localhost" -l $log -w start
}

& "$PgBin\dropdb.exe" -h localhost -p $Port -U postgres --if-exists $DbName
& "$PgBin\createdb.exe" -h localhost -p $Port -U postgres $DbName
& "$PgBin\psql.exe" -h localhost -p $Port -U postgres -d $DbName -q -v ON_ERROR_STOP=1 -f $Dump | Out-Null

# Older dumps predate these columns; the engine selects them, so make sure they exist.
# (No pgvector locally: embedding stays empty text, same as an unembedded catalog.)
& "$PgBin\psql.exe" -h localhost -p $Port -U postgres -d $DbName -q -c `
    "ALTER TABLE series ADD COLUMN IF NOT EXISTS vote_average double precision, ADD COLUMN IF NOT EXISTS embedding text"

& "$PgBin\psql.exe" -h localhost -p $Port -U postgres -d $DbName -At -c "SELECT COUNT(*) || ' series restored' FROM series"
Write-Host "Stop it later with: & `"$PgBin\pg_ctl.exe`" -D `"$data`" stop"
