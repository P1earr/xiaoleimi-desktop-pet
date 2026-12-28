@echo off
setlocal
cd /d "%~dp0"
set "PET_PYTHON=.pet-venv\Scripts\python.exe"
if not exist "%PET_PYTHON%" (
    python -m venv .pet-venv
    if errorlevel 1 goto setup_failed
)
"%PET_PYTHON%" -c "import pythonnet, pycaw" >nul 2>&1
if errorlevel 1 (
    "%PET_PYTHON%" -m pip install -r requirements-wpf.txt
    if errorlevel 1 goto setup_failed
)
if /i "%~1"=="--verify" goto verify
start "" ".pet-venv\Scripts\pythonw.exe" -m python_pet.wpf %*
exit /b

:verify
"%PET_PYTHON%" -m python_pet.backend_checks
if errorlevel 1 exit /b 1
"%PET_PYTHON%" -m python_pet.wpf --verify
exit /b %errorlevel%

:setup_failed
echo Unable to set up the Python desktop pet. Check Python 3.11 or later and retry.
pause
exit /b 1
