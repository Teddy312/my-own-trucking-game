import json,math,sys,os
U='/mnt/user-data/uploads/My own trucking game/Game/my-own-trucking-game/map_data/'
N=json.load(open(U+'rotterdam_a15.sweep.json'))['problems']
J=json.load(open(U+'rotterdam_a15_bgt.sweep.json'))['problems']
def s(P): return f"{len(P)} problems, {sum(1 for x in P if x['sev']=='error')} errors ({sum(x['length'] for x in P if x['sev']=='error'):.0f} m)"
show = '-v' in sys.argv
for a in sys.argv[1:]:
    if a.startswith('-'): continue
    t,e,n=a.split(','); e=float(e); n=float(n)
    f=f'/home/claude/my-own-trucking-game/map_data/{t}.sweep.json'
    if not os.path.exists(f): print(t,'no sweep yet'); continue
    p=json.load(open(f))['problems']
    Nb=[x for x in N if abs(x['e']-e)<1000 and abs(x['n']-n)<1000]; Jb=[x for x in J if abs(x['e']-e)<1000 and abs(x['n']-n)<1000]
    print(t,'now',s(p),'| normal',s(Nb),'| trial before',s(Jb))
    def near(x,P): return any(math.hypot(x['e']-y['e'],x['n']-y['n'])<25 and x['kind']==y['kind'] for y in P)
    # (new = not in the BGT map's whole-map sweep, the baseline since BGT surfaces are the default; "osm" = also
    # not in the OSM-only map's)
    for x in p:
        if (x['sev']=='error' or show) and not near(x,Jb): print('  NEW' + (' (osm too)' if not near(x,Nb) else ''), x['sev'], x['msg'][:150], round(x['e']),round(x['n']), 'hd',x['heading'],'side',x.get('side'))
    gone = [x for x in Jb if x['sev']=='error' and not near(x,p)]
    print(f"  gone: {len(gone)} errors of the baseline ({sum(x['length'] for x in gone):.0f} m)")
