@echo off
title FeeNest update
cd /d "%~dp0"
venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt > update_log.txt 2>&1
venv\Scripts\python.exe manage.py migrate >> update_log.txt 2>&1
venv\Scripts\python.exe manage.py seed >> update_log.txt 2>&1
venv\Scripts\python.exe manage.py add_site_content >> update_log.txt 2>&1
echo done >> update_log.txt
