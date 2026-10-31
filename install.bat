@echo off
cd /d "%~dp0"
rem uv fetches Python 3.11.15 (python.org has no Windows installer for 3.11 security releases)
where uv >nul 2>nul || (
    powershell -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)
uv python install 3.11.15 || (echo Python 3.11.15 install failed. & pause & exit /b 1)

rem rebuild .venv if missing, broken (copied from another PC) or wrong Python version
.venv\Scripts\python -c "import sys; assert sys.version_info[:3] == (3, 11, 15)" >nul 2>nul || (
    if exist .venv rmdir /s /q .venv
    uv venv --seed --python 3.11.15 .venv || (echo venv creation failed. & pause & exit /b 1)
)
call .venv\Scripts\activate.bat

rem --torch-backend=auto picks the CUDA build matching the GPU driver, CPU build if no NVIDIA GPU
uv pip install torch torchvision --torch-backend=auto || (echo torch download failed - check internet, then rerun. & pause & exit /b 1)
uv pip install -r requirements.txt || (echo package install failed. & pause & exit /b 1)

rem "DLL load failed" on fresh Windows = missing Visual C++ runtime
python -c "import torch" 2>nul || (
    echo torch needs the Visual C++ runtime, installing it...
    winget install -e --id Microsoft.VCRedist.2015+.x64 --accept-package-agreements --accept-source-agreements
)
python -c "import torch; print('torch', torch.__version__, 'GPU' if torch.cuda.is_available() else 'CPU')" || (
    echo torch still fails to load. Send the error above.
    pause & exit /b 1
)

if not exist data\good mkdir data\good
if not exist data\bad mkdir data\bad

echo.
echo Done. Put photos in data\good and data\bad, then run run.bat
pause
