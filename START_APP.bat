@echo off
title LIORA APP
cd /d "%~dp0"

where node >nul 2>nul
if errorlevel 1 goto no_node

echo.
echo [1/5] Проверяю модули сервера (ставятся один раз, ~1-3 минуты)...
if exist node_modules\jimp\package.json goto electron
call npm install --ignore-scripts --no-audit --no-fund
if not exist node_modules\jimp\package.json echo [WARN] Модули сервера не установились — проверь интернет и запусти START_APP.bat ещё раз.

:electron
echo [2/5] Проверяю модули приложения (Electron ставится один раз, ~1-3 минуты)...
if exist desktop\node_modules\electron\package.json goto browser
pushd desktop
call npm install --no-audit --no-fund
popd
if not exist desktop\node_modules\electron\package.json (
  echo [WARN] Electron не установился — проверь интернет и запусти START_APP.bat ещё раз.
)

:browser
echo [3/5] Проверяю модуль браузера (playwright-core, ставится один раз)...
if exist tools\browser\node_modules\playwright-core\package.json goto voice
call npm install --prefix tools\browser --no-audit --no-fund
if not exist tools\browser\node_modules\playwright-core\package.json (
  echo [WARN] Модуль браузера не установился — скажи Ліоре «обнови браузер» позже, она поставит сама; остальное работает.
)

:voice
echo [4/5] Проверяю голосовой модуль Python (faster-whisper, sounddevice, pyautogui)...
where python >nul 2>nul
if errorlevel 1 goto nopy
python -c "import faster_whisper, sounddevice, pyautogui" >nul 2>nul
if errorlevel 1 (
  echo   Ставлю модули голоса — это один раз, пара минут...
  python -m pip install --quiet -r tools\requirements_voice.txt
  python -c "import faster_whisper, sounddevice, pyautogui" >nul 2>nul
  if errorlevel 1 echo [WARN] Модули голоса не встали: голос не заработает, остальное будет работать. Скриншот консоли покажи владельцу.
) else (
  echo   Голосовые модули уже на месте.
)

:run
echo [5/5] Запускаю Ліору...
rem Сертификат НУЦ Минцифры (ГигаЧат): подключаю до старта node.
if exist certs\mincifry_ca.pem set "NODE_EXTRA_CA_CERTS=%~dp0certs\mincifry_ca.pem"
set ELECTRON_DISABLE_SECURITY_WARNINGS=1
call node desktop\node_modules\electron\cli.js desktop
echo.
echo [LIORA APP ЗАКРЫЛАСЬ] Причина выше. Окно можно закрыть — приложение свернётся в трей.
pause
exit /b 0

:nopy
echo [WARN] Python не найден: голос и управление мышью работать не будут.
echo Установи Python с python.org (галочка "Add to PATH" при установке) и запусти START_APP.bat ещё раз.
goto run

:no_node
echo [ERROR] Node.js не найден. Установи LTS с https://nodejs.org и запусти снова.
pause
exit /b 1
