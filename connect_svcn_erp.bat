@echo off
cd /d "%~dp0"
echo Connecting the SVCN ERP to FeeNest (adds the SVCN college with no sample data)...
venv\Scripts\python.exe manage.py add_svcn_college || (echo Failed & pause & exit /b 1)
echo.
echo Done. Refresh the ERP Fee Management page.
timeout /t 6 >nul
