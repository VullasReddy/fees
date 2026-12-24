@echo off
title FeeNest daily jobs
cd /d "%~dp0"
venv\Scripts\python.exe manage.py apply_fines >> reminders_log.txt 2>&1
venv\Scripts\python.exe manage.py send_reminders >> reminders_log.txt 2>&1
venv\Scripts\python.exe manage.py send_circulars >> reminders_log.txt 2>&1
venv\Scripts\python.exe manage.py make_bills >> reminders_log.txt 2>&1
venv\Scripts\python.exe manage.py send_emails >> reminders_log.txt 2>&1
venv\Scripts\python.exe manage.py backup >> reminders_log.txt 2>&1
