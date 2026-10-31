@echo off
cd /d "%~dp0"
if not exist .venv (echo Run install.bat first. & pause & exit /b 1)
call .venv\Scripts\activate.bat

echo 1. Train model
echo 2. Check images
echo 3. Live camera
echo 4. Plant GUI (camera + ESP32 control)
set /p c=Choose 1-4:
if "%c%"=="1" goto train
if "%c%"=="2" goto check
if "%c%"=="3" goto live
if "%c%"=="4" goto gui
echo Invalid choice.
goto end

:train
python bottle.py train
goto end

:check
set /p f=Folder or image path:
python bottle.py check "%f%"
goto end

:live
set cam=0
set /p cam=Camera index [0]:
python bottle.py live %cam%
goto end

:gui
python bottle.py gui

:end
pause
