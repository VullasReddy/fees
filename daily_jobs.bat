@echo off
title FeeNest reminders
cd /d "%~dp0"
venv\Scripts\python.exe manage.py send_reminders >> reminders_log.txt 2>&1
venv\Scripts\python.exe manage.py make_bills >> reminders_log.txt 2>&1
