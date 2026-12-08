@echo off
rem Build GerberViewer.exe (PyInstaller) and its installer (Inno Setup 6).
rem Run from the project root, with the .venv set up (see README).
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo .venv not found - create it and install requirements first.
    exit /b 1
)

echo [1/3] Icon
".venv\Scripts\python.exe" tools\make_icon.py || exit /b 1

echo [2/3] PyInstaller
".venv\Scripts\python.exe" -m pip install --quiet pyinstaller || exit /b 1
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean gerber_viewer.spec || exit /b 1

echo [3/3] Inno Setup
set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
    echo Inno Setup 6 not found - the app is built in dist\GerberViewer
    exit /b 1
)
"%ISCC%" /Q installer\GerberViewer.iss || exit /b 1

echo.
echo Done:
echo   dist\GerberViewer\GerberViewer.exe
dir /b dist\installer\*.exe
endlocal
