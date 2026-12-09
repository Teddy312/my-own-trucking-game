#!/bin/bash
# snap.sh <name>  - freeze the generator code (tools/ + data/) in /tmp/jx/snap/<name>; run area builds on it with
# MAPCODE=/tmp/jx/snap/<name>/tools/map so the working copy can be edited while a chain of builds runs
D=/tmp/jx/snap/$1; rm -rf $D; mkdir -p $D
cd /home/claude/my-own-trucking-game && cp -r tools data $D/ && echo $D/tools/map
