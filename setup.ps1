$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
git submodule update --init --recursive --depth 1
if ($LASTEXITCODE) {throw "Submodule checkout failed"}
uv venv --allow-existing --python 3.13 .venv
if ($LASTEXITCODE) {throw "Virtual environment failed"}
uv pip install --python .venv\Scripts\python.exe -r requirements-saas.lock
if ($LASTEXITCODE) {throw "Python dependencies failed"}
npm.cmd ci --ignore-scripts --omit=optional --no-audit --no-fund
if ($LASTEXITCODE) {throw "Node dependencies failed"}
$llamaVersion=(Get-Content package.json -Raw | ConvertFrom-Json).dependencies.'node-llama-cpp'
npm.cmd install --prefix . --no-save --ignore-scripts --omit=optional --no-audit --no-fund "@node-llama-cpp/win-x64@$llamaVersion"
if ($LASTEXITCODE) {throw "Local model runtime setup failed"}
npm.cmd run build
if ($LASTEXITCODE) {throw "Connector compilation failed"}
& .\.venv\Scripts\python.exe scripts\prepare.py
if ($LASTEXITCODE) {throw "ChurnGuard extraction failed"}
