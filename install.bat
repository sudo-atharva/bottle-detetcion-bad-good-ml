@echo off
cd /d "%~dp0"
rem uv fetches Python 3.11.15 (python.org has no Windows installer for 3.11 security releases)
where uv >nul 2>nul || (
    powershell -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)
uv python install 3.11.15 || (echo Python 3.11.15 install failed. & pause & exit /b 1)
if not exist .venv uv venv --seed --python 3.11.15 .venv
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
