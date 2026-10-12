@echo off
cd /d "%~dp0"
where python >nul 2>nul || (echo Python not found. Install Python 3.10+ from python.org, tick "Add to PATH". & pause & exit /b 1)

if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip

rem NVIDIA GPU present? get CUDA build of torch, else CPU build
where nvidia-smi >nul 2>nul && (
    pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
)
pip install -r requirements.txt

if not exist data\good mkdir data\good
if not exist data\bad mkdir data\bad

echo.
echo Done. Put photos in data\good and data\bad, then run run.bat
pause
