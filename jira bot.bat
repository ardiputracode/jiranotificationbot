@echo off
REM Tujuan: Menjalankan bot dari direktori script ini memakai interpreter project.
REM Tanggung jawab: Memakai python dari .venv bila tersedia, fallback ke python di PATH,
REM lalu meneruskan exit code proses ke pemanggil.
setlocal
cd /d "%~dp0"

REM Prioritaskan venv project agar dependensi tidak perlu dipasang global.
set "PYTHON=python"
if exist ".venv\Scripts\python.exe" set "PYTHON=.venv\Scripts\python.exe"

"%PYTHON%" main.py
set "EXIT_CODE=%ERRORLEVEL%"

REM endlocal mengembalikan environment; exit code tetap diteruskan.
endlocal & exit /b %EXIT_CODE%
