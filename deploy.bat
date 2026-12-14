@echo off
chcp 65001 >nul
title КотостьЦДЗ — деплой на Render
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8

if not exist .env (
    echo [ERROR] Файл .env не найден. Скопируй .env.example в .env и заполни BOT_TOKEN, AI_API_KEY, HF_TOKEN, RENDER_API_KEY.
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

.venv\Scripts\python.exe deploy_render.py %*
echo.
pause
