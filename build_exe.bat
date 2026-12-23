@echo off
chcp 65001 >nul
setlocal EnableExtensions

cd /d "%~dp0"

set "ROOT_DIR=%~dp0"
set "VENV_DIR=%ROOT_DIR%.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
set "VENV_PYINSTALLER=%VENV_DIR%\Scripts\pyinstaller.exe"

rem Lock PyInstaller cache, pip cache, and temp dir to D-drive project folder
set "PYINSTALLER_CONFIG_DIR=%ROOT_DIR%.pyinstaller_cache"
set "PIP_CACHE_DIR=%ROOT_DIR%.pip_cache"
set "TEMP=%ROOT_DIR%.build_tmp"
set "TMP=%ROOT_DIR%.build_tmp"

if not exist "%PYINSTALLER_CONFIG_DIR%" mkdir "%PYINSTALLER_CONFIG_DIR%"
if not exist "%PIP_CACHE_DIR%" mkdir "%PIP_CACHE_DIR%"
if not exist "%TEMP%" mkdir "%TEMP%"

rem Isolate pip config inside D-drive cache to avoid broken global pip.ini
set "PIP_CONFIG_FILE=%PIP_CACHE_DIR%\pip.ini"
if not exist "%PIP_CONFIG_FILE%" type nul > "%PIP_CONFIG_FILE%"

echo ============================================================
echo   WenjuanXing-AUTO V4 Windows EXE Build Script
echo   Project Dir: %ROOT_DIR%
echo   Cache Dir  : %PYINSTALLER_CONFIG_DIR%
echo ============================================================

rem Step 1: Create isolated .venv in project directory if missing
if not exist "%VENV_PY%" (
    echo [1/4] Creating isolated virtual environment .venv ...
    py -m venv "%VENV_DIR%"
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv. Please ensure Python 3 and py launcher are installed.
        goto :fail
    )
) else (
    echo [1/4] Existing .venv found, skipping creation.
)

rem Step 2: Install all dependencies into project .venv
echo [2/4] Installing dependencies from requirements.txt into .venv ...
"%VENV_PY%" -m pip install -r "%ROOT_DIR%requirements.txt"
if errorlevel 1 (
    echo [ERROR] Failed to install Python dependencies.
    goto :fail
)

rem Step 3: Build standalone onefile console EXE with PyInstaller
echo [3/4] Building WenjuanXing-AUTO.exe with PyInstaller ...
"%VENV_PYINSTALLER%" --noconfirm --clean --onefile --console --name WenjuanXing-AUTO --collect-all playwright --collect-all webview --add-data "%ROOT_DIR%assets;assets" "%ROOT_DIR%main.py"
if errorlevel 1 (
    echo [ERROR] PyInstaller build failed.
    goto :fail
)

rem Step 4: Assemble distributable release folder
echo [4/4] Assembling release\ directory ...
set "RELEASE_DIR=%ROOT_DIR%release"
if exist "%RELEASE_DIR%" rmdir /s /q "%RELEASE_DIR%"
mkdir "%RELEASE_DIR%"
mkdir "%RELEASE_DIR%\assets"

copy /y "%ROOT_DIR%dist\WenjuanXing-AUTO.exe" "%RELEASE_DIR%\WenjuanXing-AUTO.exe" >nul
if errorlevel 1 (
    echo [ERROR] Failed to copy WenjuanXing-AUTO.exe.
    goto :fail
)

if exist "%ROOT_DIR%config.example.json" (
    copy /y "%ROOT_DIR%config.example.json" "%RELEASE_DIR%\config.example.json" >nul
)

if exist "%ROOT_DIR%config.json" (
    copy /y "%ROOT_DIR%config.json" "%RELEASE_DIR%\config.json" >nul
) else if exist "%ROOT_DIR%config.example.json" (
    copy /y "%ROOT_DIR%config.example.json" "%RELEASE_DIR%\config.json" >nul
)

xcopy /e /i /y "%ROOT_DIR%assets\*" "%RELEASE_DIR%\assets\" >nul
if errorlevel 1 (
    echo [ERROR] Failed to copy assets directory.
    goto :fail
)

if exist "%ROOT_DIR%.build_tmp" rmdir /s /q "%ROOT_DIR%.build_tmp"

echo.
echo ============================================================
echo [DONE] Build succeeded! Distributable folder: %RELEASE_DIR%
echo   - WenjuanXing-AUTO.exe
echo   - config.json / config.example.json
echo   - assets\ui.html, assets\filler.js and assets\简答题答案池.txt
echo ============================================================
if /i not "%~1"=="--no-pause" pause
exit /b 0

:fail
if exist "%ROOT_DIR%.build_tmp" rmdir /s /q "%ROOT_DIR%.build_tmp"
echo.
echo [FAILED] Build did not complete. Check the error messages above.
if /i not "%~1"=="--no-pause" pause
exit /b 1
