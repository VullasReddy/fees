@echo off
cd /d "%~dp0"
echo Adds the SVCN college to FeeNest (no sample data) and makes an API key for the SVCN ERP.
set /p FN_EMAIL=College office email: 
set /p FN_PHONE=College office mobile (10 digits): 
venv\Scripts\python.exe manage.py add_svcn_college --email "%FN_EMAIL%" --phone "%FN_PHONE%"
echo.
echo Copy the 3 lines from svcn_api_key.txt into the SVCN ERP file backend\.env
pause
