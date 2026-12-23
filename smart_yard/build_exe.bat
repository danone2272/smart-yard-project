@echo off
cd /d "%~dp0"
call .venv\Scripts\activate.bat
pip install pyinstaller
pyinstaller --noconfirm --windowed --name SmartYard ^
  --add-data "templates;templates" --add-data "static;static" ^
  --collect-all PySide6 --collect-all docx desktop.py
echo Готово: dist\SmartYard\SmartYard.exe
powershell -Command "Compress-Archive -Force -Path dist\SmartYard -DestinationPath dist\SmartYard.zip"
