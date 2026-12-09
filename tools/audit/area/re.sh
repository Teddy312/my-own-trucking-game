#!/bin/bash
# usage: re.sh <tag> <e,n> <from stage> [extra args] - rebuild an area from a stage (+ sweep unless NOSWEEP=1)
T=$1; A=$2; F=$3; shift 3
D=/home/claude/mapwork/$T
cd /home/claude/my-own-trucking-game
/tmp/heavy.sh python3 ${MAPCODE:-tools/map}/build_map.py /home/claude/mapwork/rotterdam_a15.ndjson.gz $D --ahn /home/claude/mapwork/ahn --official /home/claude/mapwork/official_rotterdam.ndjson.gz --bgt /home/claude/mapwork/bgt --stages $D/cache --area $A --name $T --jobs 2 --from $F "$@" > $D/out.log 2>&1
grep -n "Traceback\|Error\|Killed\|  earth " $D/out.log | cut -c1-330; grep -q "Traceback\|Killed" $D/out.log && { echo BUILD FAILED; exit 1; }
[ -n "$NOSWEEP" ] && exit
cp $D/$T.* map_data/ 2>/dev/null
E=${A%,*}; N=${A#*,}
G=/home/claude/tools/Godot_v4.7.2-stable_linux.x86_64
/tmp/heavy.sh $G --headless --path . --fixed-fps 60 res://tests/lane_sweep_test.tscn -- map=$T out=res://map_data/$T.sweep.json "area=$((E-1000)),$((N-1000)),$((E+1000)),$((N+1000))" > $D/sweep.log 2>&1
python3 $(dirname "$0")/cmp.py $T,$E,$N
