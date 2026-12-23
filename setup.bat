
@echo off
chcp 65001 > nul
title Smart Yard - Setup

echo =================================
echo       SMART YARD INSTALLER
echo =================================

python --version
if errorlevel 1 (
    echo Python is not installed!
    pause
    exit /b 1
)

echo.
echo Creating virtual environment...
python -m venv .venv

if errorlevel 1 (
    echo Failed to create virtual environment.
    pause
    exit /b 1
)

echo.
echo Installing dependencies...
call .venv\Scripts\python.exe -m pip install --upgrade pip

call .venv\Scripts\python.exe -m pip install -r requirements.txt

if errorlevel 1 (
    echo Dependency installation failed!
    pause
    exit /b 1
)

echo.
echo Installation completed successfully!
pause
