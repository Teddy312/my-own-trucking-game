#!/bin/bash
# chain2.sh "<tag> <e,n> [args]" ...  : rebuild from roads when the tag has a region checkpoint, else fresh
A=/home/claude/my-own-trucking-game/tools/audit/area
for x in "$@"; do set -- $x; T=$1; P=$2; shift 2
  if [ -f /home/claude/mapwork/$T/cache/region.pkl ]; then $A/re.sh $T $P roads "$@" > /tmp/$T.cmp 2>&1
  else $A/ab.sh $T $P "$@" > /tmp/$T.out 2>&1; python3 $A/cmp.py $T,$P > /tmp/$T.cmp 2>&1; fi
done
echo done > /tmp/chain2.${CHAIN:-x}.done
