@echo off
echo Insurance Policy Comparator — Greycat Consulting
echo ================================================

REM Check if ANTHROPIC_API_KEY is set
if "%ANTHROPIC_API_KEY%"=="" (
    echo.
    echo ERROR: ANTHROPIC_API_KEY is not set.
    echo.
    echo Please set it by running:
    echo   set ANTHROPIC_API_KEY=your-api-key-here
    echo.
    echo Then run this script again.
    pause
    exit /b 1
)

REM Install dependencies if needed
pip show flask >nul 2>&1
if errorlevel 1 (
    echo Installing dependencies...
    pip install -r requirements.txt
)

echo.
echo Starting server at http://localhost:5000
echo Press Ctrl+C to stop.
echo.
python app.py
pause
