param(
    [string]$ServerHost = "root@5.78.61.83",
    [string]$RepoRoot = "c:\Users\Ilia.ng\Desktop\Trade Bot\pip-core-53"
)

$ErrorActionPreference = "Stop"
Set-Location $RepoRoot

Write-Host "0. Running local preflight (PURITY_OK + fast acceptance tests)..."
$py = "$RepoRoot\.venv\Scripts\python.exe"
$pytest = "$RepoRoot\.venv\Scripts\pytest.exe"
@'
import ast, pathlib, sys
banned = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib", "TA-Lib", "sklearn", "pickle"}
bad = []
for root in ("core", "fundamental"):
    for p in pathlib.Path(root).rglob("*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name.split(".")[0] in banned:
                        bad.append((str(p), a.name.split(".")[0]))
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.split(".")[0] in banned:
                    bad.append((str(p), node.module.split(".")[0]))
if bad:
    print("PURITY_FAIL", bad)
    sys.exit(1)
print("PURITY_OK")
'@ | & $py -
if ($LASTEXITCODE -ne 0) { throw "Purity check failed" }

& $pytest -q tests/test_pip_core_53_upgrade.py tests/test_safe_defaults.py tests/test_daily_profit_target.py tests/test_structure_analyzer.py
if ($LASTEXITCODE -ne 0) { throw "Local preflight tests failed" }

Write-Host "1. Building Dashboard v2 production bundle..."
Push-Location "$RepoRoot\webapp"
npm.cmd run build
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "WebApp build failed" }
Pop-Location

Write-Host "2. Creating clean compact deployment archive (excluding .venv, node_modules, .env, data/*.db*, data/*.csv)..."
$archive = "$env:TEMP\pip_core_53_v4_deploy.tar.gz"
if (Test-Path $archive) { Remove-Item -Force $archive }
tar -czf $archive `
    --exclude=".git" `
    --exclude=".venv" `
    --exclude="webapp/node_modules" `
    --exclude="android-shell/node_modules" `
    --exclude="android-shell/android/.gradle" `
    --exclude="android-shell/android/app/build" `
    --exclude=".pytest_cache" `
    --exclude="__pycache__" `
    --exclude=".env" `
    --exclude="data/*.db*" `
    --exclude="data/*.csv" `
    --exclude="data/*.tmp" `
    --exclude="data/backups" `
    --exclude="logs" `
    .
if ($LASTEXITCODE -ne 0) { throw "tar archive creation failed" }
$sizeMb = [math]::Round((Get-Item $archive).Length / 1MB, 2)
Write-Host "Archive size: $sizeMb MB"

Write-Host "3. Uploading archive to ${ServerHost}:/root/ ..."
scp $archive "${ServerHost}:/root/pip_core_53_v4_deploy.tar.gz"
if ($LASTEXITCODE -ne 0) { throw "scp upload failed" }

Write-Host "4. Extracting, backing up SQLite, seeding V4 policies, deploying /var/www/pip-webapp, and restarting pip-core.service..."
ssh $ServerHost "mkdir -p /root/pip-core-53 && rm -rf /root/pip-core-53/webapp/dist/assets/* /var/www/pip-webapp/assets/* && tar -xzf /root/pip_core_53_v4_deploy.tar.gz -C /root/pip-core-53 && rm -f /root/pip_core_53_v4_deploy.tar.gz && sed -i 's/\r$//' /root/pip-core-53/scripts/*.sh && bash /root/pip-core-53/scripts/deploy_to_server.sh"
if ($LASTEXITCODE -ne 0) { throw "Remote deploy script failed" }
