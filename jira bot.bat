@echo off
REM Tujuan: Menjalankan bot dari direktori script ini, bukan path tetap.
cd /d "%~dp0"
python main.py
