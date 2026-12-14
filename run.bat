@echo off
setlocal
cd /d "%~dp0"
rem The virtual environment lives in a short path: some native DLLs (sherpa-onnx)
rem fail to load from very long folder paths on Windows.
set "VENV=%LOCALAPPDATA%\LessonRecorder\venv"

if not exist "%VENV%\Scripts\python.exe" (
  echo First run: creating the Python 3.12 ARM64 environment...
  py -V:3.12-arm64 -m venv "%VENV%" 2>nul || py -3.12-arm64 -m venv "%VENV%" 2>nul || py -3.12 -m venv "%VENV%"
  if errorlevel 1 (
    echo Python 3.12 was not found. Install it with:  py install 3.12-arm64
    pause
    exit /b 1
  )
)

rem (Re)install packages when requirements.txt changes.
fc /b requirements.txt "%VENV%\requirements.installed.txt" >nul 2>&1
if errorlevel 1 (
  echo Installing packages...
  "%VENV%\Scripts\python.exe" -m pip install --upgrade pip
  "%VENV%\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Package install failed.
    pause
    exit /b 1
  )
  copy /y requirements.txt "%VENV%\requirements.installed.txt" >nul
)

if /i "%~1"=="--console" (
  "%VENV%\Scripts\python.exe" -m lesson_recorder
) else (
  start "" "%VENV%\Scripts\pythonw.exe" -m lesson_recorder
)
