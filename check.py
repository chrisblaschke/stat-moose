import sys,time,espn,engine
S=engine.S
def picks(pid,seasons): return [(y,e,t) for y in seasons for e,t in espn.season_games(pid,y)['games'] if t==2]
if __name__=='__main__':
    for pid,ys in (('5041939',(2026,2027)),('3945274',(2019,2020))):
        for y in ys:
            t=time.time(); G=engine.build(pid,picks(pid,[y])); n=len(G)
            s=lambda k,seg=(0,1):sum(g['seg'][x]['p'][S[k]] for g in G for x in seg)
            sec=[sum(g['seg'][x]['sec'] for g in G) for x in (0,1)]
            on=lambda side,i:sum(g['seg'][x]['on'][side][i] for g in G for x in (0,1))
            po=[sum(g['seg'][x]['on'][2][j] for g in G for x in (0,1)) for j in (0,1)]; pf=[sum(g['seg'][x]['off'][2][j] for g in G for x in (0,1)) for j in (0,1)]
            off=lambda side,i:sum(g['seg'][x]['off'][side][i] for g in G for x in (0,1))
            P=S['pts']
            b=sum(g['bpm'][0]*sum(sum(g['seg'][x]['on'][2]) for x in (0,1)) for g in G)/(2*sum(po)/2)
            print(pid,y,n,'ppg',s('pts')/n,'noGT',s('pts',(0,))/n,s('ast',(0,))/n,'min',sum(sec)/60/n,'box',sum(g['min'] for g in G)/n,'gt min',sec[1]/60,'poss',sum(po)/2,sum(pf)/2,
              'on',100*on(0,P)/po[0],100*on(1,P)/po[1],'off',100*off(0,P)/pf[0],100*off(1,P)/pf[1],'BPM',b,'time',round(time.time()-t,1))
            bad=sum(abs(sum(g['seg'][x]['sec'] for x in (0,1))/60-g['min'])>1.01 for g in G); print('  minute mismatches',bad,[ (g['d'],round(sum(g['seg'][x]['sec'] for x in (0,1))/60,1),g['min']) for g in G if abs(sum(g['seg'][x]['sec'] for x in (0,1))/60-g['min'])>1.01][:6], 'pm diff',sum(abs(g['pm']-sum(g['seg'][x]['on'][0][P]-g['seg'][x]['on'][1][P] for x in (0,1))) for g in G)/n, 'tov pbp', sum(1 for g in G))
