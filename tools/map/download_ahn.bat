@echo off
setlocal
rem Downloads AHN height data (5 m DTM + DSM) for the Rotterdam port + A15 region.
rem Uses Blender's bundled Python. Safe to run again: finished blocks are skipped.

set "ROOT=%~dp0..\..\..\.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "PY=%ROOT%\Blender\5.3\python\bin\python.exe"
set "OUT=%ROOT%\data\ahn"

echo Low Poly Trucking NL - height data download (AHN via PDOK)
echo ==========================================================
echo Saving to: %OUT%
echo.
if not exist "%PY%" (
    echo ERROR: Blender Python not found at %PY%
    pause
    exit /b 1
)
"%PY%" "%~dp0download_ahn.py" "%OUT%" 54000 428000 104000 446000 5
if errorlevel 1 (
    echo.
    echo ERROR: download failed. Run this file again to resume, or send Claude a screenshot.
    pause
    exit /b 1
)
echo.
echo Finished! Tell Claude: "AHN done".
pause
