'use strict';
// The NBA app keeps its original numeric IDs. All other IDs include the provider's league.
const sports=(()=>{
  const labels={nba:'NBA',nfl:'NFL',mlb:'MLB',nhl:'NHL',wnba:'WNBA',cfb:'College football',ncaam:'Men’s college basketball',ncaaw:'Women’s college basketball',soccer:'Soccer'};
  const coverage='NFL 1993 · MLB 1901 · NHL 1917–18 · WNBA 2003 · College football 2004 · College basketball: men 2004–05, women 2009–10 · Domestic soccer 2001 (varies by league).';
  const sides=['a','b'], league=id=>labels[id.split(':')[0]]?id.split(':')[0]:'nba';
  const active=()=>sides.some(s=>league(st[s])!=='nba'), chosen=new Map();
  const fmtYear=(y,sport)=>['nhl','ncaam','ncaaw'].includes(sport)?sea(y):String(y);
  let sport,role,roles,request,noReplay=false;

  /* The player picker: type, move with the arrows, Enter. */
  function search(side,lone){
    const dlg=$('#dlg'),q=$('#q'),res=$('#res'),other=league(st[side==='a'?'b':'a']);let hits=[],debounce,due=false,go=false;
    q.value='';q.maxLength=60;q.placeholder=lone?`Now pick another ${labels[other]} player`:'Search any player, any sport';
    const say=(...lines)=>{hits=[];res.innerHTML=lines.map(l=>`<li class="none" role="presentation">${l}</li>`).join('');walk.none()};
    const pick=i=>{const p=hits[i];if(!p)return;chosen.set(p.id,p);dlg.close();
      if(league(st[side])!==p.sport)Object.assign(st,{basis:'game',ty:2,n:0,sa:0,sb:0,garb:p.sport==='nba'?1:0});
      st[side]=p.id;st['s'+side]=0;if(st.a===st.b){st.mode='season';st.sa=st.sb=0} // against himself, only his seasons make sense
      st.over={};load();const to=side==='a'?'b':'a';if(league(st[to])!==p.sport)search(to,1)}; // the other one has to come from the same league
    const walk=ui.nav(q,res,pick);
    const hint=()=>lone?say(`${labels[other]} players only compare with each other.`):say('Search by name, in any league.','First seasons covered: '+coverage);hint();
    dlg.showModal();q.focus();
    q.oninput=()=>{
      clearTimeout(debounce);request?.abort();const s=q.value.trim();walk.none();go=false;due=s.length>1;if(!due)return hint(); // the names on screen answer the last search, so Enter waits for the new ones
      debounce=setTimeout(async()=>{
        request=new AbortController();const signal=request.signal;
        if(!hits.length)say('Searching…');
        try{
          const get=async path=>{const r=await fetch(path+'?q='+encodeURIComponent(s),{signal});if(!r.ok)throw Error();return r.json()};
          // Keep historical NBA results supplied by the main search as well.
          const [all,nba]=await Promise.allSettled([get('/api/sports/search'),get('/api/search')]);
          if(signal.aborted||s!==q.value.trim())return;
          if(!all.value&&!nba.value)throw Error();
          // The main search knows every NBA player and drops ESPN's empty duplicate profiles, so it goes first. Anyone it had no room for follows.
          const more=all.value||[],nbaHits=nba.value||[],teams=Object.fromEntries(more.filter(p=>p.sport==='nba').map(p=>[p.id,p.team]));
          const found=[...nbaHits.map(p=>({...p,sport:'nba',team:p.years||teams[p.id]})),...more.filter(p=>p.sport!=='nba'||!nbaHits.some(x=>x.id===p.id||x.name===p.name))];
          for(const p of found)if(p.sport!=='nba')p.id=p.sport+':'+p.id;
          const priority=p=>2*Number(p.name.toLowerCase()===s.toLowerCase())+(lone?4:1)*Number(p.sport===other);
          found.sort((a,b)=>priority(b)-priority(a));
          if(!found.length)return say('No matching players. Try a surname.');
          hits=found;res.innerHTML=hits.map(p=>ui.option({html:`<span>${esc(p.name)}</span><small>${labels[p.sport]}${p.pos&&p.pos!=='-'?' · '+esc(p.pos):''} · ${esc(p.team||'Team unavailable')}</small>`})).join('');walk.mark(0);res.scrollTop=0;due=false;if(go)pick(0);
        }catch{if(!signal.aborted)say('Search isn’t working right now.')}
      },220);
    };
    q.onkeydown=x=>{if(x.key==='Enter'&&due)go=true};
    dlg.onclose=()=>{clearTimeout(debounce);request?.abort()};
  }

  const kind=(p,id)=>labels[league(id)]+(p.pos&&p.pos!=='-'?' · '+esc(p.pos):'');
  const known=id=>chosen.get(id),meet=bio=>chosen.set(String(bio.id),bio);
  function notice(msg){
    paint(head(2),trouble(msg,'<button type="button" class="btn pri" data-one>Try one season</button><button type="button" class="btn bare" data-flagg>Back to the NBA</button>'));
  }
  function position(p){
    const v=p.games[0]?.v||{};
    if(sport==='nhl')return p.bio.pos==='G'?'goalie':'skater';
    if(sport==='soccer')return ['G','GK'].includes(p.bio.pos)?'keeper':'field';
    if(['nfl','cfb'].includes(sport)){
      if(p.bio.pos==='QB'||p.games.some(g=>'passingAttempts' in g.v))return 'qb';
      if('totalTackles' in v)return 'defense';
      if('receptions' in v||'rushingAttempts' in v)return 'skill';
      if('fieldGoalsMade' in v)return 'kicker';
      return null;
    }
    return 'basketball';
  }
  async function compare(me){
    for(const s of sides)if(D?.[s]?.bio?.id===st[s])chosen.set(st[s],D[s].bio);
    if(sport!==league(st.a)){sport=league(st.a);role=null;roles=[]}
    if(sport!==league(st.b)){
      paint(players(1),`<div class="empty"><h1 class="ans">Pick two players in the same league</h1><p>${labels[sport]} and ${labels[league(st.b)]} use different stats. Change either player to fix the matchup.</p><div class="act">${sides.map(s=>`<button type="button" class="btn" data-p="${s}">Change ${esc(known(st[s])?.name||'this player')}</button>`).join('')}</div></div>`);
      return;
    }
    if(!st.n&&st.mode==='first')st.n=({nfl:17,cfb:12,soccer:20})[sport]||30;
    const slow=st.mode==='career'&&['soccer','wnba'].includes(sport);
    paint(head(1),outline(`Loading games…${slow?' The first full career can take a minute.':''}`));
    async function fetchPlayer(s){
      const params=new URLSearchParams({sport,pid:st[s].split(':')[1],mode:st.mode,n:st.n,season:st['s'+s],ty:st.ty});
      const r=await fetch('/api/sports/player?'+params),d=await r.json();
      if(!r.ok)throw new Error(d.detail||'Game logs are unavailable.');return d;
    }
    try{
      const [a,b]=await Promise.all(sides.map(fetchPlayer));if(me!==run)return;
      if(st.mode==='season'&&st.a===st.b&&!st.sa&&!st.sb&&a.seasons.length>1){[st.sa,st.sb]=a.seasons.slice(-2);return load(0)}
      D={a,b};for(const s of sides){chosen.set(st[s],D[s].bio);if(st.mode==='season'&&!D[s].seasons.includes(st['s'+s]))st['s'+s]=D[s].seasons.at(-1)}
      roles=sport==='mlb'?a.bio.roles.filter(x=>b.bio.roles.includes(x)):[];
      role=sport==='mlb'?(roles.includes(st.role)?st.role:roles[0]):position(a)===position(b)?position(a):null;
      if(!role&&a.games.length&&b.games.length)return notice('These players don’t share a role we can compare. Try two hitters, two quarterbacks or two players at the same position.');
      role=role||position(a)||position(b)||'basketball';
      if(!['game','total','rate','poss'].includes(st.basis)||st.basis==='poss'&&sport!=='wnba')st.basis='game';
      ready=true;save();draw();
    }catch(e){if(me===run)notice(e.message)}
  }

  const rates={qb:['Per 100 passes','passingAttempts',100],skill:['Per 100 touches','touches',100],defense:['Per 17 games','games',17],kicker:['Per 17 games','games',17],
    hitting:['Per 600 PA','plateAppearances',600],pitching:['Per 9 innings','outs',27],skater:['Per 60 min','minutes',60],goalie:['Per 60 min','minutes',60],
    field:['Per 90 min','minutes',90],keeper:['Per 90 min','minutes',90],basketball:['Per 36 min','minutes',36]};
  function passer(v){
    const n=v.passingAttempts;if(!n)return NaN;
    if(sport==='cfb')return (8.4*v.passingYards+330*v.passingTouchdowns+100*v.completions-200*v.interceptions)/n;
    return [(v.completions/n-.3)*5,(v.passingYards/n-3)*.25,v.passingTouchdowns/n*20,2.375-v.interceptions/n*25]
      .reduce((s,x)=>s+Math.max(0,Math.min(2.375,x)),0)*100/6;
  }
  // A category is either an additive count scaled to the chosen basis, or a
  // function of the pooled counts. Missing components propagate through sums.
  function sections(){
    const groups=[],countFormat=x=>st.basis==='total'&&Number.isInteger(x)?String(x):F2(x);
    let group;
    const section=name=>{group=[];groups.push([name,group])};
    const metric=(key,name,f,fmt=F2,low=false,tip='')=>group.push([key,name,tip||(low?'Lower is better':''),fmt,low,f]);
    const count=(k,label,low=false)=>metric(k,label,(v,scale)=>v[k]*scale,countFormat,low);
    const pct=(k,label,a,b,low=false)=>metric(k,label,v=>v[a]/v[b],P1,low);
    if(role==='qb'){
      section('Passing');count('passingYards','Passing yards');count('passingTouchdowns','Passing TDs');count('interceptions','Interceptions',true);count('sacks','Sacks taken',true);
      section('Passing efficiency');metric('rating',sport==='cfb'?'NCAA passer rating':'Passer rating',passer,F1);pct('completion','Completion %','completions','passingAttempts');
      metric('ypa','Yards per pass',v=>v.passingYards/v.passingAttempts);pct('tdRate','TD rate','passingTouchdowns','passingAttempts');pct('intRate','Interception rate','interceptions','passingAttempts',true);
    }
    if(role==='qb'||role==='skill'){
      if(role==='skill'){
        section('Receiving');count('receivingYards','Receiving yards');count('receptions','Catches');count('receivingTouchdowns','Receiving TDs');
        metric('ypr','Yards per catch',v=>v.receivingYards/v.receptions);
        if(sport==='nfl'){pct('catch','Catch rate','receptions','receivingTargets');metric('ypt','Yards per target',v=>v.receivingYards/v.receivingTargets)}
      }
      section('Rushing');count('rushingYards','Rushing yards');count('rushingTouchdowns','Rushing TDs');metric('ypc','Yards per carry',v=>v.rushingYards/v.rushingAttempts);
      if(role==='skill'&&sides.every(s=>['RB','FB','HB'].includes(D[s].bio.pos)))groups.reverse();
      if(role==='skill'){
        section('From scrimmage');count('scrimmage','Total yards');count('scores','Total TDs');metric('yptouch','Yards per touch',v=>v.scrimmage/v.touches);count('fumblesLost','Fumbles lost',true);
      }
    }
    if(role==='defense'){
      section('Stops');count('totalTackles','Tackles');count('soloTackles','Solo tackles');count('sacks','Sacks');count('passesDefended','Passes defended');
      section('Takeaways');count('interceptions','Interceptions');count('interceptionYards','Return yards');count('interceptionTouchdowns','Pick-sixes');count('fumblesForced','Forced fumbles');count('fumblesRecovered','Fumbles recovered');
    }
    if(role==='kicker'){
      section('Kicking');count('fieldGoalsMade','Field goals');pct('fgp','Field goal %','fieldGoalsMade','fieldGoalAttempts');count('extraPointsMade','Extra points');pct('xp','Extra point %','extraPointsMade','extraPointAttempts');
    }
    if(role==='hitting'){
      const obp=v=>(v.hits+v.baseOnBalls+v.hitByPitch)/(v.atBats+v.baseOnBalls+v.hitByPitch+v.sacFlies),slg=v=>v.totalBases/v.atBats;
      section('At the plate');metric('avg','Batting average',v=>v.hits/v.atBats,W3);metric('obp','On-base %',obp,W3);metric('slg','Slugging',slg,W3);metric('ops','OPS',v=>obp(v)+slg(v),W3);
      section('Production');count('hits','Hits');count('homeRuns','Home runs');count('rbi','Runs batted in');count('runs','Runs');count('doubles','Doubles');count('triples','Triples');
      section('Discipline & running');pct('bb','Walk rate','baseOnBalls','plateAppearances');pct('so','Strikeout rate','strikeOuts','plateAppearances',true);count('stolenBases','Steals');count('caughtStealing','Caught stealing',true);
    }
    if(role==='pitching'){
      section('Run prevention');metric('era','ERA',v=>27*v.earnedRuns/v.outs,F2,true);metric('whip','WHIP',v=>3*(v.hits+v.baseOnBalls)/v.outs,F2,true);
      count('homeRuns','Home runs allowed',true);count('hits','Hits allowed',true);
      section('Command');count('strikeOuts','Strikeouts');count('baseOnBalls','Walks',true);metric('kbb','Strikeouts per walk',v=>v.strikeOuts/v.baseOnBalls);
      pct('kp','Strikeout rate','strikeOuts','battersFaced');pct('bbp','Walk rate','baseOnBalls','battersFaced',true);
      section('Decisions');count('wins','Wins');count('losses','Losses',true);count('saves','Saves');count('holds','Holds');count('blownSaves','Blown saves',true);
    }
    if(role==='skater'){
      section('Scoring');count('points','Points');count('goals','Goals');count('assists','Assists');count('shots','Shots');pct('sh','Shooting %','goals','shots');
      section('Special teams & impact');count('powerPlayGoals','Power-play goals');count('powerPlayPoints','Power-play points');count('shorthandedPoints','Shorthanded points');count('gameWinningGoals','Game winners');count('plusMinus','Plus/minus');count('pim','Penalty minutes',true);
    }
    if(role==='goalie'){
      section('In net');metric('svp','Save %',v=>v.saves/v.shotsAgainst,W3);metric('gaa','Goals against per 60',v=>60*v.goalsAgainst/v.minutes,F2,true);count('saves','Saves');count('shutouts','Shutouts');count('wins','Wins');
    }
    if(role==='field'||role==='keeper'){
      if(role==='field'){
        section('Attack');count('totalGoals','Goals');count('goalAssists','Assists');count('nonPenalty','Non-penalty goals');count('totalShots','Shots');count('shotsOnTarget','On target');pct('conversion','Shot conversion','totalGoals','totalShots');pct('accuracy','Shot accuracy','shotsOnTarget','totalShots');
      }else{section('In goal');count('saves','Saves');count('goalsConceded','Goals conceded',true);count('cleanSheet','Clean sheets');metric('sv','Save %',v=>v.saves/(v.saves+v.goalsConceded),P1)}
      section('Discipline');count('foulsSuffered','Fouls drawn');count('foulsCommitted','Fouls committed',true);count('yellowCards','Yellow cards',true);count('redCards','Red cards',true);
    }
    if(role==='basketball'){
      section('Scoring');count('points','Points');count('three','Three-pointers');count('ft','Free throws made');
      section('Shooting');pct('fgp','Field goal %','fg','fga');pct('threep','Three-point %','three','threea');pct('ftp','Free throw %','ft','fta');
      metric('efg','Effective FG%',v=>(v.fg+.5*v.three)/v.fga,P1);metric('ts','True shooting',v=>v.points/v.attempts,P1);
      if(sport==='wnba')metric('rts','True shooting vs. WNBA',v=>100*(v.points-v.expected)/v.attempts,SG,false,'Points vs. season average');
      section('Playmaking');count('assists','Assists');count('turnovers','Turnovers',true);metric('ato','Assists per turnover',v=>v.assists/v.turnovers);
      section('Rebounding & defense');count('rebounds','Rebounds');count('blocks','Blocks');count('steals','Steals');count('fouls','Fouls',true);
      if(sport==='wnba'){section('Play-by-play');count('clutch','Clutch points');count('assistedPoints','Points from assists')}
    }
    return groups;
  }

  function vector(g){
    const v={...(sport==='wnba'&&st.garb&&g.normal||g.v),games:1};
    if(role==='skill')Object.assign(v,{touches:v.rushingAttempts+v.receptions,scrimmage:v.rushingYards+v.receivingYards,scores:v.scores??(v.rushingTouchdowns+v.receivingTouchdowns)});
    if(role==='field')v.nonPenalty=v.totalGoals-v.penaltyKickGoals;
    if(role==='basketball')v.attempts=2*(v.fga+.44*v.fta);
    return v;
  }
  const coverageFor=s=>D[s].coverage?.[sport==='mlb'?role:'*'];
  function fullLine(s,gs,year){
    const c=coverageFor(s);
    if(!c||c.prefix||st.garb&&sport==='wnba'||st.basis==='poss')return;
    const line=year?c.years[year]:c.total;
    const logged=year?(c.logged[year]||0):Object.values(c.logged).reduce((n,x)=>n+x,0);
    // A published line is never another appearance or a resampling unit.
    if(line?.games&&gs.length===logged)return line;
  }
  function sample(gs,metrics,line){
    const rows=gs.map(vector),keys=Object.keys(rows[0]||{}),vs=rows.map(v=>Float64Array.from(keys,k=>v[k]));
    return function total(random){
      const sums=new Float64Array(keys.length),v={};
      for(let i=0;i<vs.length;i++){
        const row=vs[random?Math.floor(random()*vs.length):i];
        for(let j=0;j<sums.length;j++)sums[j]+=row[j];
      }
      if(!line||random||line.games===gs.length)keys.forEach((k,j)=>v[k]=sums[j]);
      if(line&&!random){
        Object.assign(v,line);
        if(role==='basketball')v.attempts=2*(v.fga+.44*v.fta);
        if(role==='skill')Object.assign(v,{touches:v.rushingAttempts+v.receptions,scrimmage:v.rushingYards+v.receivingYards,scores:v.rushingTouchdowns+v.receivingTouchdowns});
        if(role==='field')v.nonPenalty=v.totalGoals-v.penaltyKickGoals;
      }
      const [,unit,n]=rates[role],scale=st.basis==='total'?1:st.basis==='rate'?n/v[unit]:st.basis==='poss'?100/v.possessions:1/v.games;
      const out={};for(const [k,,,,,fn] of metrics)out[k]=fn(v,scale);return out;
    };
  }
  function score(a,b,metrics){
    const j={a:0,b:0,t:0,w:{}};
    for(const [k,,,fmt,low] of metrics){
      if(!Number.isFinite(a[k])||!Number.isFinite(b[k]))continue;
      const w=fmt(a[k])===fmt(b[k])?'t':(a[k]>b[k])!==!!low?'a':'b';j.w[k]=w;j[w]++;
    }
    return j;
  }
  async function bootstrap(A,B,metrics,mine){
    let seed=7;const rnd=()=>((seed=(seed*1664525+1013904223)>>>0)/4294967296),c={};
    let start=performance.now();
    for(let i=0;i<300;i++){
      if(performance.now()-start>12){
        await new Promise(resolve=>setTimeout(resolve,0));
        if(timer!==mine)return null;
        start=performance.now();
      }
      const a=A(rnd),b=B(rnd);
      for(const [k,,,,low] of metrics){
        const diff=(a[k]-b[k])*(low?-1:1);c[k]=(c[k]||0)+(!Number.isFinite(diff)||!diff ? .5 : diff>0?1:0);
      }
    }
    for(const k in c)c[k]/=300;return c;
  }

  const columns={qb:['passingYards','passingTouchdowns','interceptions','rating'],skill:['scrimmage','rushingYards','receivingYards','scores'],defense:['totalTackles','sacks','interceptions'],kicker:['fieldGoalsMade','fgp'],
    hitting:['homeRuns','rbi','avg','ops'],pitching:['wins','strikeOuts','era','whip'],skater:['goals','assists','points'],goalie:['wins','svp','gaa'],
    keeper:['saves','goalsConceded','cleanSheet'],field:['totalGoals','goalAssists','totalShots'],basketball:['points','rebounds','assists','ts']};
  function table(games,metrics,byYear){
    const cols=columns[role].map(k=>metrics.find(m=>m[0]===k));
    const rows=sides.flatMap((s,i)=>{
      const gs=games[i];
      const years=new Set(gs.map(g=>g.s));
      if(byYear&&fullLine(s,gs))for(const y in coverageFor(s).years)years.add(+y);
      return (byYear?[...years].sort((a,b)=>a-b):[null]).map(y=>{
        const group=y?gs.filter(g=>g.s===y):gs,line=byYear&&fullLine(s,group,y),m=sample(group,cols,line)();
        return `<tr><td class="l">${color(s,nm(s))}${y&&!twin()?' '+fmtYear(y,sport):''}</td><td>${line?.games??group.length}</td>${cols.map(([k,,,fmt])=>`<td>${Number.isFinite(m[k])?fmt(m[k]):'–'}</td>`).join('')}</tr>`;
      });
    });
    return `<div class="scroll"><div class="wrap" tabindex="0" role="region" aria-label="${byYear?'Season by season':'Head to head'}"><table class="tbl"><thead><tr><th class="l">${byYear?'Season':'Player'}</th><th${stat('G')}>G</th>${cols.map(([,label])=>`<th${stat(label)&&' tabindex="0"'+stat(label)}>${label}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div></div>`;
  }
  function meetings([ga,gb],metrics){
    const opponents=new Map(gb.map(g=>[g.id,g]));
    const a=ga.filter(g=>opponents.has(g.id)&&opponents.get(g.id).tm!==g.tm);
    if(!a.length)return '<p>No meetings in these games.</p>';
    return table([a,a.map(g=>opponents.get(g.id))],metrics,false)+`<details id="met"><summary>${icon('chevron-right')}${a.length} head-to-head games</summary>${a.map(g=>`<div class="gm two"><span class="d">${day(g.d)}</span><span class="o">${esc(g.tm)} ${g.h?'vs.':'at'} ${esc(g.opp)}</span><span class="s">${line(g)} / ${line(opponents.get(g.id))}</span></div>`).join('')}</details>`;
  }
  function line(g){
    const v=vector(g),stats={qb:['passingYards yd','passingTouchdowns TD'],skill:['scrimmage yd','scores TD'],defense:['totalTackles tackles','sacks sacks'],kicker:['fieldGoalsMade FG'],hitting:['hits H','homeRuns HR','rbi RBI'],pitching:['strikeOuts K','earnedRuns ER'],skater:['goals G','assists A'],goalie:['saves SV','goalsAgainst GA'],field:['totalGoals G','goalAssists A'],keeper:['saves SV','goalsConceded GA'],basketball:['points pts','rebounds reb','assists ast']};
    return stats[role].map(pair=>{const [k,label]=pair.split(' ');return `${Number.isFinite(v[k])?v[k]:'–'} ${label}`}).join(' · ');
  }
  const kept=(s,g)=>st.over[s+g.id]!==false;
  function logs(s,games){
    return `<details id="log${s}"><summary>${icon('chevron-right')}${esc(full(s))}<span class="n">${games.filter(g=>kept(s,g)).length} of ${games.length} used</span></summary><div></div></details>`;
  }
  function gameRows(s,games){
    return games.map(g=>`<label class="gm${kept(s,g)?'':' out'}"><input type="checkbox" data-g="${s+g.id}" ${kept(s,g)?'checked':''}><span class="d">${day(g.d)}</span><span class="o">${esc(g.tm)} ${g.h?'vs.':'at'} ${esc(g.opp)}${sport==='wnba'&&st.garb&&!g.normal?' · Garbage time included':''}${g.ty===3?' · Postseason':''}</span><span class="s">${line(g)}</span></label>`).join('');
  }
  /* The settings, worded for each sport. Only the WNBA has the plays to cut garbage time or count possessions. */
  const TYPES={2:'Regular season',3:'Postseason',0:'Both'},MODES={first:'First games',season:'One season',career:'Whole career'};
  const bases=()=>({game:'Per game',...(role&&rates[role]?{rate:rates[role][0]}:{}),...(sport==='wnba'&&!noReplay?{poss:'Per 100 poss.'}:{}),total:'Totals'});
  function head(wait){
    if(league(st.a)!==league(st.b))return players(1);
    return players(wait,y=>fmtYear(y,league(st.a)))+`<div class="bar" role="group" aria-label="Settings">${drop('mode',st.mode==='first'?`First ${st.n||''} games`:MODES[st.mode],'Which games','The start of each career, one season each, or everything.')}${drop('ty',TYPES[st.ty],'Season type')}${drop('basis',bases()[st.basis]||'Per game','Rate','How counting stats are evened out.')}${roles?.length>1?drop('role',role==='pitching'?'Pitching':'Hitting','Role','He has done both.'):''}${asking.add()}
      ${sport==='wnba'&&!noReplay?`<span class="cuts"><button type="button" class="btn bare" data-set="out" aria-haspopup="dialog"${tip('What to leave out','Garbage time.')}>${icon('list-filter')}Leave out</button>${st.garb?cutChip('garb','No garbage time','Garbage time','Cuts the minutes after a game was decided.'):''}</span>`:''}</div>`;
  }
  const cut=v=>{st.garb=v;redo(draw)};
  const choose=(key,title,list,run)=>a=>ui.menu(a,{title,items:Object.entries(list()).map(([k,t])=>({t,on:String(key==='role'?role:st[key])===k,run:()=>run(k)}))});
  const yearMenu=s=>a=>{const d=mine(s,1);if(d)ui.menu(a,{title:`Season for ${d.bio.last}`,items:[...d.seasons].reverse().map(y=>({t:fmtYear(y,sport),on:y===st['s'+s],run:()=>{st['s'+s]=y;st.over={};load()}}))})};
  const settings={
    mode:a=>ui.menu(a,{title:'Which games',num:st.mode==='first'?{v:st.n,label:'How many games',max:5000,set:n=>{st.n=Math.max(1,Math.min(5000,n));st.over={};load()}}:null,items:Object.entries(MODES).map(([k,t])=>({t,on:st.mode===k,run:()=>k===st.mode||again({mode:k})}))}),
    ty:choose('ty','Season type',()=>TYPES,k=>again({ty:+k})),
    basis:choose('basis','Rate',bases,k=>{st.basis=k;redo(draw)}),
    role:choose('role','Role',()=>({hitting:'Hitting',pitching:'Pitching'}),k=>{role=st.role=k;st.over={};redo(draw)}),
    sa:yearMenu('a'),sb:yearMenu('b'),
    out:a=>{ui.pop(a,'What to leave out',`<p class="ph">Leave out</p><label class="sw"><span>Garbage time<small>Cuts the minutes after a game was decided.</small></span><input type="checkbox" role="switch" data-f="garb" ${st.garb?'checked':''}></label>`).onchange=x=>{if(x.target.dataset.f)cut(+x.target.checked)}}};
  function bindLogs(all){
    sides.forEach((s,i)=>{
      const log=$('#log'+s),list=log.lastElementChild;
      log.ontoggle=()=>{if(log.open&&!list.firstChild)list.innerHTML=gameRows(s,all[i])};
      log.ontoggle();
      log.onchange=event=>{
        const box=event.target,id=box.dataset.g,top=box.getBoundingClientRect().top;
        if(box.checked)delete st.over[id];else st.over[id]=false;save(1);draw();
        const next=$(`[data-g="${id}"]`);next.focus({preventScroll:true});scrollBy(0,next.getBoundingClientRect().top-top);
      };
    });
  }
  function draw(){
    clearTimeout(timer);
    const opened=Array.from(document.querySelectorAll('details[id][open]'),el=>el.id);
    const all=sides.map(s=>D[s].games.filter(g=>!g.role||g.role===role));
    const games=all.map((gs,i)=>gs.filter(g=>kept(sides[i],g)));
    const notes=sides.flatMap(s=>D[s].notes.map(note=>`${nm(s)}: ${esc(note)}`));
    const incomplete=sides.some(s=>Object.keys(coverageFor(s)?.short||{}).length);
    noReplay=sport==='wnba'&&(incomplete||games.some(gs=>gs.some(g=>!g.normal)));
    if(noReplay){
      st.garb=0;if(st.basis==='poss')st.basis='game';save();notes.push('Some games lack reliable substitutions. Garbage time and possession rates are unavailable for this stretch.');
    }
    if(sport==='soccer'&&all.some(gs=>gs.some(g=>g.s<2005)))notes.push('Early soccer records are incomplete. Some games, minutes and shot counts are missing.');
    if(st.mode==='first'&&all.some(gs=>gs.length<st.n))notes.push(`Requested ${st.n} games each. Showing all available up to that limit.`);
    const lines=sides.map((s,i)=>fullLine(s,games[i]));
    const gap=s=>{
      const c=coverageFor(s);
      if(!c||!Object.keys(c.short).length)return '';
      const logged=Object.values(c.logged).reduce((n,x)=>n+x,0),total=c.total.games;
      if(c.prefix||!total||logged>=total)return ` · Incomplete game logs: ${Object.keys(c.short).join(', ')}`;
      const whose=sport==='wnba'||sport==='ncaaw'?'her ':'';
      const feed=({mlb:'MLB',nhl:'NHL'})[sport]||'ESPN';
      const why=sport==='mlb'&&role==='hitting'?'some appearances have no batting line':`${feed} has no box score for the other ${total-logged}`;
      return ` · ${logged} of ${whose}${total} games in the log; ${why}. ${lines[sides.indexOf(s)]?'Published totals used where available.':'Only selected game logs count.'}`;
    };
    const intro=notes.map(t=>`<p class="mut">${t}</p>`).join('');
    const source=({mlb:'MLB Stats API',nhl:'NHL game logs'})[sport]||'ESPN';
    const foot=`</section><footer class="notes"><p>${source}${sport==='wnba'?' and Basketball Reference season totals':''}. First available seasons: ${coverage} ${['wnba','mlb','nhl'].includes(sport)?'Whole seasons use published totals where available. Game selections, meetings and redraws use only available box scores.':'Early records may be incomplete. This comparison uses available games only.'}</p></footer>`;
    const method=`<section><h2>About the numbers</h2><p>Rates use the totals from the games you pick. A dash means a stat is missing or has no chances. It doesn’t count as a win or tie.</p><p>A clear win means the same player led in at least 90% of 300 random redraws of both sets of games. Overlapping categories aren’t independent.</p>
    ${sport==='wnba'?'<p>Substitutions and possessions use 10-minute quarters. Garbage time starts late in the fourth with a lasting big lead and two or fewer starters on one side. Clutch means within five in the last five minutes or overtime.</p>':''}
    ${sport==='soccer'?'<p>Domestic leagues only, grouped by starting year. US league playoffs count as postseason. MLS assists include secondary assists. No cups or internationals.</p>':''}</section>`;
    const logHTML=`<section><div class="h"><h2>Pick the games yourself</h2>${undo()}</div><p class="mut">Uncheck a game to leave it out.</p>${sides.map((s,i)=>logs(s,all[i])).join('')}`;
    document.title=`${tag('a')} vs. ${tag('b')} · ${twin()?D.a.bio.last:labels[sport]}`;
    let body='';
    document.body.dataset.ready='';
    if(games.some((gs,i)=>!gs.length&&!lines[i])){
      body=`${sides.filter(gap).map(s=>`<p>${nm(s)}${gap(s)}</p>`).join('')}<div class="empty"><p id="msg">No ${sport==='mlb'?role+' ':''}games here for ${sides.filter((_,i)=>!games[i].length&&!lines[i]).map(nm).join(' or ')}. Choose a different season, switch to regular games or add a game back.</p></div>`;
      document.body.dataset.ready=1;
    }else{
      const groups=sections(),metrics=groups.flatMap(g=>g[1]),[A,B]=games.map((gs,i)=>sample(gs,metrics,lines[i])),a=A(),b=B(),j=score(a,b,metrics);
      const [first,second]=j.a>=j.b?['a','b']:['b','a'];
      const title=!Object.keys(j.w).length?'No shared stats at this rate. Try per game.':Object.keys(j.w).length<4?'Too few shared stats to name a leader':j.a===j.b?`${nm('a')} and ${nm('b')} are even`:`${nm(first)} leads ${nm(second)}`;
      const desc=role==='hitting'?'Hitting · ':role==='pitching'?'Pitching · ':'';
      const sampleSize=s=>{
        const gs=games[s==='a'?0:1],key={pitching:'outs',hitting:'plateAppearances',qb:'passingAttempts',skill:'touches',basketball:'minutes',keeper:'minutes',field:'minutes',skater:'minutes',goalie:'minutes'}[role];
        const line=lines[sides.indexOf(s)],n=line?.[key]??(line&&line.games!==gs.length?NaN:gs.reduce((t,g)=>t+vector(g)[key],0)),unit={outs:`${Math.floor(n/3)}.${n%3} IP`,plateAppearances:n+' plate appearances',passingAttempts:n+' passes',touches:n+' touches',minutes:Math.round(n)+' min'}[key];
        return `${color(s,nm(s))}: ${line?.games??gs.length} games used${Number.isFinite(n)?' · '+unit:''}${gap(s)}`;
      };
      body=`<div class="cols"><section class="lead"><h1 class="hl" id="hl">${title}</h1><div id="tally">${tally(j)}</div><p id="sure">Checking how sure each category is…</p>
        <p class="mut">${desc}${sides.map(sampleSize).join('<br>')}</p></section>
        <section class="every"><h2>Every category</h2>${legend()}
        <p class="mut">${st.basis==='rate'?rates[role][0]:st.basis==='total'?'Totals':st.basis==='poss'?'Per 100 possessions':'Per game'} unless noted. A dash means unavailable.</p><div id="cats">${rowsHTML(a,b,groups,j,{})}</div></section>
        <div class="side"><section><h2>Season by season</h2>${table(games,metrics,true)}</section><section><h2>Head to head</h2>${meetings(games,metrics)}</section>${method}</div></div>`;
      const turn=timer=setTimeout(async()=>{
        const c=incomplete||games.some(gs=>gs.length<2)?{}:await bootstrap(A,B,metrics,turn);
        if(!c||timer!==turn)return;
        $('#cats').innerHTML=rowsHTML(a,b,groups,j,c);
        const [x,y]=sides.map(s=>Object.keys(j.w).filter(k=>j.w[k]===s&&(s==='a'?c[k]:1-c[k])>=.9).length),sure=Object.keys(c).length;if(sure)$('#tally').innerHTML=tally(j,[x,y]);
        $('#sure').innerHTML=sure?clearWords(j,x,y,j.a+j.b-x-y):incomplete?'Not enough complete box scores to check for luck.':'Too few games to check for luck.';
        document.body.dataset.ready=1;
      },30);
    }
    paint(head(),intro+body+logHTML+foot);
    opened.forEach(id=>{const e=document.getElementById(id);if(e)e.open=true});bindLogs(all);ui.tables();
  }
  // ask_sports_calc.js runs the same formulas in Node for the question box.
  function measure(input){
    sport=input.sport;D={a:input.data,b:input.data};role=input.role||position(D.a);
    if(!role)return null;
    st.garb=!!input.cut;
    const metrics=sections().flatMap(g=>g[1]);
    const all=D.a.games.map(g=>{
      const v=vector(g);
      if(role==='basketball')v.dbl=['points','rebounds','assists','steals','blocks'].every(k=>Number.isFinite(v[k]))?[v.points,v.rebounds,v.assists,v.steals,v.blocks].filter(x=>x>=10).length:null;
      st.basis='total';return {...v,...sample([g],metrics)()};
    });
    const extra=input.metrics.filter(k=>!metrics.some(m=>m[0]===k));
    for(const k of extra)metrics.push([k,k,'',F2,false,(v,scale)=>v[k]*scale]);
    const groups=input.groups.map((ids,i)=>{
      const sum=sample(ids.map(i=>D.a.games[i]),metrics,input.published?.[i]),out={};
      for(const basis of ['total','game','rate','poss']){st.basis=basis;out[basis]=sum()}
      return out;
    });
    return {role,rate:rates[role][0],all,groups};
  }
  return {active,search,load:compare,measure,known,kind,meet,head,settings,cut,draw,year:y=>fmtYear(y,sport)};
})();
