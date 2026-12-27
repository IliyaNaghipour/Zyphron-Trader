param(
    [string]$ServerHost = "root@5.78.61.83",
    [string]$RepoRoot = "c:\Users\Ilia.ng\Desktop\Trade Bot\pip-core-53"
)

$ErrorActionPreference = "Stop"
Set-Location $RepoRoot

Write-Host "1. Building Dashboard v2 production bundle..."
Push-Location "$RepoRoot\webapp"
npm.cmd run build
Pop-Location

Write-Host "2. Creating clean deployment archive (excluding .venv, node_modules, .env, data/*.db*)..."
$archive = "$env:TEMP\pip_core_53_v2_deploy.tar.gz"
if (Test-Path $archive) { Remove-Item -Force $archive }
tar -czf $archive `
    --exclude=".venv" `
    --exclude="webapp/node_modules" `
    --exclude="android-shell/node_modules" `
    --exclude="android-shell/android/.gradle" `
    --exclude="android-shell/android/app/build" `
    --exclude=".pytest_cache" `
    --exclude="__pycache__" `
    --exclude=".env" `
    --exclude="data/*.db*" `
    --exclude="logs" `
    .

Write-Host "3. Uploading archive to ${ServerHost}:/root/ ..."
scp $archive "${ServerHost}:/root/pip_core_53_v2_deploy.tar.gz"

Write-Host "4. Extracting, syncing uv, deploying /var/www/pip-webapp, and restarting pip-core.service..."
ssh $ServerHost "mkdir -p /root/pip-core-53 && rm -rf /root/pip-core-53/webapp/dist/assets/* /var/www/pip-webapp/assets/* && tar -xzf /root/pip_core_53_v2_deploy.tar.gz -C /root/pip-core-53 && rm -f /root/pip_core_53_v2_deploy.tar.gz && bash /root/pip-core-53/scripts/deploy_to_server.sh"
