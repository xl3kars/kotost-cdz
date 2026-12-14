@echo off
chcp 65001 >nul
title КотостьЦДЗ
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set "CLOUD_URL=https://kotost-cdz.onrender.com/health"

if not exist .env (
    echo [ERROR] Файл .env не найден. Скопируй .env.example в .env и заполни BOT_TOKEN и AI_API_KEY.
    pause
    exit /b 1
)

if /I "%~1"=="--force" goto run

echo Проверяю, не работает ли бот уже в облаке...
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri '%CLOUD_URL%' -TimeoutSec 20; if ($r.StatusCode -eq 200) { exit 0 } } catch {}; exit 1"
if %errorlevel%==0 (
    echo.
    echo [OK] Бот уже работает в облаке 24/7: @kotostcdz_bot
    echo Открой Telegram и напиши /start. Компьютер можно выключать.
    echo.
    echo Локальный запуск сейчас не нужен: два экземпляра конфликтуют,
    echo и Telegram перестаёт отвечать на /start.
    echo.
    echo Если нужен именно локальный запуск для разработки:
    echo   1^) останови Render-сервис в дашборде;
    echo   2^) запусти run-local.bat.
    echo.
    pause
    exit /b 0
)

:run
if not exist .venv (
    echo [1/2] Создаю виртуальное окружение...
    py -3.12 -m venv .venv 2>nul
    if errorlevel 1 py -3 -m venv .venv
    .venv\Scripts\python.exe -m pip install --upgrade pip
    echo [2/2] Устанавливаю зависимости...
    .venv\Scripts\python.exe -m pip install -r requirements.txt
)

:loop
echo.
echo === Запуск КотостьЦДЗ ===
.venv\Scripts\python.exe -m bot.main
set "CODE=%errorlevel%"
if "%CODE%"=="2" (
    echo.
    echo [STOP] Обнаружен конфликт: другой экземпляр бота уже получает сообщения.
    echo Останови Render-сервис или локальный процесс и запусти снова.
    pause
    exit /b 2
)
echo.
echo Бот остановился (код %CODE%). Перезапуск через 5 секунд...
timeout /t 5 >nul
goto loop
