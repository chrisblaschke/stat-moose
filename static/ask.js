'use strict';
// The question box. The server does the understanding and the counting (ask.py); this only shows the answer and its editable parts.
const asking=(()=>{
  const top=document.getElementById('top'),box=document.getElementById('ask'),TRY=['flagg 40 point games','luka vs flagg first 99 games per 36','best 3p% this season min 5 attempts','luka step back 3s this season','last triple double by jokic','mavs scoring leaders'];
  const e=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const pack=q=>btoa(unescape(encodeURIComponent(JSON.stringify(q)))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
  const unpack=s=>{try{return JSON.parse(decodeURIComponent(escape(atob(s.replace(/-/g,'+').replace(/_/g,'/')))))}catch{return null}};
  const KEYS=['a','b','mode','ty','garb','inj','pull','blow','basis'];
  let now=null,run=0,started=false; // now: {text, aq, r: answer, sort: the column picked}
  const seen=new Map(); // answers of this visit, so the browser's Back shows them at once
  const here=()=>st.a.includes(':')?st.a.split(':')[0]:'nba';
  if(window.DATA)return{link:()=>({}),sync(){},boot:()=>false,alone:()=>false,add:()=>'',credit:()=>'',sport:here};
  top.hidden=box.hidden=false;
  const mac=/Mac|iP/.test(navigator.platform);
  top.innerHTML=`<div><button type="button" id="home" class="btn bare"${tip('Stat Moose','Compare any two players.')}>${icon('columns-2')}<span>Stat Moose</span></button>
    <form role="search"><label for="askq">${icon('search')}</label><input type="search" id="askq" role="combobox" aria-expanded="false" enterkeyhint="search" autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="300" aria-label="Ask about any player, team or season" placeholder="Ask about any player, team or season"><kbd${tip('Ask a question','',mac?'⌘K':'Ctrl K')}>/</kbd><button class="ib" aria-label="Ask"${tip('Ask','','Enter')}>${icon('corner-down-left')}</button><ul id="tries" role="listbox" aria-label="Suggestions" hidden></ul></form>
    <button type="button" id="copy" class="btn" aria-label="Copy link"${tip('Copy link','Opens exactly what you see now.')}>${icon('link')}<span>Copy link</span></button></div>`;
  box.innerHTML='<div class="out" role="region" aria-live="polite" aria-label="Answer"></div>';
  const form=top.querySelector('form'),input=form.querySelector('input'),out=box.firstChild,tries=form.querySelector('ul'),home=top.querySelector('#home'),app=document.getElementById('app'),bar=document.getElementById('head');
  const compare=on=>{app.hidden=bar.hidden=!on};let kept=null; // the comparison that was on screen before the answer

  /* The box opens like a command menu: what you asked lately, then examples. Typing narrows both. */
  const recent=()=>{try{return JSON.parse(localStorage.asked||'[]').slice(0,4)}catch{return[]}};
  const remember=t=>{try{localStorage.asked=JSON.stringify([t,...recent().filter(x=>x!==t)].slice(0,4))}catch{}};
  let list=[];
  function suggest(){
    const v=input.value.trim().toLowerCase(),same=!v||now&&v===(now.text||'').toLowerCase(),fits=t=>same?t.toLowerCase()!==v:t.toLowerCase().includes(v)&&t.toLowerCase()!==v,old=recent().filter(fits),ex=TRY.filter(t=>fits(t)&&!old.includes(t));
    list=[...old,...ex];
    const part=(name,l,i)=>l.length?`<li class="ph" role="presentation">${name}</li>`+l.map(t=>ui.option({html:`${icon(i)}<span>${e(t)}</span>`})).join(''):'';
    tries.innerHTML=part('Recent',old,'history')+part('Try',ex,'search');walk.none();tries.hidden=!list.length;input.setAttribute('aria-expanded',!!list.length);
  }
  const shut=()=>{tries.hidden=true;input.setAttribute('aria-expanded',false);walk.none()};
  const walk=ui.nav(input,tries,i=>send(list[i]));
  const send=text=>{text=text.trim();if(!text)return;const prev=text===input.value.trim()&&now&&now.r.ok?now.r.query:null;shut();input.blur();remember(text);go({text,prev})};
  form.onsubmit=x=>{x.preventDefault();send(input.value)};
  input.onfocus=()=>{input.select();suggest()};input.onclick=()=>{if(tries.hidden)suggest()};input.oninput=suggest;input.onblur=shut;
  input.addEventListener('keydown',x=>{if(x.key==='ArrowDown'&&tries.hidden){x.preventDefault();return suggest()}if(x.key!=='Escape')return;x.preventDefault();if(now&&input.value!==now.text)input.value=now.text||'';tries.hidden?input.blur():shut()});
  addEventListener('keydown',x=>{
    if(ui.busy()||x.altKey)return;const k=(x.metaKey||x.ctrlKey)&&x.key.toLowerCase()==='k';
    if(k||x.key==='/'&&!x.metaKey&&!x.ctrlKey&&!x.target.closest('input,textarea,select')){x.preventDefault();input.focus({preventScroll:true})}
  });
  top.querySelector('#copy').onclick=x=>{if(alone())hash();ui.copy(x.currentTarget)};
  home.onclick=()=>{if(now||app.hidden){run++;box.classList.remove('busy');back()}else scrollTo({top:0})};
  // On an answer, the corner button leads back to the comparison.
  const BACK=()=>kept||started&&D?'Back to the comparison':'Open comparison';
  function corner(){home.innerHTML=icon(now?'arrow-left':'columns-2')+`<span>${now?'Comparison':'Stat Moose'}</span>`;home.dataset.tip=now?BACK():'Stat Moose';if(now)delete home.dataset.body;else home.dataset.body='Compare any two players.';home.setAttribute('aria-label',home.dataset.tip)}
  corner();

  // hop: reached with the browser's Back or Forward. from: the condition that was changed, which gets the focus back.
  async function go({text,query,prev,keep,picks,sort,hop,from}){
    const me=++run,key=Math.random().toString(36).slice(2);if(text||!query)input.value=text||'';
    const say=t=>{const s=out.querySelector('.state');if(s)s.textContent=t};
    // A changed condition dims the old answer until the new one is here. A new question starts from an outline of one.
    if(out.innerHTML&&query)box.classList.add('busy');else{if(!now&&started&&D)kept={st:{...st,over:{...st.over}},D,y:scrollY};out.innerHTML=SKELETON;compare(false)}
    const had=hop&&seen.get(query?pack(query):text);
    const poll=had?0:setInterval(async()=>{try{const t=(await(await fetch('/api/ask/progress?key='+key)).json()).text;if(t&&me===run)say(t)}catch{}},900);
    let r=had;
    if(!r)try{const q=await fetch('/api/ask',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text,query,prev,key,picks})});if(!q.ok)throw 0;r=await q.json()}
    catch{r={ok:false,sentence:'Couldn’t reach the server. Check your connection and ask again.',suggestions:[],retry:{text,query,prev,keep,picks}}}
    clearInterval(poll);if(me!==run)return;box.classList.remove('busy');
    now={text,r,prev,sort,aq:r.ok&&(query||r.followed)?pack(r.query):null};if(!r.retry)seen.set(now.aq||text,r);
    if(r.ok&&query)input.value=now.text=text||r.title;
    show(r);corner();
    if(r.ok&&r.open){Object.assign(st,{role:''},r.open,{over:{...r.open.over}});if(keep)read();compare(true);started=true;load()}
    else{compare(false);hash(1)}
    if(from&&(document.activeElement===document.body||out.contains(document.activeElement))){const i=r.chips?r.chips.findIndex(c=>c.k===from.k):-1,l=[...out.querySelectorAll('.bar [data-c]')];(l.find(b=>+b.dataset.c===i)||l.at(-1))?.focus({preventScroll:true})}
    if(!keep&&!hop&&!from)scrollTo({top:0});
  }
  const picks=o=>JSON.stringify(Object.entries(o||{}).sort());
  const alone=()=>!!now&&app.hidden; // an answer without a comparison is on screen: one still loading behind it must not touch the address or the answer
  function link(){const o={};if(now&&now.r.ok&&now.r.open){if(KEYS.some(k=>String(st[k])!==String(now.r.open[k]))||picks(st.over)!==picks(now.r.open.over))clear();else Object.assign(o,tag())}else if(now)clear();return o}
  const tag=()=>({...(now.text?{ask:now.text}:{}),...(now.aq?{aq:now.aq}:{}),...(now.sort?{sort:[now.sort.i,now.sort.dir,now.sort.name].join('~')}:{})});
  const hash=step=>address(new URLSearchParams(tag()),step);
  function clear(){now=null;out.innerHTML='';input.value='';compare(true);kept=null;corner()}
  // The comparison changed under the answer (another player, season or number of games): the answer no longer describes it, so it goes.
  function sync(){started=true;if(!now||!now.r.open){if(now)clear();return}const o=now.r.open;if([...KEYS,'n','sa','sb'].some(k=>String(st[k])!==String(o[k])))clear()}
  function back(){
    const k=kept;clear();
    if(k){if(D!==k.D||JSON.stringify(st)!==JSON.stringify(k.st))restore(k);else save(1);scrollTo({top:k.y})}
    else if(started&&D)save(1);else{st.n=st.n||99;load()}
  }
  function boot(hop){const p=new URLSearchParams(location.hash.slice(1)),q=p.get('aq')&&unpack(p.get('aq')),t=p.get('ask')||'',s=(p.get('sort')||'').match(/^(\d)~(-?1)~(.+)$/);if(!q&&!t){if(hop){run++;box.classList.remove('busy');clear()}return false}
    compare(false);go({text:t,query:q,keep:p.has('a'),hop,sort:s&&{i:+s[1],dir:+s[2],name:s[3]}});return true}

  // Tables sort by any column: tap a header, tap again to turn it round. Rows named All, Career or Total stay at the bottom, dashes always come last.
  const MON='Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' '),DAY=['Mondays','Tuesdays','Wednesdays','Thursdays','Fridays','Saturdays','Sundays'];
  const worth=v=>{
    const x=String(v??'').trim().replace(/−/g,'-');let m;
    if(!x||x==='–')return null;
    if(m=x.match(/^([WL]) (\d+)–(\d+)/))return m[2]-m[3];
    if(m=x.match(/^(\d+)–(\d+)$/))return m[1]/((+m[1]+ +m[2])||1)+m[1]/1e6; // a record: share won, then wins
    if(m=x.match(/^(\d+)'(\d+)"/))return m[1]*12+ +m[2];
    if(m=x.match(/^([A-Z][a-z]{2}) (?:(\d+), )?(\d{4})\b/))if(MON.includes(m[1]))return Date.UTC(m[3],MON.indexOf(m[1]),m[2]||1);
    if(m=x.match(/^(\d{4})-\d\d\b/))return +m[1];
    if(m=x.match(/^(\d+)-(\d+)$/))return +m[1]+m[2]/1000; // made-taken
    if((m=DAY.findIndex(d=>d===x||d===x+'s'))>=0)return m;
    if(/^[+-]?[\d,]*\.?\d/.test(x))return parseFloat(x.replace(/,/g,''));
    return x.toLowerCase();
  };
  const END=/^(All|Career|Total)$/,PAGE=100;
  const place=t=>!t.cols[0]&&['Player','Team'].includes(t.cols[1]); // the place number shares the first column with the name
  const words=(t,c)=>c<(place(t)?2:1)||['Player','Date','Game','Team','Season','Opponent','Month','From','To','When','College','Country','Result','Day'].includes(t.cols[c]);
  const sorts=t=>t.rows.filter(r=>!END.test(r[0])).length>2&&(place(t)||!!t.cols[0]);
  const cell=(t,c)=>[words(t,c)?'l':'',t.cols[c]==='When'?'when':'',(t.by>=0?t.by===c:(t.hl||[]).includes(c))?'k':''].filter(Boolean).join(' ');
  function body(t){
    const at=place(t)?1:0,order=t.order||t.rows.map((_,i)=>i);
    return order.slice(0,t.n).map((j,k)=>{const r=t.rows[j];return`<tr${t.mark===j?' class="me"':END.test(r[0])?' class="sum"':''}>${r.map((v,c)=>c<at?'':`<td class="${cell(t,c)}${t.best&&t.best[j]===c?' k':''}">${at&&c===1?`<span class="no">${t.order?k+1:e(r[0])}</span>`:''}${!c&&!t.cols[0]&&about(v)?`<span tabindex="0"${stat(v)}>${e(v)}</span>`:e(v)}</td>`).join('')}</tr>`}).join('');
  }
  const rest=(t,i)=>{const left=t.rows.length-t.n;return left>0?`<button type="button" class="btn bare" data-more="${i}">Show ${left>PAGE?`${PAGE} more of ${t.rows.length.toLocaleString('en-US')}`:`all ${t.rows.length}`}${icon('chevron-down')}</button>`:''};
  const sorted=t=>{const c=t.cols[t.by];return c?`Sorted by ${e((about(c)||[c])[0]).replace(/^[A-Z](?=[a-z])/,x=>x.toLowerCase())}`:''};
  function table(t,i){
    const n=t.shown||25,at=place(t)?1:0,by=sorts(t),h=at&&by&&t.mark==null?(t.hl||[])[0]:-1,z=h>0?[worth(t.rows[0][h]),worth(t.rows[t.rows.length-1][h])]:[];
    if(z.length&&z[0]!==null&&z[0]!==z[1]){t.by=h;t.dir=z[0]>z[1]?-1:1}else t.by=-1; // it comes ranked by this one
    t.n=t.rows.length>n+3?n:t.rows.length;t.order=null;
    const w=now.sort,c=w&&w.i===i&&by?t.cols.indexOf(w.name,at):-1;if(c>=0)order(t,c,w.dir);
    const head=(c,j)=>{const on=t.by===j;return`<th scope="col" class="${cell(t,j)}"${on?` aria-sort="${t.dir>0?'ascending':'descending'}"`:''}${by&&c||!stat(c)?'':' tabindex="0"'+stat(c)}>${by&&c?`<button type="button" data-sort="${j}"${stat(c)}>${e(c)}${about(c)&&about(c)[0]!==c?`<span class="vh">, ${e(about(c)[0])}</span>`:''}${icon('arrow-down')}</button>`:e(c)}</th>`};
    return `<section class="tb" data-t="${i}">${t.title?`<h2>${e(t.title)}${t.rows.length>9?` <span class="n">${t.rows.length.toLocaleString('en-US')}</span>`:''}${by?` <small class="by">${sorted(t)}</small>`:''}</h2>`:''}<div class="scroll"><div class="wrap${t.rows.length>999?' many':''}" tabindex="0" role="region" aria-label="${e(t.title||'Table')}"><table class="tbl${at?' ranked':''}"><thead><tr>${t.cols.map((c,j)=>j<at?'':head(c,j)).join('')}</tr></thead><tbody>${body(t)}</tbody></table></div></div><div class="ft">${rest(t,i)}</div></section>`;
  }
  function order(t,c,dir){
    const v=t.rows.map(r=>worth(r[c])),text=v.some(x=>typeof x==='string');
    t.dir=dir||(t.by===c?-t.dir:text?1:-1);t.by=c;
    const end=j=>END.test(t.rows[j][0])?1:0,one=x=>text?String(x):x;
    t.order=t.rows.map((_,i)=>i).sort((a,z)=>end(a)-end(z)||(v[a]===null)-(v[z]===null)||(v[a]===null?0:(one(v[a])<one(v[z])?-1:one(v[a])>one(v[z])?1:0)*t.dir)||a-z);
  }
  function sort(t,c,b,i){
    order(t,c);now.sort={i,name:t.cols[c],dir:t.dir};alone()?hash():save();
    b.closest('tr').querySelectorAll('th').forEach(h=>h.removeAttribute('aria-sort'));b.closest('th').setAttribute('aria-sort',t.dir>0?'ascending':'descending');
  }
  // Only the rows change, and a screen reader hears the new order from aria-sort, not the whole table again.
  function redraw(t,i,box){out.setAttribute('aria-live','off');box.querySelector('tbody').innerHTML=body(t);box.querySelector('.ft').innerHTML=rest(t,i);const by=box.querySelector('.by');if(by)by.innerHTML=sorted(t);ui.tables();setTimeout(()=>out.setAttribute('aria-live','polite'),300)}
  const SKELETON='<div class="sk"><p class="state" role="status">Working it out…</p><i class="big"></i><i class="big s"></i><div class="bar"><i></i><i></i><i></i></div>'+'<i class="tr"></i>'.repeat(9)+'</div>';
  /* What each condition is about, and why a guess was made. A condition that explains itself has no name. */
  const FIELD={kind:'Show',player:'Player',metric:'Stat',shot:'Shot',cond:'Games with',having:'Only if',career:'When',seasons:'When',nth:'When',dates:'When',first:'When',last:'When',age:'Age',bare:'When',scope:'When',rookie:'When',year:'When',calendar_year:'When',from_year:'When',to_year:'When',month:'Month',date:'Date',since:'When',until:'When',ty:'Season type',basis:'Rate',low:'Order',order:'Order',by:'Split',split:'Split',group:'Group',per:'Per',team:'Team',opp:'Opponent',rival:'Opponent',club:'Club',sport:'League',league:'League',role:'Role',position:'Position',posn:'Position',hand:'Shoots',conf:'Conference',side:'Conference',dow:'Day',num:'Number',college:'College',country:'Country',ht:'Height',wt:'Weight',tip:'Tip-off',home:'Where',win:'Result',start:'Role',award:'Award'};
  const why=c=>!c.guess?'':c.k==='ty'?'You didn’t say which part of the season, so this is my guess.':FIELD[c.k]==='When'?'You didn’t say when, so this is my guess.':c.k==='sport'?'More than one player has that name, so this is my guess.':'You didn’t say, so this is my guess.';
  function chip(c,i){
    const can=c.o.length||c.num||c.find||c.text,f=FIELD[c.k],in_=`${f?`<span class="f">${f}</span>`:''}<span class="v">${e(c.t)}</span>`;
    if(c.k==='add')return `<button type="button" class="btn bare add" data-c="${i}" data-set="c${i}"${tip(c.t,'Narrow the answer, or split it another way.')}>${icon('plus')}${e(c.t)}</button>`;
    const said=tip(f?`${f}: ${c.t}`:c.t,why(c)||(can?'Click to change it.':'This part can’t be changed here. Ask again instead.'));
    return `<span class="fc${c.guess?' guess':''}">${can?`<button type="button" data-c="${i}" data-set="c${i}" aria-haspopup="dialog"${said}>${in_}${c.guess?'<span class="vh">, my guess</span>':''}</button>`:`<span${said}>${in_}</span>`}${c.rm?`<button type="button" class="off" data-off="${i}" aria-label="Remove ${e(c.t)}"${tip('Remove')}>${icon('x')}</button>`:''}</span>`;
  }
  const others=r=>(r.suggestions||[]).length?`<div class="sug">${r.suggestions.map((s,i)=>`<button type="button" class="btn" data-s="${i}">${icon(s.pick?'user-round':'search')}${e(s.t)}</button>`).join('')}</div>`:'';
  const credit=r=>r.source?`Data: ${e(r.source)}.`:`Games through ${e(new Date(r.asof+'T12:00').toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric'}))}. Data: ESPN via <a href="https://github.com/sportsdataverse/sportsdataverse-data" target="_blank" rel="noopener">sportsdataverse</a> (CC BY 4.0), Basketball-Reference and a public-domain <a href="https://www.kaggle.com/datasets/eoinamoore/historical-nba-data-and-player-box-scores" target="_blank" rel="noopener">box score archive</a>.`;
  function show(r){
    if(!r.ok){
      out.innerHTML=`<div class="empty">${(r.text||'').length>34?`<p class="mut asked">${e(r.text)}</p>`:''}<p class="ans">${e(r.sentence)}</p><p class="mut">You could ask</p>${others(r)||`<div class="sug">${TRY.slice(0,3).map(t=>`<button type="button" class="btn" data-try>${icon('search')}${e(t)}</button>`).join('')}</div>`}<div class="act">${r.retry?'<button type="button" class="btn pri" data-retry>Try again</button>':''}</div></div>`;
    }else{
      const fixed=r.fixed||[],read=f=>f.startsWith('Read as: ');
      out.innerHTML=`${fixed.filter(f=>!read(f)).map(f=>`<p class="fixed">${e(f)}</p>`).join('')}<p class="ans">${e(r.sentence)}</p>${others(r)}
      ${r.chips.length&&!r.open?`<div class="bar" role="group" aria-label="How I read that">${r.chips.map(chip).join('')}</div>`:''}
      ${r.tables.map((t,i)=>r.open&&t.cols.length===3&&!t.cols[0]?'':table(t,i)).join('')}
      <footer class="notes">${[...(r.chips.length?[]:fixed.filter(read)),...r.notes].map(n=>`<p>${e(n)}</p>`).join('')}${r.open?'':`<p>${credit(r)}</p>`}</footer>`;
    }
    ui.tables();
  }
  out.onclick=x=>{
    const b=x.target.closest('button');if(!b||!now)return;const d=b.dataset,r=now.r;
    const tb=b.closest('.tb'),ti=tb&&+tb.dataset.t;
    if('sort'in d){sort(r.tables[ti],+d.sort,b,ti);redraw(r.tables[ti],ti,tb)}
    else if('more'in d){const t=r.tables[ti];t.n=t.rows.length-t.n>PAGE?t.n+PAGE:t.rows.length;redraw(t,ti,tb);tb.querySelector('.wrap').focus({preventScroll:true})}
    else if('retry'in d)go(r.retry);
    else if('try'in d)send(b.textContent);
    else if('s'in d){const s=r.suggestions[d.s];go(s.q?{text:'',query:s.q}:s.pick?{text:s.ask,prev:now.prev,picks:{[s.pick.said]:s.pick.pid}}:{text:s.ask})}
    else if('off'in d)go({text:'',query:r.chips[d.off].rm,sort:now.sort,from:r.chips[d.off]});
    else if('c'in d)edit(r.chips[d.c],b);
  };
  // What the comparison's own settings don't have.
  const SET=['player','seasons','career','nth','first','last','ty','basis','garb','inj'];
  const add=()=>now&&now.r.ok&&now.r.open?now.r.chips.map((c,i)=>SET.includes(c.k)?'':chip(c,i)).join(''):'';
  function edit(c,b){
    const use=query=>go({text:'',query,sort:now.sort,from:c}),f=FIELD[c.k],split=t=>/^(By|Split by) /.test(t);
    const put=(n,v)=>{const q=structuredClone(n.q),p=n.path||[n.k];p.slice(0,-1).reduce((o,k)=>o[k],q)[p.at(-1)]=v;return q};
    const items=c.k==='add'?[...c.o.filter(o=>!split(o.t)).map(o=>({...o,h:'Only count'})),...c.o.filter(o=>split(o.t)).map(o=>({...o,h:'Split the answer'}))]:c.o;
    ui.menu(b,{title:c.k==='add'||!f?c.t:f,why:why(c),items:items.map(o=>({t:o.t.replace(/^[a-z]/,x=>x.toUpperCase()),h:o.h,run:()=>use(o.q)})),
      num:c.num&&{v:c.num.v,label:`How many ${c.num.unit||'games'}`,unit:c.num.unit,set:v=>use(put(c.num,v))},
      text:c.text&&{v:c.text.v,label:`${c.text.name}, several with commas`,set:v=>{const l=v.split(',').map(z=>z.trim()).filter(Boolean);if(l.length)use({...c.text.q,[c.text.k]:l})}},
      find:c.find&&(async v=>(await(await fetch('/api/ask/players?q='+encodeURIComponent(v))).json()).map(h=>({t:h.name,sub:h.years,run:()=>use({...c.find.q,players:c.find.q.players.map((p,j)=>j===c.find.i?h.id:p)})})))});
  }
  return{off:b=>go({text:'',query:now.r.chips[b.dataset.off].rm,sort:now.sort}),sport:()=>now?now.r.query?.sport||'nba':here(),link,sync,boot,go,alone,add,credit:()=>now&&now.r.open?`<p>${credit(now.r)}</p>`:'',edit:b=>edit(now.r.chips[b.dataset.c],b)};
})();
