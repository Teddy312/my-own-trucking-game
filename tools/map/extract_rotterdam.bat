@echo off
setlocal
rem Cuts the Rotterdam port + A15 region out of data\netherlands-latest.osm.pbf.
rem Uses Blender's bundled Python, so no separate Python install is needed.

set "ROOT=%~dp0..\..\..\.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "PY=%ROOT%\Blender\5.3\python\bin\python.exe"
set "LIB=%ROOT%\data\pylib"
set "SRC=%ROOT%\data\netherlands-latest.osm.pbf"
set "DST=%ROOT%\data\rotterdam_a15.ndjson.gz"

echo Low Poly Trucking NL - map extractor
echo ====================================
echo Game root : %ROOT%
echo.

if not exist "%PY%" (
    echo ERROR: Blender Python not found at:
    echo   %PY%
    pause
    exit /b 1
)
if not exist "%SRC%" (
    echo ERROR: map file not found at:
    echo   %SRC%
    pause
    exit /b 1
)

if not exist "%LIB%\osmium\" (
    echo Installing the osmium map library, one time only...
    "%PY%" -m ensurepip --upgrade >nul 2>&1
    "%PY%" -m pip install --disable-pip-version-check --no-warn-script-location --target "%LIB%" osmium
    if errorlevel 1 (
        echo ERROR: installing osmium failed. Send Claude a screenshot of this window.
        pause
        exit /b 1
    )
    echo.
)

set "OSM_PYLIB=%LIB%"
"%PY%" "%~dp0extract_region.py" "%SRC%" "%DST%" 3.95 51.84 4.62 51.99
if errorlevel 1 (
    echo.
    echo ERROR: extraction failed. Send Claude a screenshot of this window.
    pause
    exit /b 1
)

echo.
echo Finished! Tell Claude: "extract done".
pause
