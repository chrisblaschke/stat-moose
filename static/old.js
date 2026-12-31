'use strict';
/* Older seasons. Each game says what was recorded in it, and each category uses only the games that have what it needs. */
const HAS=Object.fromEntries('MIN REB ORB DRB AST STL BLK TOV PF FG FGA FG3 FG3A FT FTA LINE TEAM POSS PLAYS BPM DD ZONE TD'.split(' ').map((k,i)=>[k,1<<i])),ALL=(1<<23)-1,BOX='MIN REB ORB DRB AST STL BLK TOV PF FG FGA FG3 FG3A FT FTA LINE'.split(' ').reduce((t,k)=>t|HAS[k],0);
/* What each category's formula in app.js reads. LINE: there was a three-point line. TEAM: what his team and the opponent did. */
const NEED=(()=>{const n=s=>s.split(' ').reduce((t,k)=>t|(k&&HAS[k]),0),shot='FG FGA FT FTA',side='TEAM MIN',o=`${shot} FG3 AST ORB TOV ${side}`,d=`STL BLK DRB PF POSS ${side}`,each={
  min:'MIN',pts:'',p75:'POSS MIN',fgp:'FG FGA',f2p:'FG FGA FG3 FG3A',f3p:'LINE FG3 FG3A',f3:'LINE FG3',ftp:'FT FTA',efg:'FG FGA FG3',ts:'FGA FTA',rts:'FGA FTA',tpar:'LINE FGA FG3A',fta:'FTA',ftr:'FTA FGA',rim:'ZONE',short:'ZONE',mid:'ZONE',rimr:'ZONE FGA',
  ast:'AST',astp:`AST FG ${side}`,astpts:'PLAYS',atr:'AST TOV',tov:'TOV',tovp:'TOV FGA FTA',reb:'REB',drbp:`DRB ${side}`,orbp:`ORB ${side}`,stl:'STL',blk:'BLK',stlp:'STL POSS MIN',blkp:`BLK ${side}`,
  usg:`FGA FTA TOV ${side}`,ort:o,drt:d,ws:o+' '+d,per:o+' '+d,gmsc:`${shot} ORB DRB STL BLK AST TOV PF`,bpm:'BPM POSS MIN',vorp:'BPM POSS MIN',dd:'DD',td:'TD'};
  for(const k of['self','step','dunk','cpts','cts','cn','on','onoff'])each[k]='PLAYS';return Object.fromEntries(Object.entries(each).map(([k,s])=>[k,n(s)]))})();
const RATED=['pts','f3','fta','ast','astpts','tov','reb','stl','blk','step','dunk'],PUB={per:[129,130],ws:[131,130],on:[132,134],onoff:[133,134]};
/* Garbage time and early exits need play-by-play. When one player has it and the other mostly doesn't, cutting them would only change one side, so neither is cut. */
const UNEVEN='Every game counts in full for both. Garbage time and early exits can’t be cut fairly here, because one or both players have many games from before play-by-play started in 2002-03.';
function uneven(){if(!D||!D.a||!D.a.games)return false;if(D.uneven===undefined){const gap=['a','b'].map(s=>D[s].games.filter(g=>!g.pbp).length/(D[s].games.length||1));D.uneven=Math.max(...gap)>.1}return D.uneven}
const has=g=>g.has===undefined?(g.pbp?ALL:ALL&~(HAS.PLAYS|HAS.BPM|HAS.ZONE|HAS.POSS|HAS.TEAM)):g.has;
function published(v,g){const p=g.pub;if(!p||!v[14])return;const s=v[14];v[135]=s;if(p[0]!=null&&p[1]!=null){v[129]=p[0]*s;v[131]=p[1]*s;v[130]=s}if(p[2]!=null&&p[3]!=null){v[132]=p[2]*s;v[133]=p[3]*s;v[134]=s}}
const add=vs=>{const v=new Float64Array(L);for(const x of vs)for(let i=0;i<L;i++)v[i]+=x[i];return v};
/* parts: one summed vector for each kind of game record */
function measure(parts,basis){
  if(parts.size===1&&parts.has(ALL))return metrics(parts.get(ALL),basis);
  const all=add(parts.values()),memo=new Map(),of=need=>{const ks=[...parts.keys()].filter(h=>(h&need)===need),id=ks.join();if(!memo.has(id)){const v=ks.length?add(ks.map(k=>parts.get(k))):null;memo.set(id,v&&{v,m:metrics(v,basis)})}return memo.get(id)};
  const r=metrics(all,basis);r.cov={};
  for(const k in r){if(k==='cov'||!(k in NEED))continue;let need=NEED[k];if(RATED.includes(k))need|=basis==='36'?HAS.MIN:basis==='100'?HAS.POSS|HAS.MIN:0;
    const x=of(need);r[k]=x?x.m[k]:NaN;r.cov[k]=x?x.v[101]:0;
    if(PUB[k]){const[i,j]=PUB[k];let a=0,t=0;for(const[h,v]of parts)if((h&need)!==need){a+=v[i];t+=v[j]}if(t){const own=x?x.v[14]:0;r[k]=(a+(own?r[k]*own:0))/(t+own);r.cov[k]=all[101]}}}
  const q=of(HAS.TEAM|HAS.FGA|HAS.FTA|HAS.MIN);r.share=q?(q.v[1]+.44*q.v[5])/(q.v[17]+.44*q.v[21]):NaN;return r}
/* A season whose box scores don't add up carries its published totals. With every game of it in use, they replace the sum of the games. */
function whole(games,vs,cut){const by=new Map(),out=[];games.forEach((g,i)=>{const k=g.s+'-'+(g.ty||'');by.set(k,[...(by.get(k)||[]),i])});
  for(const is of by.values()){const g=games[is.find(i=>games[i].tot)];if(!g||g.tot.n!==is.length){for(const i of is)out.push(vs[i]);continue}
    if(g.tot.box){if(cut){for(const i of is)out.push(vs[i]);continue}/* 2002-03: his games stay as they are, and one more part holds the difference from the published box score. It counts for box-score stats, and for any other stat whose data every one of his games has, such as PER and Win Shares. */
      const own=add(is.map(i=>vs[i])),t=vec({...g.tot,sc:[0,0],k:'season~'+(g.k||g.id+g.tm)},0),all=is.map(i=>{const v=Float64Array.from(vs[i]);v.has=vs[i].has|BOX;return v}),d=new Float64Array(L);d.has=g.tot.g===is.length?is.reduce((t,i)=>t&vs[i].has,ALL)|BOX:BOX;
      for(let i=0;i<128;i++)if(i<15||i>102&&i<122||i===127)d[i]=t[i]-own[i];d[101]=g.tot.g-is.length;out.push(...all,d);continue}
    const own=add(is.map(i=>vs[i])),v=Float64Array.from(vec({...g.tot,sc:[0,0],k:'season~'+(g.k||g.id+g.tm)},0));for(const i of[101,102,122,123,124,125,126])v[i]=own[i];v[101]=g.tot.g;
    v.has=g.tot.has|HAS.DD|HAS.TD;out.push(v)}
  return out}
/* Wins, milestones and double-doubles can't come from season totals, only from the games themselves: those that have what is needed. */
function own(m,vs){for(const[k,i]of[['win',102],['p20',122],['p30',123],['p40',124]])m[k]=vs.filter(v=>v[i]).length/vs.length;
  for(const k of['astp','drbp','orbp','stlp','blkp','usg','tovp'])if(m[k]<0||m[k]>1)m[k]=NaN;/* too few minutes to work these out */
  if(m.cov)for(const[k,b,i]of[['dd','DD',125],['td','TD',126]]){const l=vs.filter(v=>v.has&HAS[b]);m.cov[k]=l.length;m[k]=l.length?l.filter(v=>v[i]).length/l.length:NaN}return m}
function split(vs){const m=new Map();for(const v of vs){if(!m.has(v.has))m.set(v.has,new Float64Array(L));const t=m.get(v.has);for(let i=0;i<L;i++)t[i]+=v[i]}return m}
/* ---------- plain words for what is missing ---------- */
const SPLIT='Steals, blocks and offensive rebounds weren’t counted until 1973-74.',WHY=[['LINE','The three-point line arrived in 1979-80.',1980],['PLAYS','These need play-by-play, which starts in 2002-03.'],['ZONE','Shot distances were first recorded in 1996-97.'],['REB','Rebounds weren’t counted until 1950-51.',1951],['MIN','Minutes weren’t counted until 1951-52.',1952],['TOV','These need turnovers, which weren’t counted until 1977-78.',1978],...['STL','BLK','ORB','DRB'].map(k=>[k,SPLIT,1974]),['POSS','Too little was recorded to count possessions before 1973-74.',1974],['BPM','This needs a full box score, which starts in 1973-74.'],['TEAM','Team totals are missing for these games.'],
  ...[['AST','Assists'],['DD','Rebounds or assists'],['TD','Rebounds or assists'],['FGA','Shot attempts'],['FG','Baskets'],['FTA','Free throw attempts'],['FT','Free throws'],['FG3A','Three-point attempts'],['FG3','Threes'],['PF','Fouls']].map(([k,t])=>[k,t+' are missing from these box scores.'])];
const plainList=a=>a.length<2?a.join(''):a.slice(0,-1).join(', ')+' and '+a[a.length-1];
function whyMissing(k,games,basis){let need=NEED[k]||0;if(k==='on'||k==='onoff')return'On-court team results were first recorded in 1996-97.';if(k==='per'||k==='ws')return'This needs minutes, which weren’t counted until 1951-52.';if(RATED.includes(k)&&basis!=='game')need|=basis==='36'?HAS.MIN:HAS.POSS|HAS.MIN;
  const own=k==='drt'||k==='ort'||k==='gmsc'?['STL','ORB','TOV']:[];for(const[b,t,y]of[...WHY.filter(w=>own.includes(w[0])),...WHY])if(need&HAS[b]&&!games.some(g=>has(g)&HAS[b]))return!y||games.every(g=>g.s<y)?t:'Some of what these need is missing from these box scores.';return/^(astp|drbp|orbp|stlp|blkp|usg|tovp)$/.test(k)?'Too few minutes to work these out.':'He had no attempts to measure.'}
function missingHTML(A,B,ga,gb,cs,j,basis){
  const out=[],groups=new Map();
  for(const[,l]of cs)for(const[k,lab]of l)if(j.w[k]==='x'){const bad=!isFinite(A[k])?ga:gb,t=whyMissing(k,bad,basis);groups.set(t,[...(groups.get(t)||[]),lab.replace(/ (per game|per 36 minutes|per 100 possessions)$/,'')])}
  if(groups.size)out.push(`<p><b>${j.x} ${j.x===1?'category is':'categories are'} not compared</b> because one or both players have no numbers for ${j.x===1?'it':'them'}. ${j.x===1?'It shows':'They show'} a dash and count for nobody.</p><ul>${[...groups].map(([t,l])=>`<li>${t}<br><span class="mut">${l.join(', ')}</span></li>`).join('')}</ul>`);
  const old=[...ga,...gb].filter(g=>!g.pbp),lines=[];
  for(const[s,m,g]of[['a',A,ga],['b',B,gb]])if(m.cov){const by=new Map();for(const[k,t]of[['reb','rebounds'],['ast','assists'],['stl','steals'],['blk','blocks'],['tov','turnovers'],['orbp','offensive rebounds'],['fgp','shot attempts'],['ftp','free throw attempts'],['f3','threes'],['f3p','three-point attempts'],['min','minutes'],['dd','double-double stats'],['td','triple-double stats'],['cpts','clutch plays'],['rim','shot distances']])if(m.cov[k]&&m.cov[k]<g.length)by.set(m.cov[k],[...(by.get(m.cov[k])||[]),t]);const c=[...by].map(([n,t])=>`${plainList(t)} in ${n}`);if(c.length)lines.push(`Of ${nm(s)}’s ${g.length} games, there are ${plainList(c)}. Those averages use only those games.`)}
  if(old.length){
    if(!uneven()&&([...ga,...gb].some(g=>g.pbp)||st.garb))lines.push(`${old.length===ga.length+gb.length?'These games have':old.length+' of these games have'} no play-by-play, so garbage time and early exits can’t be cut. They count in full.`);
    if(old.some(g=>g.pub&&g.pub[0]!=null&&g.s<1978)&&isFinite(A.per)&&isFinite(B.per))lines.push('PER and Win Shares before 1977-78 are Basketball-Reference’s season numbers, so they are the same for every game that season.');
    if(old.some(g=>has(g)&HAS.BPM))lines.push('Box Plus/Minus in games without play-by-play is Basketball-Reference’s, game by game from 1984-85 and by season before that.');
    const wait=old.filter(g=>g.sb).length;if(wait)lines.push(`${wait} of these games use his season Box Plus/Minus instead of one for each game.`);
    if(old.some(g=>g.pub&&g.pub[2]!=null))lines.push('On-court results and shot distances from 1996-97 to 2001-02 are Basketball-Reference’s season numbers.');
    const gap=old.filter(g=>g.gap);if(gap.length){const w={mp:'minutes',trb:'rebounds',orb:'rebounds',drb:'rebounds',fga:'shot attempts',fta:'free throw attempts',ast:'assists',stl:'steals',blk:'blocks',pf:'fouls',tov:'turnovers',ft:'free throws',fg:'baskets',fg3:'threes',fg3a:'three attempts'};lines.push(`${gap.length} old box score${gap.length>1?'s are':' is'} missing something (${plainList([...new Set(gap.flatMap(g=>g.gap.map(k=>w[k])))])}). A dash marks it in the game list.`)}
    if([...ga,...gb].some(g=>g.tot&&g.tot.off))lines.push('Where a season’s box scores don’t add up, a full season uses its published totals. Part of one uses only the games that have the number.')}
  for(const s of['a','b'])if((D[s].bio.aba||[]).length)lines.push(`${nm(s)}’s ABA seasons aren’t included. Only NBA games count here.`);
  if(lines.length)out.push(`<details id="oldinfo"${groups.size?'':' open'}><summary>${icon('chevron-right')}About the older games</summary><ul>${lines.map(l=>`<li>${l}</li>`).join('')}</ul></details>`);
  return out.join('')}
/* ---------- honors ---------- */
function honorsHTML(){const l={},put=s=>{const b=D[s].bio;for(const[k,n,d]of b.honors||Object.entries(b.awards||{}).map(([k,n])=>[k,n,'']))(l[k]=l[k]||{})[s]=[n,d]};
  const first=(D.b.bio.honors||[]).length>(D.a.bio.honors||[]).length?['b','a']:['a','b'];first.forEach(put);
  const ks=Object.keys(l),rank=['Hall of Fame','MVP','Finals MVP','Championships','All-Star','All-NBA','All-Defensive','Defensive Player of the Year','Rookie of the Year','All-Rookie'];ks.sort((a,b)=>(rank.indexOf(a)+1||99)-(rank.indexOf(b)+1||99));
  const once=/^Hall|75th|Rookie/,cell=(k,s)=>{const x=l[k][s];if(!x)return D[s].bio.honors?'–':'?';return(once.test(k)&&x[0]===1?'Yes':x[0])+(x[1]?`<br><small class="mut">${esc(x[1])}</small>`:'')};
  const gap=['a','b'].filter(s=>!D[s].bio.honors);
  if(D.a.bio.honors_later||D.b.bio.honors_later)return'<h2>Honors</h2><p class="mut">Loading honors…</p>';
  return `<h2>Honors</h2>${ks.length?`<table class="tbl pair hon"><thead><tr><th>Whole career</th><th class="ca">${nm('a')}</th><th class="cb">${nm('b')}</th></tr></thead><tbody>${ks.map(k=>`<tr><td>${esc(k)}</td><td>${cell(k,'a')}</td><td>${cell(k,'b')}</td></tr>`).join('')}</tbody></table>`:'<p>Neither player has a major honor yet.</p>'}${gap.length?`<p class="mut">The full list for ${gap.map(nm).join(' and ')} isn’t available right now. All-Star picks may be missing.</p>`:''}`}
/* ---------- head to head that needs older logs ---------- */
async function lateH2H(){if(D.h2h_ready!==false||window.DATA)return;const d=D;d.h2h_ready=null;for(;;){try{const r=await fetch('/api/h2h?'+new URLSearchParams({a:d.a.bio.id,b:d.b.bio.id}));if(r.status===425)continue;if(!r.ok)throw 0;d.h2h=[...await r.json(),...d.h2h];d.h2h_ready=true}catch{d.h2h_ready='failed'}break}
  const e=$('#h2h');if(D===d&&e)e.innerHTML=h2hHTML()}
async function lateHonors(){if(window.DATA)return;const d=D;await Promise.all(['a','b'].map(async s=>{const b=d[s].bio;if(b.honors_later!==true)return;b.honors_later='asked';for(;;){try{const r=await fetch('/api/honors?p='+b.id);if(r.status===425)continue;if(r.ok)b.honors=await r.json()}catch{}break}b.honors_later=false}));
  const e=$('#honors');if(D===d&&e)e.innerHTML=honorsHTML()}
/* ---------- game names ---------- */
/* A game is named by its id and team, as in older links. When both players were teammates in it, the player is added so each keeps his own numbers and checkbox. */
function nameGames(){if(D.named)return;const id=g=>g.id+g.tm,b=new Set(D.b.games.map(id)),both=new Set(D.a.games.map(id).filter(k=>b.has(k)));for(const s of['a','b'])for(const g of D[s].games)g.k=id(g)+(both.has(id(g))?'~'+D[s].bio.id:'');D.named=1}
const picked=(over,g)=>over&&(over[g.k]??over[g.id+g.tm]);
/* ESPN has no photo of some retired players */
function spare(e,s){const u=D[s].bio.img2;if(u&&e.src!==u)e.src=u;else e.remove()}
