@echo off
rem Starts the shell app (game on the left, chat on the right). First run installs Electron into app\node_modules.
cd /d "%~dp0"
if not exist "node_modules\electron\dist\electron.exe" (
  call npm install --no-audit --no-fund || exit /b 1
  rem Electron 45 has no install script: its binary is fetched by this step
  node node_modules\electron\install.js || exit /b 1
)
start "" "node_modules\electron\dist\electron.exe" .
