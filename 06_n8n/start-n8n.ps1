# Starts what the n8n version of the sweep needs on this computer: the step service (the no-model steps,
# port 8765) and the free mock Claude API (port 8792). If n8n is not already running, it starts n8n too,
# with npx n8n.
#
#   pwsh -File "06_n8n\start-n8n.ps1"        (from the project folder)
#
# Ctrl+C stops the two helpers (and n8n, if this script started it).
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$root = Split-Path $here -Parent
$py = Join-Path $root '.venv\Scripts\python.exe'

function Test-Up([string]$url) {
    try { Invoke-WebRequest -UseBasicParsing $url -TimeoutSec 2 | Out-Null; return $true } catch { return $false }
}

$steps = Start-Process $py -ArgumentList "`"$(Join-Path $here 'step_server.py')`"" -PassThru -WindowStyle Minimized
$mock = Start-Process $py -ArgumentList "`"$(Join-Path $here 'mock_server.py')`"" -PassThru -WindowStyle Minimized
Write-Host 'Step service: http://127.0.0.1:8765   Mock Claude: http://127.0.0.1:8792'
try {
    if (Test-Up 'http://localhost:5678/healthz') {
        Write-Host 'n8n is already running: http://localhost:5678   The sweep form: http://localhost:5678/form/job-sweep'
        Write-Host 'Leave this window open while you run sweeps. Ctrl+C stops the two helpers.'
        Wait-Process -Id $steps.Id
    }
    else {
        $env:N8N_LISTEN_ADDRESS = '127.0.0.1'      # only this computer can open it
        $env:N8N_DIAGNOSTICS_ENABLED = 'false'      # no usage data sent to n8n
        Write-Host 'Starting n8n (npx n8n). Then open http://localhost:5678 and the form at /form/job-sweep'
        npx --yes n8n
    }
}
finally {
    Stop-Process -Id $steps.Id, $mock.Id -ErrorAction SilentlyContinue
}
