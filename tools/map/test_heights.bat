@echo off
setlocal enabledelayedexpansion
rem Test run for Claude (plan step 3, "one height calculation"): builds a second map with the NEW height
rem calculation (rotterdam_a15_new, --heights new) next to the game map (rotterdam_a15, old heights), drives the
rem truck-sized test box along every lane (lane sweep) and compares the two. The game map is not touched.
rem
rem   test_heights.bat           build the new-heights map, sweep it, compare with the game map   (about 40 min)
rem   test_heights.bat both      also rebuild + sweep the game map with the OLD heights first      (about 75 min)
rem                              (since 12 Dec the new heights are the default: "both" puts the game map back on
rem                              the old ones until the next normal build)
rem   test_heights.bat sweep     no builds: sweep both existing maps again and compare
rem
rem Results (Claude reads these): map_data\compare_heights\compare.txt / compare.json / visit_new.json,
rem map_data\rotterdam_a15_new.sweep.json / .build.log / .score.json and map_data\test_heights.log.
rem To drive the new map: put the one line rotterdam_a15_new in map_data\use_map.txt (delete the file to go back).

set "ROOT=%~dp0..\..\..\.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "GAME=%~dp0..\.."
for %%I in ("%GAME%") do set "GAME=%%~fI"
set "PY=%ROOT%\Blender\5.3\python\bin\python.exe"
set "GODOT=%ROOT%\Engine (Godot)\Godot_v4.7.2-stable_win64.exe"
set "OUT=%GAME%\map_data"
set "LOG=%OUT%\test_heights.log"
set "NLMAP_NOPAUSE=1"
set "OSM_PYLIB=%ROOT%\data\pylib"

set "DO_OLD=0"
set "DO_NEW=1"
set "EXTRA="
:args
if "%~1"=="" goto args_done
if /i "%~1"=="both" set "DO_OLD=1"
if /i "%~1"=="sweep" set "DO_NEW=0"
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
echo Heights test started %DATE% %TIME% > "%LOG%"
echo Old build: %DO_OLD%  new build: %DO_NEW%  extra:%EXTRA% >> "%LOG%"
set "T0=%TIME%"

if "%DO_OLD%"=="1" (
    echo.
    echo [1/5] Building the game map, old heights ... see map_data\rotterdam_a15.build.log
    echo [1/5] old build %TIME% >> "%LOG%"
    call "%~dp0build_map.bat" --name rotterdam_a15 --heights old %EXTRA%
    if errorlevel 1 goto failed
)
if "%DO_NEW%"=="1" (
    echo.
    echo [2/5] Building the map with the new heights ... see map_data\rotterdam_a15_new.build.log
    echo [2/5] new build %TIME% >> "%LOG%"
    call "%~dp0build_map.bat" --name rotterdam_a15_new --heights new %EXTRA%
    if errorlevel 1 goto failed
)

rem the game map's sweep is reused unless it was rebuilt, "sweep" was asked, or there is none
set "SWEEP_OLD=%DO_OLD%"
if "%DO_NEW%"=="0" set "SWEEP_OLD=1"
if not exist "%OUT%\rotterdam_a15.sweep.json" set "SWEEP_OLD=1"
if "%SWEEP_OLD%"=="1" (
    echo.
    echo [3/5] Lane sweep of the game map, old heights ...
    echo [3/5] sweep old %TIME% >> "%LOG%"
    if exist "%OUT%\rotterdam_a15.sweep.json" del "%OUT%\rotterdam_a15.sweep.json"
    start "" /wait /b "%GODOT%" --headless --path "%GAME%" --fixed-fps 60 --log-file "%OUT%\rotterdam_a15.sweep.log" res://tests/lane_sweep_test.tscn -- map=rotterdam_a15 out=res://map_data/rotterdam_a15.sweep.json
    if not exist "%OUT%\rotterdam_a15.sweep.json" (
        echo ERROR: the lane sweep of the game map wrote no result, see map_data\rotterdam_a15.sweep.log
        goto failed
    )
) else (
    echo [3/5] Lane sweep of the game map: reusing the last one
)

echo.
echo [4/5] Lane sweep of the new-heights map ...
echo [4/5] sweep new %TIME% >> "%LOG%"
if exist "%OUT%\rotterdam_a15_new.sweep.json" del "%OUT%\rotterdam_a15_new.sweep.json"
start "" /wait /b "%GODOT%" --headless --path "%GAME%" --fixed-fps 60 --log-file "%OUT%\rotterdam_a15_new.sweep.log" res://tests/lane_sweep_test.tscn -- map=rotterdam_a15_new out=res://map_data/rotterdam_a15_new.sweep.json
if not exist "%OUT%\rotterdam_a15_new.sweep.json" (
    echo ERROR: the lane sweep of the new map wrote no result, see map_data\rotterdam_a15_new.sweep.log
    goto failed
)

echo.
echo [5/5] Comparing ...
echo [5/5] compare %TIME% >> "%LOG%"
"%PY%" "%~dp0test_compare.py" "%OUT%\rotterdam_a15.sweep.json" "%OUT%\rotterdam_a15.roads" "%OUT%\rotterdam_a15_new.sweep.json" "%OUT%\rotterdam_a15_new.roads" "%OUT%\compare_heights" old new >> "%LOG%" 2>&1
if errorlevel 1 goto failed
type "%OUT%\compare_heights\compare.txt"
echo Heights test finished %DATE% %TIME% (started %T0%) >> "%LOG%"
echo.
echo ==============================================================
echo Done. Tell Claude "test_heights finished"; the results are in map_data\compare_heights
echo ==============================================================
pause
exit /b 0

:failed
echo FAILED at %TIME% >> "%LOG%"
echo.
echo Something went wrong. Tell Claude; the logs are in map_data (test_heights.log, *.build.log, *.sweep.log).
pause
exit /b 1
