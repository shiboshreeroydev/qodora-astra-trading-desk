@echo off
title Qodora Astra Trading Desk - PAPER ONLY
cd /d "%~dp0"
echo ============================================================
echo  Qodora Astra Trading Desk v1.0.0  -  PAPER TRADING ONLY
echo  Live Solana data: DexScreener + GeckoTerminal + RugCheck
echo  No wallet. No private key. No real trades are placed.
echo ============================================================
echo.
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 app.py --doctor
  echo.
  start "" http://127.0.0.1:8765
  py -3 app.py
  goto :end
)
where python >nul 2>nul
if %errorlevel%==0 (
  python app.py --doctor
  echo.
  start "" http://127.0.0.1:8765
  python app.py
  goto :end
)
echo [ERROR] Python 3.10+ was not found.
echo Install it from https://www.python.org/downloads/ and tick
echo "Add python.exe to PATH", then double-click this file again.
:end
echo.
pause
