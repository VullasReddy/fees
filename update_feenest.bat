@echo off
title FeeNest update
cd /d "%~dp0"
venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt
venv\Scripts\python.exe manage.py migrate
venv\Scripts\python.exe manage.py seed
echo done > update_log.txt
