@echo off
chcp 65001 >nul
cd /d "%~dp0"
python --version >nul 2>nul
if errorlevel 1 (
  echo 没找到 Python，请先安装 Python 3.10+ 并勾选 Add to PATH。
  pause
  exit /b 1
)
python tools\collect_market.py
echo.
pause
