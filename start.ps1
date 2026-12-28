$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
if (!(Test-Path .venv\Scripts\python.exe)) { throw "Run setup.ps1 first." }
& .\.venv\Scripts\python.exe -m uvicorn intellim.main:app --host 127.0.0.1 --port 8765
