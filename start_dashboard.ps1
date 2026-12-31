# Start the SEHG-Core PhD Live HIL Runtime & Multi-Agent Telemetry Observatory
param(
    [string]$BindHost = "127.0.0.1",
    [int]$Port = 8765
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

$VenvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    Write-Error "Virtual environment not found at $VenvPy. Run .\reproduce_benchmark.ps1 first to bootstrap."
    exit 1
}

Write-Host "Starting SEHG-Core Runtime & Telemetry Observatory at http://${BindHost}:${Port} ..." -ForegroundColor Cyan
& $VenvPy "ui\live_dashboard.py" --host $BindHost --port $Port
