@echo off
rem Jarvis in this folder. bin\jarvis "task"  |  bin\jarvis
cd /d "%~dp0.."
python -m jarvis_cat.cli %*
