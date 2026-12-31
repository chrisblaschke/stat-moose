'use strict';
const $=(s,e=document)=>e.querySelector(s),esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const st={a:'5041939',b:'3945274',mode:'first',n:0,sa:0,sb:0,ty:2,garb:1,inj:1,pull:1,blow:0,basis:'game',role:'',over:{}},PLAIN={...st};
let D=null,boot=null,timer=0;
const NM={fg:0,fga:1,f3:2,f3a:3,ft:4,fta:5,orb:6,drb:7,ast:8,stl:9,blk:10,tov:11,pf:12,pts:13};
const sea=y=>(y-1)+'-'+String(y).slice(2),day=(d,o)=>new Date(d+'T12:00').toLocaleDateString('en-US',o||{month:'short',day:'numeric',year:'numeric'});
/* ---------- engine: every game becomes one vector, so any set of games is just a sum ---------- */
const L=140,cache=new Map();
function vec(g,cut){
  const k=cut+(g.k||g.id+g.tm),h=cache.get(k);if(h)return h;
  const v=new Float64Array(L),segs=cut?[g.seg[0]]:g.seg;
  for(const s of segs){
    for(let i=0;i<14;i++){v[i]+=s.p[i];v[16+i]+=s.on[0][i];v[30+i]+=s.on[1][i];v[46+i]+=s.off[0][i];v[60+i]+=s.off[1][i]}
    v[14]+=s.sec;v[15]+=s.tsec;v[44]+=s.on[2][0];v[45]+=s.on[2][1];v[74]+=s.off[2][0];v[75]+=s.off[2][1];
    for(let i=0;i<4;i++){v[76+i]+=s.z[i];v[80+i]+=s.zm[i];v[87+i]+=s.m[i]}
    for(let i=0;i<3;i++)v[84+i]+=s.a[i];for(let i=0;i<9;i++)v[91+i]+=s.c[i]}
  const l=D.lg[g.s],p=v[13],reb=v[6]+v[7],t=v[1]+.44*v[5];
  v[100]=g.bpm[cut?1:0]*(v[44]+v[45]);v[101]=1;v[102]=g.sc[0]>g.sc[1]?1:0;
  for(let i=0;i<18;i++)v[103+i]=l[i]*v[14];v[121]=l[15]*t;
  v[122]=p>=20;v[123]=p>=30;v[124]=p>=40;const d=[p,reb,v[8],v[9],v[10]].filter(x=>x>=10).length;v[125]=d>=2;v[126]=d>=3;
  v[127]=p+.4*v[0]-.7*v[1]-.4*(v[5]-v[4])+.7*v[6]+.3*v[7]+v[9]+.7*v[8]+.7*v[10]-.4*v[12]-v[11];v[128]=v[15]/2880;v.has=has(g);published(v,g);official(v,g,cut);
  cache.set(k,v);return v}
/* ESPN's play-by-play leaves out some baskets, mostly in 2015-16. In a game where the plays don't add up to the final score, v[136] and v[137] hold what they miss
   with him on and off the court, going by the plus/minus in the box score (kept from 2008-09 on). */
function official(v,g,cut){if(!g.pbp||g.pm==null||cut&&g.seg.slice(1).some(s=>s.tsec))return;/* with garbage time cut, nobody knows which part the missing basket was in */
  const pts=(k,i)=>g.seg.reduce((t,s)=>t+s[k][i][13],0),a=pts('on',0),b=pts('on',1),c=pts('off',0),d=pts('off',1);
  if(a+c!==g.sc[0]||b+d!==g.sc[1]){v[136]=g.pm-a+b;v[137]=g.sc[0]-g.sc[1]-g.pm-c+d}}
const sum=a=>{const v=new Float64Array(L);for(const x of a)for(let i=0;i<L;i++)v[i]+=x[i];return v};
function metrics(v,basis){
  const n=v[101],p=k=>v[NM[k]],T=k=>v[16+NM[k]]+v[46+NM[k]],O=k=>v[30+NM[k]]+v[60+NM[k]],onT=k=>v[16+NM[k]],onO=k=>v[30+NM[k]],lg=i=>v[103+i]/v[14],r={n};
  const MP=v[14]/60,TM=v[15]/60*5,ps=(v[44]+v[45])/2,TP=(v[44]+v[45]+v[74]+v[75])/2,tsa=p('fga')+.44*p('fta'),reb=p('orb')+p('drb');
  const per=basis==='game'?1/n:basis==='36'?36/MP:100/ps,sh=x=>x/n;
  Object.assign(r,{min:MP/n,pts:p('pts')*per,p75:p('pts')/ps*75,p20:sh(v[122]),p30:sh(v[123]),p40:sh(v[124]),fgp:p('fg')/p('fga'),f2p:(p('fg')-p('f3'))/(p('fga')-p('f3a')),f3p:p('f3')/p('f3a'),f3:p('f3')*per,ftp:p('ft')/p('fta'),efg:(p('fg')+.5*p('f3'))/p('fga'),ts:p('pts')/2/tsa,
   fta:p('fta')*per,ftr:p('fta')/p('fga'),rim:v[80]/v[76],short:v[81]/v[77],mid:v[82]/v[78],ast:p('ast')*per,astp:p('ast')/(onT('fg')-p('fg')),astpts:v[84]*per,atr:p('ast')/p('tov'),tov:p('tov')*per,tovp:p('tov')/(tsa+p('tov')),
   reb:reb*per,drbp:p('drb')/(onT('drb')+onO('orb')),orbp:p('orb')/(onT('orb')+onO('drb')),stl:p('stl')*per,blk:p('blk')*per,stlp:p('stl')/v[45],blkp:p('blk')/(onO('fga')-onO('f3a')),
   usg:(tsa+p('tov'))/(onT('fga')+.44*onT('fta')+onT('tov')),tpar:p('f3a')/p('fga'),self:v[88]/v[87],step:v[89]*per,dunk:v[90]*per,rimr:v[76]/p('fga'),
   cpts:v[91]/n,cts:v[91]/2/(v[92]+.44*v[96]),cn:v[92],dd:sh(v[125]),td:sh(v[126]),win:v[102]/n,w:v[102],gmsc:v[127]/n,bpm:v[100]/(v[44]+v[45]),on:100*(v[29]/v[44]-v[43]/v[45]+2*v[136]/(v[44]+v[45])),off:100*(v[59]/v[74]-v[73]/v[75]+(v[137]?2*v[137]/(v[74]+v[75]):0))});
  r.rts=100*(r.ts-v[121]/tsa);r.onoff=r.on-r.off;r.vorp=(r.bpm+2)*(MP/(TM/5));
  /* PER */{const f=lg(0)&&(2/3-(.5*lg(8)/lg(0))/(2*lg(0)/lg(4))),vop=lg(13)/(lg(1)-lg(6)+lg(11)+.44*lg(5)),dr=lg(7)/(lg(6)+lg(7)),a=T('ast')/T('fg'),pace=TP/(TM/240);
   const u=(1/MP)*(p('f3')+2/3*p('ast')+(2-f*a)*p('fg')+p('ft')*.5*(1+(1-a)+2/3*a)-vop*p('tov')-vop*dr*(p('fga')-p('fg'))-vop*.44*(.44+.56*dr)*(p('fta')-p('ft'))+vop*(1-dr)*p('drb')+vop*dr*p('orb')+vop*p('stl')+vop*dr*p('blk')-p('pf')*(lg(4)/lg(12)-.44*lg(5)/lg(12)*vop));
   const la=lg(8)/lg(0),lu=(1/240)*(lg(2)+2/3*lg(8)+(2-f*la)*lg(0)+lg(4)*.5*(1+(1-la)+2/3*la)-vop*lg(11)-vop*dr*(lg(1)-lg(0))-vop*.44*(.44+.56*dr)*(lg(5)-lg(4))+vop*(1-dr)*lg(7)+vop*dr*lg(6)+vop*lg(9)+vop*dr*lg(10)-lg(12)*(lg(4)/lg(12)-.44*lg(5)/lg(12)*vop));
   r.per=u*lg(14)/pace*15/lu*(1-.015*(1-v[135]/v[14]))}
  /* Offensive and defensive rating, Win Shares (Dean Oliver) */{const s=MP/(TM/5),q=s*1.14*((T('ast')-p('ast'))/T('fg'))+((T('ast')/TM*MP*5-p('ast'))/(T('fg')/TM*MP*5-p('fg')))*(1-s),m=x=>1-(1-x)**2,ftm=m(p('ft')/(p('fta')||1))*.4*p('fta');
   const half=(p('pts')-p('ft'))/(2*p('fga')),oth=((T('pts')-T('ft'))-(p('pts')-p('ft')))/(2*(T('fga')-p('fga')));
   const TSP=T('fg')+m(T('ft')/T('fta'))*T('fta')*.4,TOp=T('orb')/(T('orb')+O('drb')),TPP=TSP/(T('fga')+T('fta')*.4+T('tov')),TOW=((1-TOp)*TPP)/((1-TOp)*TPP+TOp*(1-TPP)),k=1-T('orb')/TSP*TOW*TPP,orp=p('orb')*TOW*TPP;
   const Sc=(p('fg')*(1-.5*half*q)+.5*oth*p('ast')+ftm)*k+orp,Tot=Sc+(p('fga')-p('fg'))*(1-1.07*TOp)+(1-p('ft')/(p('fta')||1))**2*.4*p('fta')+p('tov');
   const PP=(2*(p('fg')+.5*p('f3'))*(1-.5*half*q)+2*((T('fg')-p('fg')+.5*(T('f3')-p('f3')))/(T('fg')-p('fg')))*.5*oth*p('ast')+p('ft'))*k+orp*T('pts')/TSP;
   const DOR=O('orb')/(O('orb')+T('drb')),DF=O('fg')/O('fga'),FM=DF*(1-DOR)/(DF*(1-DOR)+(1-DF)*DOR);
   const S1=p('stl')+p('blk')*FM*(1-1.07*DOR)+p('drb')*(1-FM),S2=((O('fga')-O('fg')-T('blk'))/TM*FM*(1-1.07*DOR)+(O('tov')-T('stl'))/TM)*MP+p('pf')/T('pf')*.4*O('fta')*(1-O('ft')/O('fta'))**2;
   const SP=(S1+S2)*TM/(TP*MP),TD=100*O('pts')/TP,Dsc=O('pts')/(O('fg')+m(O('ft')/O('fta'))*O('fta')*.4),drt=TD+.2*(100*Dsc*(1-SP)-TD),lp=lg(16)/100,mpw=.32*lg(13)*(48*TP/(TM/5))/lg(14);
   r.ort=100*PP/Tot-lg(16);r.drt=drt-lg(16);r.ws=((PP-.92*lp*Tot)+MP/TM*TP*(1.08*lp-drt/100))/mpw/MP*48}
  return r}
/* ---------- formats and categories ---------- */
const R=(x,n)=>{const p=10**n,r=Math.floor(Math.abs(x)*p+.5+1e-9)/p;return(x<0&&r?'-':'')+r.toFixed(n)},F1=x=>R(x,1),F2=x=>R(x,2),P1=x=>R(100*x,1)+'%',P0=x=>R(100*x,0)+'%',SG=x=>{const s=R(x,1);return /^-?0\.0$/.test(s)?'0.0':x>0?'+'+s:'−'+s.slice(1)},I=x=>R(x,0),W3=x=>R(x,3).replace(/^0/,'').replace(/^-0?/,'−');
const cats=u=>[
['Scoring',[['pts','Points '+u,'',F1],['p75','Points per 75 possessions','Evens out pace and minutes',F1],['p20','20-point games','Share of his games',P1],['p30','30-point games','Share of his games',P1],['p40','40-point games','Share of his games',P1],['max','Best scoring game','',I]]],
['Shooting efficiency',[['fgp','Field goal %','',P1],['f2p','2-point %','',P1],['f3p','3-point %','',P1],['f3','Threes made '+u,'',F1],['ftp','Free throw %','',P1],['efg','Effective FG%','Counts a three as 1.5 twos',P1],['ts','True shooting %','Includes threes and free throws',P1],['rts','True shooting vs. league','Points above or below that season’s average',SG]]],
['Attacking the basket',[['fta','Free throws drawn '+u,'',F1],['ftr','Free throw rate','Attempts per shot',F2],['rim','Finishing at the rim','0–3 feet',P1],['short','Floater range','4–9 feet',P1],['mid','Midrange','Twos from 10 feet out',P1]]],
['Playmaking',[['ast','Assists '+u,'',F1],['astp','Assist %','Teammates’ baskets he assisted while on court',P1],['astpts','Points created by assists',u,F1],['atr','Assists per turnover','',F2],['tov','Turnovers '+u,'Lower is better',F1,1],['tovp','Turnover %','Of plays he used, lower is better',P1,1]]],
['Rebounding',[['reb','Rebounds '+u,'',F1],['drbp','Defensive rebound %','Of chances while on court',P1],['orbp','Offensive rebound %','Of chances while on court',P1]]],
['Defense',[['stl','Steals '+u,'',F1],['blk','Blocks '+u,'',F1],['stlp','Steal %','Of opponent possessions',P1],['blkp','Block %','Of opponent twos',P1],['drt','Defensive rating vs. league','Box-score estimate, lower is better',SG,1]]],
['Overall impact',[['per','PER','15 is average',F1],['bpm','Box Plus/Minus','Points better than average per 100',SG],['vorp','VORP per 82 games','Value over a replacement player',F1],['ws','Win Shares per 48','.100 is average',W3],['ort','Offensive rating vs. league','Points produced per 100',SG],['gmsc','Game Score','Average single-game grade',F1],['on','Net rating on court',D?.demo?'Simulated possessions':'Counted from real possessions',SG],['onoff','On/off swing','Team with him vs. without him',SG]]],
['Big moments and winning',[['cpts','Clutch points per game','Last 5 minutes, within 5 points',F1],['cts','Clutch true shooting','',P1],['dd','Double-doubles','Share of his games',P1],['td','Triple-doubles','Share of his games',P1],['win','Team win %','In these games',P1]]]];
const ut=()=>({game:'per game','36':'per 36 minutes','100':'per 100 possessions'}[st.basis]);
function keep(g,f){const o=picked(f.over,g);if(o!==undefined)return o;return !(g.tag&&f[g.tag]&&!uneven())}
function pick(side,f){return D[side].games.filter(g=>keep(g,f))}
function calc(games,f){const cut=f.garb&&!uneven(),vs=games.map(g=>vec(g,cut)),m=own(measure(split(whole(games,vs,cut)),f.basis),vs);m.max=Math.max(...vs.map(v=>v[13]));m.vs=vs;return m}
function judge(A,B,cs){const w={};let a=0,b=0,t=0,n=0;for(const[,l]of cs)for(const[k,,,f,low]of l){const x=A[k],y=B[k];w[k]=!isFinite(x)||!isFinite(y)?'x':f(x)===f(y)?'t':(x>y)!==!!low?'a':'b';w[k]==='a'?a++:w[k]==='b'?b++:w[k]==='x'?n++:t++}return{w,a,b,t,x:n}}
/* ---------- how sure: replay each sample with games drawn at random ---------- */
async function confidence(A,B,cs,basis,live=()=>true){let s=7;const rnd=()=>{s=(s*1664525+1013904223)>>>0;return s/4294967296},N=300,c={};
  const draw=vs=>{const got=[];let mx=0;for(let i=0;i<vs.length;i++){const x=vs[rnd()*vs.length|0];if(x[13]>mx)mx=x[13];got.push(x)}const m=measure(split(got),basis);m.max=mx;return m};
  let t=performance.now();for(let i=0;i<N;i++){if(performance.now()-t>12){await new Promise(r=>setTimeout(r));if(!live())return null;t=performance.now()}/* let taps through */const x=draw(A.vs),y=draw(B.vs);for(const[,l]of cs)for(const[k,,,,low]of l){const d=(x[k]-y[k])*(low?-1:1);c[k]=(c[k]||0)+(d>0?1:d===0||isNaN(d)?.5:0)}}
  for(const k in c)c[k]/=N;return c}
/* ---------- words ---------- */
function type(m,pos){const big=/C/.test(pos),fwd=/F/.test(pos),two=m.stlp*100/1.5+m.blkp*100/(big?5:1.8)>=2,u=isFinite(m.usg)?m.usg:isFinite(m.share)?m.share:m.pts/70;
  let r=m.astp>=.3&&u>=.27?(m.drbp>=.18?'do-everything lead playmaker':'lead playmaker'):m.astp>=.22&&fwd?'point forward':m.astp>=.22&&big?'playmaking big man':u>=.29?'go-to scorer':m.tpar>=.5?'three-point shooter':big?(m.rimr>=.5?'rim-running big man':'big man'):u>=.22?'scoring '+(fwd?'forward':'guard'):'supporting '+(fwd?'forward':'guard');
  return (two?'two-way ':'')+r}
function blurb(m,o){const s=[];if(isFinite(m.usg))s.push(`He used ${P0(m.usg)} of his team’s plays while on the court${isFinite(m.self)?` and created ${P0(m.self)} of his baskets himself`:''}.`);else if(isFinite(m.share))s.push(`He took about ${P0(m.share)} of his team’s shots while on the court.`);if(isFinite(m.rimr)||m.tpar>=.4)s.push(m.tpar>=.4?`Threes were ${P0(m.tpar)} of his shots.`:m.rimr>=.35?`He lived at the rim, with ${P0(m.rimr)} of his shots from there.`:`He worked mostly inside the arc, with threes only ${P0(m.tpar)} of his shots.`);
  const weak=[[m.f3p<.33&&m.tpar>.1,`three-point shooting (${P1(m.f3p)})`],[m.ftp<.76,`free throws (${P1(m.ftp)})`],[m.tovp>.14,`turnovers (${P1(m.tovp)} of his plays)`],[m.rts<-1,`efficiency (${SG(m.rts)} points against the league)`],[m.drt>1,'team defense while he played']].filter(x=>x[0]).map(x=>x[1]);
  s.push(weak.length?`Weak spots: ${weak.slice(0,3).join(', ')}.`:'No clear weak spot in these numbers.');return s.join(' ')}
/* The same player twice: his seasons tell the two apart, so they are the names. */
const twin=()=>st.mode==='season'&&(window.DATA?D.a.bio.id===D.b.bio.id:st.a===st.b),yearOf=s=>{const y=D[s].games[0]?.s||st['s'+s];return sports.active()&&!window.DATA?sports.year(y):sea(y)};
const tag=s=>twin()?yearOf(s):D[s].bio.last,full=s=>D[s].bio.name+(twin()?' '+yearOf(s):''),nm=s=>esc(tag(s));
const tone=w=>w==='a'?'ca':w==='b'?'cb':'';
const color=(w,t)=>`<span class="${w==='a'?'ca':w==='b'?'cb':''}">${t}</span>`;
const names=(first,cls='')=>`<div class="row colh ${cls}"><span>${first}</span><b class="ca">${nm('a')}</b><b class="cb">${nm('b')}</b></div>`;
function rowsHTML(A,B,cs,j,c){return names('Category')+cs.map(([name,l],i)=>{let a=0,b=0;const body=l.map(([k,lab,sub,f,low],n)=>{const w=j.w[k],no=!w||w==='x',p=w==='a'?c[k]:1-c[k],cl=w!=='t'&&!no&&p>=.9,x=isFinite(A[k])?f(A[k]):'–',y=isFinite(B[k])?f(B[k]):'–';w==='a'?a++:w==='b'?b++:0;if(k==='cts'&&!no)sub=`${I(A.cn)} shots for ${nm('a')}, ${I(B.cn)} for ${nm('b')}`;
   return `<div class="row${no?' na':''}" data-k="${k}"><span tabindex="${i||n?-1:0}"${about(lab)?stat(lab):sub?tip(lab,sub):''}>${lab}${sub?` <small class="sub">${sub}</small>`:''}</span><b class="${w==='a'?(cl?'wa':'la'):''}">${x}</b><b class="${w==='b'?(cl?'wb':'lb'):''}">${y}</b></div>`}).join('');
  return `<div class="row sec"><h3>${name}</h3><b class="${a>b?'ca':''}"${tip(`${tag('a')}: ahead in ${a} here`)}>${a}</b><b class="${b>a?'cb':''}"${tip(`${tag('b')}: ahead in ${b} here`)}>${b}</b></div>${body}`}).join('')}
const legend=()=>`<p class="key"><span class="lg"><i class="w"></i>Clear win:</span> still ahead in at least 90% of 300 random resamples of each player’s games. <span class="lg"><i></i>Open circle:</span> ahead, but less consistently.</p>`;
/* Categories ahead, always in the same order as the columns: solid for clear wins, lighter for the rest. */
function tally(j,c){const seg=(n,k)=>n>0?`<i class="${k}" style="flex:${n}"></i>`:'',[ca,cb]=c||[0,0],side=(s,n,k)=>`<div class="c${s}"><span>${nm(s)}</span><b>${n}</b><small${tip('Clear wins','Still ahead in at least 90% of 300 random resamples of each player’s games.')}>${c?`${k} clear`:' '}</small></div>`;
  return `<p class="ph">Categories ahead</p><div class="score">${side('a',j.a,ca)}<div><span>Even</span><b>${j.t}</b></div>${side('b',j.b,cb)}</div><div class="split" aria-hidden="true">${seg(ca,'a')}${seg(j.a-ca,'a l')}${seg(j.t,'')}${seg(j.b-cb,'b l')}${seg(cb,'b')}</div>`}
/* When the clear wins favor someone else than the full count does, say so. */
function clearWords(j,a,b,n){const x=j.a===j.b?0:j.a>j.b?1:-1,y=a===b?0:a>b?1:-1;return `${x&&y&&x!==y?`<b>Counting only clear wins, ${nm(y>0?'a':'b')} is ahead.</b> `:x&&!y?'<b>Counting only clear wins, they are even.</b> ':''}${n?`${n===1?'The other lead is':`The other ${n} leads are`} close enough to be luck.`:''}`}
/* ---------- charts ---------- */
function court(games,f,cls){const m={};let max=1;for(const g of games)for(const s of f.garb&&!uneven()?[g.seg[0]]:g.seg)for(const[x,y]of s.sh){const k=(x>>1)+','+(Math.max(0,y)>>1);m[k]=(m[k]||0)+1}
  for(const k in m)if(k!=='12,0')max=Math.max(max,m[k]);
  let o='';for(const k in m){const[x,y]=k.split(',').map(Number);o+=`<circle cx="${x*2+1}" cy="${y*2+1.5}" r="${Math.min(1.05,.22+.83*Math.sqrt(m[k]/max)).toFixed(2)}"/>`}
  return `<svg viewBox="0 0 50 36" role="img" aria-label="Shot map"><g fill="none" stroke="var(--line2)" stroke-width=".25"><path d="M0 .2H50M3 0V9A23.75 23.75 0 0 0 47 9V0M17 0V15H33V0M19 15a6 6 0 0 0 12 0"/></g><g fill="var(--${cls})">${o}</g></svg>`}
function trend(A,B,at=127){const N=10,r=vs=>vs.map((v,i)=>i<N-1?null:vs.slice(i-N+1,i+1).reduce((s,x)=>s+x[at],0)/N).slice(N-1),a=r(A.vs),b=r(B.vs);if(!a.length||!b.length)return'<p class="mut">Needs at least 10 games each.</p>';
  const n=Math.max(a.length,b.length),hi=Math.max(...a,...b)+2,lo=Math.min(0,...a,...b),X=i=>i/Math.max(1,n-1)*1000,Y=v=>100-(v-lo)/(hi-lo)*100,path=(z,c)=>`<path d="M${z.map((v,i)=>X(i).toFixed(1)+' '+Y(v).toFixed(2)).join('L')}" stroke="var(--${c})"/>`;
  let g='',t='';for(let v=0;v<hi;v+=10){g+=`<path d="M0 ${Y(v)}H1000" stroke="var(--line)" class="g"/>`;t+=`<span style="top:${Y(v).toFixed(2)}%">${v}</span>`}
  return `<div class="trend" role="img" aria-label="Rolling 10-game average"><div class="ys">${t}</div><svg viewBox="0 0 1000 100" preserveAspectRatio="none" fill="none">${g}${path(a,'a')}${path(b,'b')}</svg><div class="xs"><span>Game 10</span><span>${n+N-1}</span></div></div>`}
/* ---------- page ---------- */
/* Which games each list shows: all of them, or the ones that were left out when it was opened (a game added back stays in sight). */
const only={a:null,b:null},gone=s=>new Set(D[s].games.filter(g=>!keep(g,st)).map(g=>g.k));
function log(side,open){return `<details id="log${side}" data-log="${side}"${open?' open':''}><summary>${icon('chevron-right')}${esc(full(side))}<span class="n">${pick(side,st).length} of ${D[side].games.length} games used</span></summary><div>${open?gameList(side):''}</div></details>`}
/* built when first opened: a long career is 1,600 rows */
function gameList(side){const f=st,o=only[side],n=gone(side).size;return `<div class="tabs"><button type="button" class="btn${o?' on':''}" aria-pressed="${!!o}" data-show="${side}out">Left out<span class="n">${n}</span></button><button type="button" class="btn${o?'':' on'}" aria-pressed="${!o}" data-show="${side}all">All<span class="n">${D[side].games.length}</span></button><button type="button" class="btn bare" data-top>${icon('arrow-up')}Back to the score</button></div>`+(o&&!o.size?'<p class="mut">No games are left out.</p>':'')+D[side].games.filter(g=>!o||o.has(g.k)).map(g=>{const p=g.seg[0].p.map((x,i)=>Math.round(x+g.seg[1].p[i])),k=keep(g,f),z=b=>has(g)&HAS[b];return `<label class="gm${k?'':' out'}"><input type="checkbox" data-g="${g.k}" ${k?'checked':''}><span class="d">${day(g.d)}</span><span class="o">${g.h?'vs.':'at'} ${esc(g.opp)}, ${g.sc[0]>g.sc[1]?'W':'L'} ${g.sc[0]}–${g.sc[1]}</span>${reasonNote(g)}<span class="s"${tip('Points, rebounds, assists')}>${p[13]}/${z('REB')?p[6]+p[7]:'–'}/${z('AST')?p[8]:'–'}</span><span class="m">${g.min===null||!z('MIN')?'':g.min+' min'}</span></label>`}).join('')}
function listGames(x){const s=x[0],e=$('#log'+s);only[s]=x.endsWith('out')?gone(s):null;e.open=true;e.lastElementChild.innerHTML=gameList(s);bindGames();return e}
function bioRow(){const a=D.a,b=D.b,age=x=>{const m=/(\d+)\/(\d+)\/(\d+)/.exec(x.bio.dob);if(!m)return'–';return((new Date(x.games[0].d)-new Date(+m[3],m[2]-1,+m[1]))/31557600000).toFixed(1)};
  return `<table class="tbl pair"><thead><tr><th>Background</th><th class="ca">${nm('a')}</th><th class="cb">${nm('b')}</th></tr></thead><tbody>${[['Age at first game here',age(a),age(b)],['Height',a.bio.height,b.bio.height],['Weight',a.bio.weight,b.bio.weight],['Drafted',a.bio.draft,b.bio.draft]].map(r=>`<tr><td>${r[0]}</td><td>${esc(r[1]||'–')}</td><td>${esc(r[2]||'–')}</td></tr>`).join('')}</tbody></table>`}
function h2hHTML(){const h=D.h2h||[];if(D.h2h_ready===false||D.h2h_ready===null)return'<p class="mut">Looking up their older games against each other…</p>';if(D.h2h_ready==='failed')return'<p>Their older games against each other couldn’t be loaded right now.</p>';if(!h.length)return'<p>They haven’t played against each other.</p>';const w=h.filter(g=>g.sc[0]>g.sc[1]).length,av=(s,i)=>{const l=h.map(g=>i<0?g[s][16]??(g[s][8]===null||g[s][9]===null?null:g[s][8]+g[s][9]):g[s][i]).filter(x=>x!==null&&x!==undefined);return l.reduce((t,x)=>t+x,0)/l.length},ok=(x,f)=>isFinite(x)?f(x):'–',T=s=>{const l=h.filter(g=>g[s][3]!==null&&g[s][7]!==null),t=i=>l.reduce((z,g)=>z+g[s][i],0);return ok(t(15)/2/(t(3)+.44*t(7)),P1)};
  const l=[['Points',15],['Rebounds',-1],['Assists',10],['Steals',11],['Blocks',12],['Turnovers',13],['Minutes',0],['Plus/minus',1]];
  return `<p>${w===h.length-w?`Split ${w}–${w}`:w>h.length-w?`${nm('a')}’s teams lead ${w}–${h.length-w}`:`${nm('b')}’s teams lead ${h.length-w}–${w}`} over ${h.length} game${h.length>1?'s':''}, playoffs included. Averages:</p><table class="tbl pair"><thead><tr><th></th><th class="ca">${nm('a')}</th><th class="cb">${nm('b')}</th></tr></thead><tbody>${l.map(([n,i],j)=>`<tr><td><span tabindex="${j?-1:0}"${stat(n)}>${n}</span></td>${['a','b'].map(s=>`<td>${ok(av(s,i),i===1?SG:F1)}</td>`).join('')}</tr>`).join('')}<tr><td>True shooting</td><td>${T('a')}</td><td>${T('b')}</td></tr></tbody></table>`}
/* ---------- who is compared, and how: the two buttons and the settings beneath them ---------- */
const OUT=[['garb','No garbage time','Garbage time','Cuts the minutes after a game was decided.'],['inj','No injury exits','Injuries and ejections','Drops games he left early because he was hurt or thrown out.'],['pull','No pulled games','Pulled games','Drops games with a benching, foul trouble or a minutes limit.'],['blow','No blowouts','Blowouts','Drops games he sat out the end of because the score was lopsided.']];
const RATES=[['game','Per game'],['36','Per 36 minutes'],['100','Per 100 possessions']];
const drop=(key,text,title,body)=>`<button type="button" class="btn dd" data-set="${key}" aria-haspopup="dialog"${tip(title,body)}>${text}${icon('chevron-down')}</button>`;
const cutChip=(k,t,what,why)=>`<span class="fc"><button type="button" data-set="out" aria-haspopup="dialog"${tip(what,why)}><span class="v">${t}</span></button><button type="button" class="off" data-cut="${k}" aria-label="Count ${what.toLowerCase()} again"${tip('Count them again')}>${icon('x')}</button></span>`;
const mine=(s,wait)=>D&&D[s]&&D[s].bio&&(!wait||String(D[s].bio.id)===String(st[s]))?D[s]:null; // his data, unless it is still loading
function players(wait,years=sea){const live=!window.DATA;
  return `<div class="who">${['a','b'].map(s=>{const d=mine(s,wait),p=d?d.bio:sports.known(st[s]),y=wait||!d?st['s'+s]:d.games[0]?.s||st['s'+s],img=p&&p.img&&!(window.DATA&&window.DATA.embed)?`<img src="${esc(p.img)}" alt="" onerror="spare(this,'${s}')">`:'';
    return `<div class="p ${s}"><button type="button" class="pl" data-p="${s}" ${live?'aria-haspopup="dialog"'+tip('Change player','Any player in any league.'):'disabled'}>${img}<span class="nm">${p?esc(p.name):wait===2?'Choose a player':'<i class="sk"></i>'}${p&&years!==sea?`<small>${sports.kind(p,st[s])}</small>`:''}</span>${live?icon('chevron-down'):''}</button>${live&&st.mode==='season'?`<button type="button" class="btn dd" data-set="s${s}" aria-haspopup="dialog" ${d?'':'disabled'} aria-label="${s==='a'?'First':'Second'} player’s season${y?', '+years(y):''}"${tip(`Season for ${p?p.name:'this player'}`)}>${y?years(y):'Season'}${icon('chevron-down')}</button>`:''}</div>`}).join('<span class="vs">vs.</span>')}${wait||years!==sea||window.DATA?'':`<nav class="jump" aria-label="Jump to">${[['shots','target','Shots'],['trend','chart-line','Trends'],['picks','list','Games']].map(([to,i,t])=>`<button type="button" class="btn bare" data-jump="${to}">${icon(i)}${t}</button>`).join('')}</nav>`}</div>`}
function head(wait){if(sports.active()&&!window.DATA)return sports.head(wait);
  const live=!window.DATA,flat=!wait&&uneven(),cuts=OUT.filter(([k])=>st[k]);
  return players(wait)+`<div class="bar" role="group" aria-label="Settings">${live?drop('mode',st.mode==='first'?`First ${(wait?st.n:D.n)||''} games`:st.mode==='season'?'One season':'Whole career','Which games','The start of each career, one season each, or everything.')+drop('ty',st.ty===3?'Playoffs':'Regular season','Season type'):''}${drop('basis',(RATES.find(r=>r[0]===st.basis)||RATES[0])[1],'Rate','How counting stats are evened out.')}
  ${flat?'':`<span class="cuts"><button type="button" class="btn bare" data-set="out" aria-haspopup="dialog"${tip('What to leave out','Garbage time, early exits and blowouts.')}>${icon('list-filter')}Leave out${cuts.length?`<span class="n">${cuts.length}</span>`:''}</button>${cuts.map(o=>cutChip(...o)).join('')}</span>`}${asking.add()}</div>${flat?`<p class="mut">${UNEVEN}</p>`:''}`}
/* The page is redrawn whole. Whatever had the focus gets it back. */
function paint(top,html){const f=document.activeElement,k=f&&['set','p','f','g'].find(k=>f.dataset&&f.dataset[k]),v=k&&f.dataset[k],bar=$('#head');
  if(bar.was!==top)bar.innerHTML=bar.was=top;$('#app').innerHTML=html;if(k&&!f.isConnected)document.querySelector(`:is(#head,#app) [data-${k}="${v}"]`)?.focus({preventScroll:true})}
const undo=()=>Object.keys(st.over).length?`<button type="button" class="btn" data-reset>${icon('undo-2')}Undo my changes</button>`:'';
const byHand=()=>{const n=Object.keys(st.over).length;return n?`<div class="hand">You changed ${n} game${n>1?'s':''} by hand.${undo()}</div>`:''};
const outline=text=>`<p id="msg" class="hl" role="status">${esc(text)}</p><div class="sk" aria-hidden="true"><i class="big s"></i>${'<i class="tr"></i>'.repeat(12)}</div>`;
const trouble=(text,btns)=>`<div class="empty"><p id="msg">${esc(text)}</p><div class="act">${btns}</div></div>`;
const cutsHTML=()=>`<p class="ph">Leave out</p>${OUT.map(([k,,t,w])=>`<label class="sw"><span>${t}<small>${w}</small></span><input type="checkbox" role="switch" data-f="${k}" ${st[k]?'checked':''}></label>`).join('')}`;
function again(o){Object.assign(st,o,{over:{}});load()}
const settings={
  mode:a=>ui.menu(a,{title:'Which games',num:st.mode==='first'?{v:st.n||99,label:'How many games',min:5,max:400,set:n=>{st.n=Math.max(5,Math.min(400,n));load()}}:null,items:[['first','First games','The same number from the start of each career'],['season','One season','Pick a season for each'],['career','Whole career','Every game so far']].map(([k,t,sub])=>({t,sub,on:st.mode===k,run:()=>k===st.mode||again({mode:k,n:0})}))}),
  ty:a=>ui.menu(a,{title:'Season type',items:[[2,'Regular season'],[3,'Playoffs']].map(([k,t])=>({t,on:st.ty===k,run:()=>k===st.ty||again({ty:k,n:0})}))}),
  basis:a=>ui.menu(a,{title:'Rate',items:RATES.map(([k,t])=>({t,on:st.basis===k,run:()=>{st.basis=k;redo(render)}}))}),
  season:(a,s)=>{const d=mine(s,1),cur=x=>st['s'+x]||mine(x,1)?.games[0].s||0;if(d)ui.menu(a,{title:`Season for ${d.bio.last}`,items:[...d.seasons].reverse().map(y=>({t:sea(y),on:y===cur(s),run:()=>{st.sa=cur('a');st.sb=cur('b');st['s'+s]=y;load()}}))})},
  sa:a=>settings.season(a,'a'),sb:a=>settings.season(a,'b'),
  out:a=>{ui.pop(a,'What to leave out',cutsHTML()).onchange=x=>{const k=x.target.dataset.f;if(k)cut(k,+x.target.checked)}}};
/* What is on screen may still be the last matchup: while one loads, or after it failed, a changed setting asks for it again. */
function redo(draw){if(ready)save(1),draw();else load()}
function cut(k,v){st[k]=v;redo(render)}
function render(){nameGames();
  clearTimeout(timer);timer=0;const cs=cats(ut()),ga=pick('a',st),gb=pick('b',st),app=$('#app'),open=[...document.querySelectorAll('details[open]')].map(x=>x.id);
  if(!ga.length||!gb.length){paint(head(),trouble('No games left. Turn off a filter or add games back.',`<button type="button" class="btn pri" data-all>Count every game</button>`));return}
  const A=calc(ga,st),B=calc(gb,st),j=judge(A,B,cs),blank={};for(const k in j.w)blank[k]=.5;
  const lead=j.a===j.b?null:j.a>j.b?'a':'b',lo=Math.min(j.a,j.b),hi=Math.max(j.a,j.b);
  const base={...st,garb:0,inj:0,pull:0,blow:0,over:{}},plays=!uneven()&&[...D.a.games,...D.b.games].some(g=>g.pbp),sc=!plays?[['Every game',base],['Same, per 36 minutes',{...base,basis:'36'}]]:[['Every game, every minute',base],['Garbage time cut',{...base,garb:1}],['Injuries & ejections out too',{...base,garb:1,inj:1}],['Pulled games out too',{...base,garb:1,inj:1,pull:1}],['Same, per 36 minutes',{...base,garb:1,inj:1,pull:1,basis:'36'}],['Whole blowouts out too',{...base,garb:1,inj:1,pull:1,blow:1}]];
  const left=(s,g)=>{const n=D[s].games.length-g.length,t=`${n} left out`;return `${nm(s)}: ${g.length} games used, ${n?`<button type="button" class="lk" data-left="${s}"${tip('See these games','With the reason for each, and a box to count it again.')}>${t}</button>`:t}.`};
  const same=f=>!Object.keys(st.over).length&&(plays?['garb','inj','pull','blow','basis']:['basis']).every(k=>f[k]===st[k]);
  const sr=sc.map(([t,f])=>{const x=pick('a',f),y=pick('b',f);if(!x.length||!y.length)return'';const q=judge(calc(x,f),calc(y,f),cs);return{t,f,q,x:x.length,y:y.length}}).filter(Boolean),wins=[sr.filter(r=>r.q.a>r.q.b).length,sr.filter(r=>r.q.b>r.q.a).length];
  const secs=cs.map(([n,l])=>{const c=x=>l.filter(z=>j.w[z[0]]===x).length;return[n,c('a'),c('b')]}),sw=[secs.filter(s=>s[1]>s[2]).length,secs.filter(s=>s[2]>s[1]).length];
  const zone=(t,r,i)=>`<div class="zone"><h3>${t}${r?` <small>${r}</small>`:''}</h3>${[[A,'a'],[B,'b']].map(([m,c])=>{const v=sum(m.vs.filter(x=>x.has&HAS.ZONE));if(!v[1])return`<p>${nm(c)}: shot distances weren’t recorded</p>`;return`<div class="meter"><i class="${c}" style="width:${Math.min(100,100*v[76+i]/v[1]*1.6).toFixed(1)}%"></i></div><p>${P0(v[76+i]/v[1])} of ${nm(c)}’s shots, made ${P0(v[80+i]/v[76+i]||0)}</p>`}).join('')}</div>`;
  const ys=s=>[...new Set((s==='a'?ga:gb).map(g=>g.s))],by=[['a',ga],['b',gb]].flatMap(([s,g])=>ys(s).map(y=>[s,y,calc(g.filter(x=>x.s===y),st)]));
  const some=g=>g.some(x=>x.pbp),none='<p class="mut">Shot spots start in 2002-03</p>',full=[...A.vs,...B.vs].every(v=>(v.has&NEED.gmsc)===NEED.gmsc);
  const pair=(first,rows)=>`<table class="tbl pair"><thead><tr><th>${first}</th><th class="ca">${nm('a')}</th><th class="cb">${nm('b')}</th></tr></thead><tbody>${rows}</tbody></table>`;
  const headline=()=>{const [p,q]=lead==='a'?['a','b']:['b','a'],stable=lead&&wins[lead==='a'?0:1]===sr.length;return !lead?`${nm('a')} and ${nm('b')} are even, ${lo}–${lo}`:hi-lo<=3?`${nm(p)} edges ${nm(q)}`:stable?`${nm(p)} leads ${nm(q)}`:`${nm(p)} leads ${nm(q)}, but it depends on the games`};
  document.title=(D.demo?'Stat Moose demo · ':'')+`${tag('a')} vs. ${tag('b')}`+(twin()?` · ${D.a.bio.last}`:'');
  paint(head(),`<div class="cols"><section class="lead"><h1 class="hl" id="hl" tabindex="-1">${headline()}</h1><div id="tally">${tally(j)}</div><p id="sure">Checking how sure each category is…</p>
  <p class="mut">${st.mode==='first'?`First ${D.n} ${D.ty===3?'playoff ':''}games of each career.`:''} ${left('a',ga)} ${left('b',gb)} ${['a','b'].filter(s=>D[s].of).map(s=>`${D[s].games.length} of ${nm(s)}’s${st.mode==='first'?' first':''} ${D[s].of} games have box scores we can use. `).join('')}${reasonCounts()}</p>${byHand()}${D.failed?`<p class="fixed warn">${icon('triangle-alert')}${D.failed} game${D.failed>1?'s':''} couldn’t be loaded and ${D.failed>1?'are':'is'} missing here. Reload to try again.</p>`:''}</section>
  <section class="hold"><h2>Does the answer hold up?</h2><table class="tbl pair"><thead><tr><th>What’s left out</th><th class="ca">${nm('a')}</th><th class="cb">${nm('b')}</th></tr></thead><tbody>${sr.map(r=>`<tr class="${same(r.f)?'me':''}"><td><span tabindex="0"${tip(r.t,`${r.x} and ${r.y} games. ${r.q.a===r.q.b?'Even.':`${tag(r.q.a>r.q.b?'a':'b')} leads.`}`)}>${r.t}</span>${same(r.f)?' <small class="sub">now</small>':''}</td><td class="${r.q.a>r.q.b?'ca k':''}">${r.q.a}</td><td class="${r.q.b>r.q.a?'cb k':''}">${r.q.b}</td></tr>`).join('')}</tbody></table></section>
  <section class="every"><h2>Every category</h2>${legend()}<div id="cats">${rowsHTML(A,B,cs,j,blank)}</div>${missingHTML(A,B,ga,gb,cs,j,st.basis)}</section>
  <div class="side"><section><h2>What kind of player each one is</h2>${[['a',A],['b',B]].map(([s,m])=>`<h3 class="c${s}">${nm(s)}: ${type(m,D[s].bio.pos)}</h3><p>${blurb(m)}</p>`).join('')}
  ${pair('Style, not scored',[['Minutes per game','min',F1],['Share of team plays used','usg',P1],['Shots that were threes','tpar',P1],['Baskets he created himself','self',P1],['Step-back shots '+ut(),'step',F1],['Dunks '+ut(),'dunk',F1]].map(([t,k,f],i)=>`<tr><td><span tabindex="${i?-1:0}"${stat(t)}>${t}</span></td><td>${isFinite(A[k])?f(A[k]):'–'}</td><td>${isFinite(B[k])?f(B[k]):'–'}</td></tr>`).join(''))}</section>
  <section id="honors">${honorsHTML()}</section><section><h2>Who they are</h2>${bioRow()}</section><section><h2>Head to head</h2><div id="h2h">${h2hHTML()}</div></section></div>
  </div>
  <section id="shots"><h2>Where they shoot</h2>${[...A.vs,...B.vs].some(v=>v.has&HAS.ZONE)?`<div class="courts"><figure><figcaption class="ca">${nm('a')}</figcaption>${some(ga)?court(ga,st,'a'):none}</figure><figure><figcaption class="cb">${nm('b')}</figcaption>${some(gb)?court(gb,st,'b'):none}</figure><div class="zones">${zone('At the rim','0–3 feet',0)}${zone('Floater range','4–9 feet',1)}${zone('Midrange','twos from 10+ feet',2)}${zone('Threes','',3)}</div></div>`:'<p>Shot distances weren’t recorded in these seasons.</p>'}</section>
  <div class="two"><section id="trend"><h2>How each one developed</h2><p class="mut">Average ${full?'Game Score':'points'} over the previous 10 games used. ${color('a',nm('a'))}, ${color('b',nm('b'))}.</p>${trend(A,B,full?127:13)}</section>
  <section><h2>Season by season</h2><div class="scroll"><div class="wrap" tabindex="0" role="region" aria-label="Season by season"><table class="tbl"><thead><tr><th class="l">Season</th>${['G','PTS','REB','AST','TS%','BPM'].map(c=>`<th tabindex="0"${stat(c)}>${c}</th>`).join('')}</tr></thead><tbody>${by.map(([s,y,m])=>`<tr><td class="l">${color(s,nm(s))}${twin()?'':` ’${String(y-1).slice(2)}–${String(y).slice(2)}`}</td><td>${m.n}</td>${[[m.pts,F1],[m.reb,F1],[m.ast,F1],[m.ts,P1],[m.bpm,SG]].map(([x,f])=>`<td>${isFinite(x)?f(x):'–'}</td>`).join('')}</tr>`).join('')}</tbody></table></div></div></section></div>
  <section><div class="h" id="picks"><h2>Pick the games yourself</h2>${undo()}</div><p class="mut">Uncheck a game to drop it, or check one to add it back. Everything above updates. Numbers are points, rebounds and assists. Pulled games include benchings, foul trouble and minutes limits. “Likely” means the minutes, substitutions or absences suggest a reason but don’t prove it.${D.demo?'':' Older games may lack reports. Benchings are easy to miss, so check the list for players other than Flagg and Doncic.'}</p>${log('a',open.includes('loga'))}${log('b',open.includes('logb'))}
  <details id="how"><summary>${icon('chevron-right')}How this works</summary><ul><li><b>Garbage time</b> starts in the fourth quarter once a lead is too big for the time left (25 with 9–12 minutes to go, 20 with 6–9, 10 under 6), a team has two or fewer starters on the floor, and it never gets closer than that again.</li><li><b>Clear win</b> means he stays ahead at least 90% of the time when each player’s games are redrawn at random 300 times.</li>${D.demo?'<li>The players, games, shot locations and league averages are fictional. Change the filters to recalculate the comparison from these sample games.</li>':`<li><b>On-court numbers</b> come from replaying every substitution, so possessions, assist %, rebound % and on/off are counted, not estimated. That makes them slightly different from Basketball-Reference.</li><li><b>PER, Box Plus/Minus, VORP and Win Shares</b> use the published formulas on exactly these games. Expect Box Plus/Minus within about half a point of Basketball-Reference.</li>`}<li>Many categories overlap, so read the total as a summary. Section wins: ${nm('a')} ${sw[0]}, ${nm('b')} ${sw[1]}.</li></ul></details></section>
  <footer class="notes">${D.demo?'<p>Stat Moose demo · Fictional data generated offline.</p>':`<p>ESPN play-by-play and box scores, Basketball-Reference older seasons, honors and league averages. Data as of ${day(D.asof)}.${window.DATA&&window.DATA.live?` <a href="${esc(window.DATA.live)}" target="_blank" rel="noopener">Open the live version</a> to compare any two players.`:''}</p>${asking.credit()}`}</footer>`);
  for(const i of open){const e=document.getElementById(i);if(e)e.open=true}bind();ui.tables();
  const mine=timer=setTimeout(async()=>{const c=await confidence(A,B,cs,st.basis,()=>timer===mine);if(!c||timer!==mine)return;$('#cats').innerHTML=rowsHTML(A,B,cs,j,c);let a=0,b=0;for(const k in j.w){if(j.w[k]==='a'&&c[k]>=.9)a++;if(j.w[k]==='b'&&1-c[k]>=.9)b++}$('#tally').innerHTML=tally(j,[a,b]);$('#sure').innerHTML=clearWords(j,a,b,Object.keys(j.w).length-j.x-j.t-a-b);document.body.dataset.ready=1},30);lateH2H();lateHonors()}
function bind(){document.querySelectorAll('[data-log]').forEach(e=>e.ontoggle=()=>{const d=e.lastElementChild;if(e.open&&!d.firstChild){d.innerHTML=gameList(e.dataset.log);bindGames()}});bindGames()}
function bindGames(){document.querySelectorAll('[data-g]').forEach(e=>e.onchange=()=>{const y=scrollY,id=e.dataset.g;st.over[id]=e.checked;save(1);render();scrollTo(0,y)})}
/* Every question, matchup and setting is a step the browser's Back can undo. The first address, and one reached with Back, only gets tidied. */
let quiet=true;
function address(h,step){h='#'+h;if(h!==location.hash)history[step&&!quiet?'pushState':'replaceState'](null,'',h);if(step)quiet=false}
function save(step){if(window.DATA||asking.alone())return;const o=asking.link();for(const k of['a','b','mode','n','sa','sb','ty','garb','inj','pull','blow','basis'])o[k]=st[k];const ov=Object.entries(st.over).map(([k,v])=>(v?'+':'-')+k).join('_');if(ov)o.g=ov;if(st.role)o.role=st.role;address(new URLSearchParams(o),step)}
function read(){const p=new URLSearchParams(location.hash.slice(1));for(const[k,v]of p){if(k==='g')st.over=Object.fromEntries(v.split('_').map(x=>[x.slice(1),x[0]==='+']));else if(k in st)st[k]=['a','b','mode','basis','role'].includes(k)?v:+v}}
let run=0,ready=false; // ready: D is the comparison the settings describe
const held=new Map(),match=()=>[st.a,st.b,st.mode,st.n,st.sa,st.sb,st.ty].join(); // comparisons of this visit, for Back
function adopt(d){D=d;ready=true;cache.clear();only.a=only.b=null;if(st.mode==='first'&&!st.n)st.n=d.n;held.set(match(),d);if(held.size>8)held.delete(held.keys().next().value)}
async function load(step=1){asking.sync();const was=quiet&&held.get(match());ready=false;const me=++run;let waiting=1;clearTimeout(timer);timer=0;const app=$('#app'),key=Math.random().toString(36).slice(2);save(step);document.body.dataset.ready='';
  if(sports.active())return sports.load(me);
  if(was){adopt(was);render();return}
  paint(head(1),outline('Loading games…'));
  const t=setInterval(async()=>{try{const r=await(await fetch('/api/progress?key='+key)).json();if(r.text&&me===run&&$('#msg'))$('#msg').textContent='Loading '+r.text}catch{}},400);
  try{const q=new URLSearchParams({a:st.a,b:st.b,mode:st.mode,n:st.n,sa:st.sa,sb:st.sb,ty:st.ty,key});quickLook(q,()=>me===run&&waiting);let r;do r=await fetch('/api/compare?'+q);while(r.status===425&&me===run);const d=await r.json();waiting=0;if(me!==run)return;if(!r.ok)throw new Error(typeof d.detail==='string'?d.detail:'Something went wrong');if(st.a===st.b&&!st.sa&&!st.sb&&d.a.seasons.length>1){[st.sa,st.sb]=d.a.seasons.slice(-2);return load(0)}adopt(d);save();render();checkReasons(d,me)}
  catch(e){waiting=0;if(me===run){paint(head(2),trouble(e.message,`<button type="button" class="btn pri" data-one>Compare one season each</button><button type="button" class="btn bare" data-flagg>Back to Flagg vs. Doncic</button>`))}}finally{clearInterval(t)}}
/* Back from an answer to the comparison that was on screen before it. */
function restore(o){run++;Object.assign(st,o.st);if(sports.active())load();else{D=o.D;ready=true;cache.clear();save(1);render()}}
function ask(side){sports.search(side)}
$('#cls').onclick=()=>$('#dlg').close();
for(const e of[$('#head'),$('#app')])e.onclick=x=>{const b=x.target.closest('button');if(!b)return;const d=b.dataset,other=sports.active()&&!window.DATA;
  if(d.set)(other?sports.settings:settings)[d.set]?.(b);
  else if(d.p)ask(d.p);
  else if(d.cut)other?sports.cut(0):cut(d.cut,0);
  else if(d.left){const e=listGames(d.left+'out');e.scrollIntoView({block:'start'});(e.querySelector('input')||e.querySelector('button')).focus({preventScroll:true})}
  else if(d.show){listGames(d.show);$(`[data-show="${d.show}"]`).focus()}
  else if('top'in d){scrollTo({top:0});$('#hl').focus({preventScroll:true})}
  else if('off'in d)asking.off(b);
  else if(d.c)asking.edit(b);
  else if(d.jump)document.getElementById(d.jump)?.scrollIntoView({block:'start',behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'});
  else if('reset'in d){st.over={};save(1);other?sports.draw():render();$('#loga summary').focus({preventScroll:true})}
  else if('all'in d){Object.assign(st,{garb:0,inj:0,pull:0,blow:0,over:{}});save(1);render()}
  else if('one'in d)again({mode:'season',sa:0,sb:0,ty:2});
  else if('flagg'in d)again({a:'5041939',b:'3945274',mode:'first',n:99,ty:2,...(other?{basis:'game',garb:1}:{})})};
addEventListener('popstate',()=>{if(window.DATA)return;quiet=true;document.querySelectorAll('dialog[open]').forEach(d=>d.close());if(asking.boot(1))return;Object.assign(st,PLAIN,{over:{}});read();st.n=st.n||(location.hash?0:99);load()});
if(window.DATA){D=window.DATA;ready=true;if(D.embed)document.body.classList.add('embed');st.mode=D.mode;st.n=D.n;render()}else if(!asking.boot()){read();if(!location.hash)st.n=99;load()}
