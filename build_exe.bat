@echo off
REM Builds a single portable Chartbeat.exe in the "dist" folder.
REM Needs Python 3.9+ on PATH (python.org - tick "Add python.exe to PATH").
where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python was not found on PATH.
    pause
    exit /b 1
)
python -m pip install -r requirements.txt || (echo [ERROR] pip install failed & pause & exit /b 1)
python -m PyInstaller --onefile --windowed --icon assets/icon.ico --name Chartbeat chartbeat_gui.py || (echo [ERROR] build failed & pause & exit /b 1)
echo.
echo Done! Chartbeat.exe is in the "dist" folder.
pause
