@echo off
setlocal
rem Builds the game map (map_data\rotterdam_a15.nlmap) from the OSM extract and the AHN heights.
rem Uses Blender's bundled Python; installs the map libraries into data\pylib the first time.
rem Saves stage checkpoints in data\build_cache (several GB); --no-checkpoints turns that off.

set "ROOT=%~dp0..\..\..\.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "GAME=%~dp0..\.."
for %%I in ("%GAME%") do set "GAME=%%~fI"
set "PY=%ROOT%\Blender\5.3\python\bin\python.exe"
set "LIB=%ROOT%\data\pylib"
set "SRC=%ROOT%\data\rotterdam_a15.ndjson.gz"
set "AHN=%ROOT%\data\ahn"
set "OUT=%GAME%\map_data"

echo Low Poly Trucking NL - map builder
echo ==================================
echo Game root : %ROOT%
echo Output    : %OUT%
echo.

if not exist "%PY%" (
    echo ERROR: Blender Python not found at:
    echo   %PY%
    if not defined NLMAP_NOPAUSE pause
    exit /b 1
)
if not exist "%SRC%" (
    echo ERROR: %SRC% not found. Run extract_rotterdam.bat first.
    if not defined NLMAP_NOPAUSE pause
    exit /b 1
)
if not exist "%AHN%\" (
    echo ERROR: %AHN% not found. Run download_ahn.bat first.
    if not defined NLMAP_NOPAUSE pause
    exit /b 1
)

"%PY%" -c "import sys; sys.path.insert(0, r'%LIB%'); import shapely, pyproj, scipy, tifffile, imagecodecs; assert shapely.__version__ >= '2.1'" >nul 2>&1
if errorlevel 1 (
    echo Installing the map libraries, one time only. This takes a few minutes...
    "%PY%" -m ensurepip --upgrade >nul 2>&1
    "%PY%" -m pip install --disable-pip-version-check --no-warn-script-location --upgrade --target "%LIB%" "shapely>=2.1" pyproj scipy tifffile imagecodecs
    if errorlevel 1 (
        echo ERROR: installing the libraries failed. Send Claude a screenshot of this window.
        if not defined NLMAP_NOPAUSE pause
        exit /b 1
    )
    echo.
)

if not exist "%OUT%\" mkdir "%OUT%"
set "OSM_PYLIB=%LIB%"
"%PY%" "%~dp0build_map.py" "%SRC%" "%OUT%" --ahn "%AHN%" %*
if errorlevel 1 (
    echo.
    echo ERROR: the map build failed. Tell Claude; the whole log is in
    echo   the .build.log of this map in %OUT%
    if not defined NLMAP_NOPAUSE pause
    exit /b 1
)

echo.
echo Finished! The new map is in map_data. Start the game from Godot.
echo Log, timings and score: map_data\rotterdam_a15.build.log / .timings.json / .score.json
echo Faster rebuilds after a small code change: build_map.bat --from roads  (or place / tiles / export)
if not defined NLMAP_NOPAUSE pause
exit /b 0
