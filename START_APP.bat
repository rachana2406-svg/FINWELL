@echo off
title Credit Risk Management System
color 1F
cls

echo.
echo  =====================================================
echo   CREDIT DEFAULT RISK MANAGEMENT SYSTEM
echo  =====================================================
echo.
echo  Starting servers... please wait
echo.

cd /d "%~dp0"

REM ── 1. Ensure MySQL is running and accepting connections ──
echo  [1/3] Checking MySQL database (port 3306)...
python -c "import socket,sys; s=socket.socket(); s.settimeout(1); r=s.connect_ex(('127.0.0.1',3306)); s.close(); sys.exit(0 if r==0 else 1)"
if %errorlevel% equ 0 goto mysql_ok

echo        MySQL not ready yet. Attempting to start MySQL80 service...
net start MySQL80 >nul 2>&1
set /a tries=0
:wait_mysql
python -c "import socket,sys; s=socket.socket(); s.settimeout(1); r=s.connect_ex(('127.0.0.1',3306)); s.close(); sys.exit(0 if r==0 else 1)"
if %errorlevel% equ 0 goto mysql_ok
set /a tries+=1
if %tries% geq 30 goto mysql_fail
timeout /t 1 /nobreak >nul
goto wait_mysql

:mysql_fail
echo.
echo  [ERROR] Could not connect to MySQL on localhost:3306.
echo          Please start the MySQL80 service and try again.
pause
exit /b 1

:mysql_ok
echo        MySQL is ready!

REM ── 2. Start API backend if port 8000 is not already listening ──
echo  [2/3] Starting API backend (port 8000)...
python -c "import socket,sys; s=socket.socket(); s.settimeout(1); r=s.connect_ex(('127.0.0.1',8000)); s.close(); sys.exit(0 if r==0 else 1)"
if %errorlevel% neq 0 (
    start "Credit Risk API (port 8000)" cmd /k "title API Server ^| http://localhost:8000 && python -m uvicorn main:app --host 0.0.0.0 --port 8000 && pause"
) else (
    echo        API is already running on port 8000.
)

echo        Waiting for API to finish loading ML model (may take 10-20s after reboot)...
set /a tries=0
:wait_api
python -c "import urllib.request,sys; r=urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=2); sys.exit(0 if r.status==200 else 1)" >nul 2>&1
if %errorlevel% equ 0 goto api_ok
set /a tries+=1
if %tries% geq 60 goto api_fail
timeout /t 1 /nobreak >nul
goto wait_api

:api_fail
echo.
echo  [ERROR] API server did not respond within 60 seconds.
echo          Check the "Credit Risk API (port 8000)" window for errors.
pause
exit /b 1

:api_ok
echo        API is ready!

REM ── 3. Start frontend server if port 5500 is not already listening ──
echo  [3/3] Starting Frontend server (port 5500)...
python -c "import socket,sys; s=socket.socket(); s.settimeout(1); r=s.connect_ex(('127.0.0.1',5500)); s.close(); sys.exit(0 if r==0 else 1)"
if %errorlevel% neq 0 (
    start "Credit Risk Frontend (port 5500)" cmd /k "title Frontend Server ^| http://localhost:5500 && cd frontend && python -m http.server 5500 && pause"
) else (
    echo        Frontend is already running on port 5500.
)

set /a tries=0
:wait_fe
python -c "import urllib.request,sys; r=urllib.request.urlopen('http://127.0.0.1:5500/index.html',timeout=2); sys.exit(0 if r.status==200 else 1)" >nul 2>&1
if %errorlevel% equ 0 goto fe_ok
set /a tries+=1
if %tries% geq 15 goto fe_ok
timeout /t 1 /nobreak >nul
goto wait_fe

:fe_ok
echo  =====================================================
echo.
echo   App is running! Opening browser...
echo.
echo   Frontend : http://localhost:5500/index.html
echo   API Docs : http://localhost:8000/docs (development only)
echo.
echo   FINWELL opens automatically as the single Risk Advisor. No app sign-in is required.
echo.
echo   To STOP  : Close both black windows that opened
echo  =====================================================
echo.

REM ── Open browser ──────────────────────────────────────
start "" "http://localhost:5500/index.html"

pause
