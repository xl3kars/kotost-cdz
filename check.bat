@echo off
chcp 65001 >nul
title КотостьЦДЗ — проверка настроек
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8

if not exist .env (
    echo [ERROR] Файл .env не найден. Скопируй .env.example в .env и заполни BOT_TOKEN и AI_API_KEY.
    pause
    exit /b 1
)

if not exist .venv (
    echo Создаю окружение и ставлю зависимости...
    py -3.12 -m venv .venv 2>nul
    if errorlevel 1 py -3 -m venv .venv
    .venv\Scripts\python.exe -m pip install --upgrade pip
    .venv\Scripts\python.exe -m pip install -r requirements.txt
)

.venv\Scripts\python.exe -m bot.check %*
echo.
pause
