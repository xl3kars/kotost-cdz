@echo off
chcp 65001 >nul
title КотостьЦДЗ (локально)
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8

echo.
echo ВНИМАНИЕ: локальный запуск нужен только для разработки.
echo Если бот работает на Render, Telegram будет конфликтовать:
echo оба экземпляра не смогут получать сообщения, и /start не ответит.
echo.
echo Перед запуском останови Render-сервис:
echo https://dashboard.render.com/web/srv-dcfcccnf3r2c738e40ag
echo.
pause
call "%~dp0run.bat" --force
