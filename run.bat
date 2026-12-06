@echo off
echo ============================================
echo   Credit Default Risk — Starting Server
echo ============================================

cd /d "%~dp0"

REM Install dependencies
echo [1/3] Installing Python dependencies...
pip install -r requirements.txt --quiet

REM Initialize database (uses credentials from .env / setup_db.py)
echo [2/3] Setting up database...
echo       If this fails, run:  python setup_db.py --password YOUR_MYSQL_PASSWORD
python setup_db.py 2>nul
if %errorlevel% equ 0 (
    echo       [OK] Database ready.
) else (
    echo       [WARN] DB setup may have already run, or password needs updating.
    echo       Run:  python setup_db.py --password YOUR_MYSQL_ROOT_PASSWORD
)

echo.
echo [3/3] Starting FastAPI server...
echo.
echo  API:      http://localhost:8000
echo  Docs:     http://localhost:8000/docs (development only)
echo  Frontend: Serve frontend\ over HTTP (e.g. http://localhost:5500/index.html)
echo.
echo  FINWELL opens automatically as the single Risk Advisor. No app sign-in is required.
echo  Press Ctrl+C to stop.
echo ============================================

python -m uvicorn main:app --reload --host 0.0.0.0 --port 8000
