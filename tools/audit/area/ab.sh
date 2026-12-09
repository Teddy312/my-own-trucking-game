#!/bin/bash
# usage: ab.sh <tag> <e,n> [extra build args]  - fresh area build (keeps checkpoints) + lane sweep of the area
T=$1; A=$2; shift 2
D=/home/claude/mapwork/$T
cd /home/claude/my-own-trucking-game
rm -rf $D; mkdir -p $D/cache
/tmp/heavy.sh python3 ${MAPCODE:-tools/map}/build_map.py /home/claude/mapwork/rotterdam_a15.ndjson.gz $D --ahn /home/claude/mapwork/ahn --official /home/claude/mapwork/official_rotterdam.ndjson.gz --bgt /home/claude/mapwork/bgt --stages $D/cache --area $A --name $T --jobs 2 "$@" > $D/out.log 2>&1
grep -n "BGT roads\|Traceback\|Error\|Killed" $D/out.log
cp $D/$T.* map_data/ 2>/dev/null
E=${A%,*}; N=${A#*,}
G=/home/claude/tools/Godot_v4.7.2-stable_linux.x86_64
/tmp/heavy.sh $G --headless --path . --fixed-fps 60 res://tests/lane_sweep_test.tscn -- map=$T out=res://map_data/$T.sweep.json "area=$((E-1000)),$((N-1000)),$((E+1000)),$((N+1000))" > $D/sweep.log 2>&1
grep "^lane sweep: [0-9]* cells,\|RESULT" $D/sweep.log | tail -3
python3 - <<PY
import json,collections
p=json.load(open('map_data/$T.sweep.json'))['problems']
c=collections.Counter((x['kind'][6:],x['sev']) for x in p)
print('$T',len(p),'errors',sum(1 for x in p if x['sev']=='error'),dict(c))
PY
