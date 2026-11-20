@echo off
setlocal
rem Cuts the map region out of the official Dutch road data (NWB-Wegen + Wegkenmerkendatabase zips
rem in data\official\ of the game checkout). Uses Blender's bundled Python; nothing to install.

set "REPO=%~dp0..\.."
for %%I in ("%REPO%") do set "REPO=%%~fI"
set "ROOT=%REPO%\..\.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "PY=%ROOT%\Blender\5.3\python\bin\python.exe"
set "SRC=%REPO%\data\official"
set "DST=%ROOT%\data\official_rotterdam.ndjson.gz"

echo Low Poly Trucking NL - official road data extractor
echo ====================================================
echo Zips   : %SRC%
echo Output : %DST%
echo.

if not exist "%PY%" (
    echo ERROR: Blender Python not found at:
    echo   %PY%
    pause
    exit /b 1
)
if not exist "%SRC%" (
    echo ERROR: folder not found: %SRC%
    pause
    exit /b 1
)

"%PY%" "%~dp0extract_official.py" "%SRC%" "%DST%"
if errorlevel 1 (
    echo.
    echo ERROR: extraction failed. Send Claude a screenshot of this window.
    pause
    exit /b 1
)

echo.
echo Finished! Tell Claude: "official extract done".
pause
