@echo off
title LIORA AGENT
cd /d "%~dp0"

where node >nul 2>nul
if errorlevel 1 goto no_node
node -e "var p=process.versions.node.split('.').map(Number); if(p[0]<18){process.exit(1)}"
if errorlevel 1 goto old_node

if exist node_modules\jimp\package.json if exist tools\browser\node_modules\playwright-core\package.json goto run
echo.
echo First run or modules missing: installing. Please wait 1-3 minutes...
call npm install --ignore-scripts --no-audit --no-fund
if not exist tools\browser\node_modules\playwright-core\package.json (
  echo.
  echo Browser module ^(playwright-core^) is missing: installing it too...
  call npm install --prefix tools\browser --no-audit --no-fund
)
if exist node_modules\jimp\package.json goto run
echo.
echo [WARN] Modules were not fully installed.
echo Reasons: no internet, or antivirus blocks npm.
echo I will try to start the agent anyway. If it stops right after -
echo screenshot this window and send it to me.
if not exist tools\browser\node_modules\playwright-core\package.json (
  echo [WARN] Browser module was not installed either. The agent still runs:
  echo say "обнови браузер" in the chat later and it will install itself.
)

:run
rem Сертификат НУЦ Минцифры (обязателен для ГигаЧата/Сбера): Node читает
rem NODE_EXTRA_CA_CERTS только при старте процесса — подключаем ДО node.
if exist certs\mincifry_ca.pem set "NODE_EXTRA_CA_CERTS=%~dp0certs\mincifry_ca.pem"
echo.
echo LIORA agent: http://localhost:8734
echo Keep this window OPEN while you use the agent.
echo If the agent stops - this window shows the reason. Take a screenshot and send it to me.
echo Full log file: data\server.log
echo.
start "" cmd /c "timeout /t 3 /nobreak >nul & start http://localhost:8734"
node server.js
echo.
echo ============================================================
echo [LIORA STOPPED] The reason is shown above this line.
echo Take a screenshot of this window and send it to me.
echo ============================================================
pause
exit /b 0

:no_node
echo.
echo [ERROR] Node.js is not installed or not found.
echo Install the LTS version from https://nodejs.org and run START.bat again.
echo.
pause
exit /b 1

:old_node
echo.
echo [ERROR] Node.js 18 or newer is required. Please update: https://nodejs.org
echo.
pause
exit /b 1
