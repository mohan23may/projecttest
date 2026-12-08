# Runs the whole console on this Windows computer: upload data, fine-tune a Qwen model for real (on your NVIDIA GPU if
# you have one, else the CPU), evaluate, approve, deploy and chat with it, all in the browser.
#
#   powershell -ExecutionPolicy Bypass -File scripts\run-local.ps1          # from the repository folder
#   powershell -ExecutionPolicy Bypass -File scripts\run-local.ps1 -Cpu     # never install the CUDA build of PyTorch
#
# Needs Python 3.10-3.13 and Node.js 20 or later. The first run installs everything (PyTorch is about 2.5 GB with
# CUDA) into .venv-local and web\node_modules; later runs start in seconds. Your data, jobs and adapters are kept in
# local-data\ and never leave this computer, except the model download from Hugging Face.
param([switch]$Cpu, [int]$ApiPort = 8000, [int]$WebPort = 3000)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Venv = Join-Path $Root ".venv-local"
$Py = Join-Path $Venv "Scripts\python.exe"
$Data = Join-Path $Root "local-data"
New-Item -ItemType Directory -Force -Path $Data | Out-Null

if (-not (Get-Command node -ErrorAction SilentlyContinue)) { throw "Node.js is not installed. Get the LTS version from https://nodejs.org and run this again." }

if (-not (Test-Path $Py)) {
    Write-Host "== Creating the Python environment (.venv-local)" -ForegroundColor Cyan
    if (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv $Venv } else { python -m venv $Venv }
    & $Py -m pip install --upgrade pip
    if (-not $Cpu -and (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
        Write-Host "== NVIDIA GPU found: installing PyTorch with CUDA" -ForegroundColor Cyan
        & $Py -m pip install torch --index-url https://download.pytorch.org/whl/cu128
    }
    Write-Host "== Installing the API and the trainer" -ForegroundColor Cyan
    & $Py -m pip install -r api\requirements.txt -r examples\qwen-finetune\requirements.txt
    if ($LASTEXITCODE -ne 0) { Remove-Item -Recurse -Force $Venv; throw "pip install failed; see the messages above." }
}
& $Py -c "import torch; print('PyTorch', torch.__version__, '| GPU:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none, training runs on the CPU')"

if (-not (Test-Path "web\node_modules")) {
    Write-Host "== Installing the web console" -ForegroundColor Cyan
    Push-Location web; npm install; Pop-Location
}

$env:AUTH_MODE = "mock"
$env:STORAGE_ADAPTER = "local"; $env:TRAINING_ADAPTER = "local"; $env:SERVING_ADAPTER = "local"; $env:GATEWAY_ADAPTER = "local"
$env:LOCAL_DATA_DIR = $Data
$env:DATABASE_URL = "sqlite:///" + ($Data -replace "\\", "/") + "/console.db"
$env:PUBLIC_API_URL = "http://localhost:$ApiPort"
$env:CORS_ORIGINS = "http://localhost:$WebPort"
$env:COLLECT_INTERVAL = "60"
$env:NEXT_PUBLIC_API_URL = "http://localhost:$ApiPort"
$env:PYTHONUTF8 = "1"

Write-Host "== Starting the API on port $ApiPort (log: local-data\api.log)" -ForegroundColor Cyan
$api = Start-Process -FilePath $Py -ArgumentList "-m", "uvicorn", "app.main:app", "--port", "$ApiPort" -WorkingDirectory (Join-Path $Root "api") `
    -RedirectStandardOutput (Join-Path $Data "api.log") -RedirectStandardError (Join-Path $Data "api.err.log") -PassThru -NoNewWindow
& $Py scripts\local_setup.py --api "http://localhost:$ApiPort"
if ($LASTEXITCODE -ne 0) { Stop-Process -Id $api.Id -Force; Get-Content (Join-Path $Data "api.err.log") -Tail 30; exit 1 }

Write-Host "== Starting the web console on port $WebPort (log: local-data\web.log)" -ForegroundColor Cyan
$web = Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "npx next dev -p $WebPort" -WorkingDirectory (Join-Path $Root "web") `
    -RedirectStandardOutput (Join-Path $Data "web.log") -RedirectStandardError (Join-Path $Data "web.err.log") -PassThru -NoNewWindow
Start-Sleep -Seconds 6
Start-Process "http://localhost:$WebPort"

Write-Host ""
Write-Host "The console is at http://localhost:$WebPort" -ForegroundColor Green
Write-Host "Sign in as dev@harbourbank.test, open the project my-lab, and follow the six steps at the top of the page."
Write-Host "Press Enter here to stop everything."
Read-Host | Out-Null
taskkill /T /F /PID $web.Id 2>$null | Out-Null
taskkill /T /F /PID $api.Id 2>$null | Out-Null
Write-Host "Stopped. Your data is in $Data"
