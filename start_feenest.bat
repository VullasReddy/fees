@echo off
title FeeNest
cd /d "%~dp0"
if not exist manage.py if exist feenest_files.zip (
  echo Unpacking FeeNest...
  tar -xf feenest_files.zip && del feenest_files.zip
)
where python >nul 2>nul && set "PY=python"
if not defined PY where py >nul 2>nul && set "PY=py"
if not defined PY (
  echo Python not found. Install Python 3.12 or newer from python.org.
  pause
  exit /b 1
)
if not exist venv\Scripts\python.exe (
  echo First start: creating the environment...
  "%PY%" -m venv venv || goto fail
)
set "VPY=venv\Scripts\python.exe"
if not exist .env (
  "%VPY%" -c "import secrets;open('.env','w').write('DEBUG=True\nSECRET_KEY='+secrets.token_urlsafe(50)+'\nALLOWED_HOSTS=127.0.0.1,localhost\nDATABASE_URL=\n')" || goto fail
)
echo Installing packages. The first time takes 2-3 minutes...
"%VPY%" -m pip install -q --disable-pip-version-check -r requirements.txt || goto fail
"%VPY%" manage.py migrate -v 0 || goto fail
"%VPY%" manage.py seed || goto fail
echo ready > start_log.txt
echo.
echo FeeNest runs at http://127.0.0.1:8001  Keep this window open.
start "" cmd /c "timeout /t 4 >nul & start http://127.0.0.1:8001/demo/"
"%VPY%" manage.py runserver 127.0.0.1:8001
goto end
:fail
echo failed > start_log.txt
echo.
echo Something went wrong. Send a photo of this window.
:end
pause
