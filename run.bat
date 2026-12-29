@echo off
rem Single entry point on Windows.  run.bat ui     open the page
rem                                 run.bat        full pipeline (submits applications)
rem                                 run.bat --dry-run   fill forms, never click submit
set VIRTUAL_ENV=
cd /d "%~dp0"
uv run python -m jobpipe %*
