'use strict';
/* Box-score averages from the season logs, shown while the play-by-play loads. */
const QUICK=[['Points',s=>s[12]/s.n],['Rebounds',s=>s[7]/s.n],['Assists',s=>s[8]/s.n],['Steals',s=>s[9]/s.n],['Blocks',s=>s[10]/s.n],['Turnovers',s=>s[11]/s.n,1],['Minutes',s=>s[0]/s.n,0,1],
  ['Field goal %',s=>s[1]/s[2],0,2],['3-point %',s=>s[3]/s[4],0,2],['Free throw %',s=>s[5]/s[6],0,2],['True shooting %',s=>s[12]/2/(s[2]+.44*s[6]),0,2]];
async function quickLook(q,live){
  const t=performance.now();
  try{
    const r=await fetch('/api/preview?'+q);if(!r.ok)return;const d=await r.json(),wait=250-(performance.now()-t);
    if(wait>0)await new Promise(f=>setTimeout(f,wait)); // seen before: the full page is about to arrive, so don't flash this first
    if(!live()||!d.a.n||!d.b.n)return;
    const A=Object.assign(d.a.sum,{n:d.a.n}),B=Object.assign(d.b.sum,{n:d.b.n}),show=(v,k)=>!isFinite(v)?'–':k===2?P1(v):F1(v),said=$('#msg')?$('#msg').textContent:'Loading games…';
    const at=scrollY,who=s=>esc(st.a===st.b&&st['s'+s]?sea(st['s'+s]):d[s].bio.last);for(const s of['a','b'])sports.meet(d[s].bio);
    paint(head(1),`<section class="lead"><h1 class="hl">Quick look</h1><p id="msg" role="status">${esc(said)}</p><p class="mut">Box-score averages over ${d.a.n===d.b.n?`${d.a.n} games each`:`${d.a.n} and ${d.b.n} games`}, with nothing left out. The full comparison replaces this when it’s ready.</p></section>
    <div class="cols"><section class="every"><div class="row colh"><span>Per game</span><b class="ca">${who('a')}</b><b class="cb">${who('b')}</b></div>${QUICK.map(([name,f,low,k])=>{const x=f(A),y=f(B),w=k===1||!isFinite(x)||!isFinite(y)||show(x,k)===show(y,k)?'':(x>y)!==!!low?'a':'b';return `<div class="row"><span${stat(name)}>${name}${low?' <small class="sub">Lower is better</small>':''}</span><b class="${w==='a'?'la':''}">${show(x,k)}</b><b class="${w==='b'?'lb':''}">${show(y,k)}</b></div>`}).join('')}</section></div>`);scrollTo(0,at);
  }catch{}}
