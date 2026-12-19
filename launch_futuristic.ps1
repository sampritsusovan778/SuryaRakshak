# Launches the InfraRakshak-Solar Cyber-SCADA Frontend + FastAPI Engine Bridge
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$ApiPort = if ($env:INFRARAKSHAK_API_PORT) { $env:INFRARAKSHAK_API_PORT } else { "8000" }
$env:INFRARAKSHAK_API_PORT = $ApiPort

Write-Host "Starting InfraRakshak-Solar FastAPI Bridge on http://127.0.0.1:$ApiPort ..." -ForegroundColor Cyan
$ApiProc = Start-Process -FilePath "$Root\.venv\Scripts\uvicorn.exe" `
    -ArgumentList "api.main:app", "--host", "127.0.0.1", "--port", $ApiPort `
    -WorkingDirectory $Root -PassThru -WindowStyle Minimized

Write-Host "Starting Vite Cyber-SCADA Frontend on http://localhost:5173 ..." -ForegroundColor Cyan
$WebProc = Start-Process -FilePath "cmd.exe" `
    -ArgumentList "/c", "npm --prefix `"$Root\frontend`" run dev -- --port 5173" `
    -WorkingDirectory $Root -PassThru -WindowStyle Minimized

function Wait-Url([string]$Url, [int]$TimeoutSec = 45) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
            if ($resp.StatusCode -eq 200) { return $true }
        } catch {}
        Start-Sleep -Milliseconds 500
    }
    return $false
}

Write-Host "Waiting for FastAPI /api/health ..." -ForegroundColor DarkCyan
if (-not (Wait-Url "http://127.0.0.1:$ApiPort/api/health" 60)) {
    Write-Warning "FastAPI did not respond within 60s (PID $($ApiProc.Id))."
} else {
    Write-Host "FastAPI ready at http://127.0.0.1:$ApiPort" -ForegroundColor Green
}

Write-Host "Waiting for Vite frontend ..." -ForegroundColor DarkCyan
if (-not (Wait-Url "http://localhost:5173" 45)) {
    Write-Warning "Vite did not respond within 45s (PID $($WebProc.Id))."
} else {
    Write-Host "Frontend ready at http://localhost:5173" -ForegroundColor Green
    Start-Process "http://localhost:5173"
}

Write-Host ""
Write-Host "Backup Streamlit command: .\.venv\Scripts\streamlit.exe run app/dashboard.py --server.port 8501" -ForegroundColor Yellow
Write-Host "Running PIDs -> FastAPI: $($ApiProc.Id) | Vite: $($WebProc.Id)" -ForegroundColor Gray
