@echo off
cd /d "%~dp0"
set PY=
where python >nul 2>nul && set PY=python
where py >nul 2>nul && set PY=py -3
if not defined PY goto nopython
%PY% install.py %*
goto end
:nopython
echo Python is missing. Install it with:  winget install Python.Python.3.13
echo then open install.bat again.
:end
pause
