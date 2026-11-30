#!/bin/bash
# usage: chain.sh "<tag> <e,n> [args]" ...   one area after another; results in /tmp/<tag>.cmp
for x in "$@"; do set -- $x; T=$1; A=$2; shift 2; $(dirname "$0")/ab.sh $T $A "$@" > /tmp/$T.out 2>&1; python3 $(dirname "$0")/cmp.py $T,$A > /tmp/$T.cmp 2>&1; done
