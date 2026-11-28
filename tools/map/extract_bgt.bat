@echo off
setlocal
rem Cuts the map region out of the BGT download (bgt_*.gml in data\bgt\ of the game checkout) into
rem compact files for the map builder. Uses Blender's bundled Python; nothing to install.
rem The big layers (road surfaces, 3 GB) take a few minutes.

set "REPO=%~dp0..\.."
for %%I in ("%REPO%") do set "REPO=%%~fI"
set "ROOT=%REPO%\..\.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "PY=%ROOT%\Blender\5.3\python\bin\python.exe"
set "SRC=%REPO%\data\bgt"
set "DST=%ROOT%\data\bgt"

echo Low Poly Trucking NL - BGT extractor
echo ====================================
echo GML files : %SRC%
echo Output    : %DST%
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

"%PY%" "%~dp0extract_bgt.py" "%SRC%" "%DST%" %*
if errorlevel 1 (
    echo.
    echo ERROR: extraction failed. Send Claude a screenshot of this window.
    pause
    exit /b 1
)

echo.
echo Finished! Tell Claude: "BGT extract done".
pause
