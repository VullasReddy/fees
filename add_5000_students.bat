@echo off
title FeeNest - add 5000 sample students
cd /d "%~dp0"
venv\Scripts\python.exe manage.py load_test_college > big_college_log.txt 2>&1
echo done >> big_college_log.txt
