@echo off
setlocal enabledelayedexpansion
rem Test run for Claude: builds the game map (rotterdam_a15, real BGT road surfaces) AND the old OSM-only map
rem (rotterdam_a15_osm, the comparison baseline) side by side, drives the truck-sized test box along every lane of
rem both (lane sweep), and compares them. Double-click it, or run it from a command window:
rem
rem   test_map.bat               build both maps, sweep both, compare            (about 1 - 1.5 hours)
rem   test_map.bat trial         only rebuild the game map; reuse the baseline + its sweep if they exist
rem   test_map.bat sweep         no builds: sweep both existing maps again and compare
rem   test_map.bat trial --from roads    words starting with -- go to both builds (e.g. --from roads)
rem
rem Results (Claude reads these): map_data\compare\compare.txt / compare.json / visit_new.json,
rem map_data\rotterdam_a15_osm.sweep.json + rotterdam_a15.sweep.json, the builds' .build.log / .score.json,
rem and map_data\test_map.log (everything this window printed). The game plays rotterdam_a15.

set "ROOT=%~dp0..\..\..\.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "GAME=%~dp0..\.."
for %%I in ("%GAME%") do set "GAME=%%~fI"
set "PY=%ROOT%\Blender\5.3\python\bin\python.exe"
set "GODOT=%ROOT%\Engine (Godot)\Godot_v4.7.2-stable_win64.exe"
set "OUT=%GAME%\map_data"
set "LOG=%OUT%\test_map.log"
set "NLMAP_NOPAUSE=1"
set "OSM_PYLIB=%ROOT%\data\pylib"

set "DO_NORMAL=1"
set "DO_TRIAL=1"
set "EXTRA="
:args
if "%~1"=="" goto args_done
if /i "%~1"=="trial" set "DO_NORMAL=0"
if /i "%~1"=="sweep" (
    set "DO_NORMAL=0"
    set "DO_TRIAL=0"
)
set "A=%~1"
if "!A:~0,2!"=="--" set "EXTRA=!EXTRA! %1"
if /i "%~1"=="--from" (
    set "EXTRA=!EXTRA! %2"
    shift
)
shift
goto args
:args_done

if not exist "%GODOT%" (
    echo ERROR: Godot not found at "!GODOT!"
    pause
    exit /b 1
)
if not exist "%OUT%\" mkdir "%OUT%"
echo Map test started %DATE% %TIME% > "%LOG%"
echo Normal build: %DO_NORMAL%  trial build: %DO_TRIAL%  extra:%EXTRA% >> "%LOG%"
set "T0=%TIME%"

if "%DO_NORMAL%"=="1" (
    echo.
    echo [1/5] Building the old OSM-only map (baseline^) ... see map_data\rotterdam_a15_osm.build.log
    echo [1/5] baseline build %TIME% >> "%LOG%"
    call "%~dp0build_map.bat" --name rotterdam_a15_osm --no-bgt-roads %EXTRA%
    if errorlevel 1 goto failed
)
if "%DO_TRIAL%"=="1" (
    echo.
    echo [2/5] Building the game map ... see map_data\rotterdam_a15.build.log
    echo [2/5] game map build %TIME% >> "%LOG%"
    call "%~dp0build_map.bat" --name rotterdam_a15 %EXTRA%
    if errorlevel 1 goto failed
)

rem the lane sweep of the baseline is reused when only the trial was rebuilt
set "SWEEP_NORMAL=1"
if "%DO_NORMAL%"=="0" if "%DO_TRIAL%"=="1" if exist "%OUT%\rotterdam_a15_osm.sweep.json" set "SWEEP_NORMAL=0"
if "%SWEEP_NORMAL%"=="1" (
    echo.
    echo [3/5] Lane sweep of the baseline (OSM-only^) map ...
    echo [3/5] sweep baseline %TIME% >> "%LOG%"
    if exist "%OUT%\rotterdam_a15_osm.sweep.json" del "%OUT%\rotterdam_a15_osm.sweep.json"
    start "" /wait /b "%GODOT%" --headless --path "%GAME%" --fixed-fps 60 --log-file "%OUT%\rotterdam_a15_osm.sweep.log" res://tests/lane_sweep_test.tscn -- map=rotterdam_a15_osm out=res://map_data/rotterdam_a15_osm.sweep.json
    if not exist "%OUT%\rotterdam_a15_osm.sweep.json" (
        echo ERROR: the lane sweep of the baseline wrote no result, see map_data\rotterdam_a15_osm.sweep.log
        goto failed
    )
) else (
    echo [3/5] Lane sweep of the baseline (OSM-only^) map: reusing the last one
)

echo.
echo [4/5] Lane sweep of the game map ...
echo [4/5] sweep game map %TIME% >> "%LOG%"
if exist "%OUT%\rotterdam_a15.sweep.json" del "%OUT%\rotterdam_a15.sweep.json"
start "" /wait /b "%GODOT%" --headless --path "%GAME%" --fixed-fps 60 --log-file "%OUT%\rotterdam_a15.sweep.log" res://tests/lane_sweep_test.tscn -- map=rotterdam_a15 out=res://map_data/rotterdam_a15.sweep.json
if not exist "%OUT%\rotterdam_a15.sweep.json" (
    echo ERROR: the lane sweep of the game map wrote no result, see map_data\rotterdam_a15.sweep.log
    goto failed
)

echo.
echo [5/5] Comparing ...
echo [5/5] compare %TIME% >> "%LOG%"
"%PY%" "%~dp0test_compare.py" "%OUT%\rotterdam_a15_osm.sweep.json" "%OUT%\rotterdam_a15_osm.roads" "%OUT%\rotterdam_a15.sweep.json" "%OUT%\rotterdam_a15.roads" "%OUT%\compare" osm bgt >> "%LOG%" 2>&1
if errorlevel 1 goto failed
type "%OUT%\compare\compare.txt"
echo Map test finished %DATE% %TIME% (started %T0%) >> "%LOG%"
echo.
echo ==============================================================
echo Done. Tell Claude "test_map finished"; the results are in map_data\compare
echo ==============================================================
pause
exit /b 0

:failed
echo FAILED at %TIME% >> "%LOG%"
echo.
echo Something went wrong. Tell Claude; the logs are in map_data (test_map.log, *.build.log, *.sweep.log).
pause
exit /b 1
