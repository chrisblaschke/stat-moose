'use strict';
// The pieces every part of the page shares: tooltips, menus, lists you can walk with the arrow keys, and wide tables.
// tip('Title','Sentence','Key') and stat('OREB') return attributes; everything else here is behaviour.
const attr=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const tip=(title,body,key)=>` data-tip="${attr(title)}"${body?` data-body="${attr(body)}"`:''}${key?` data-key="${attr(key)}"`:''}`;
const RATE=/ (per game|per 36 minutes|per 100 possessions)$/;
const about=label=>{const s=asking.sport();return tipFor(label,s)||tipFor(label.replace(RATE,''),s)||null}; // some words differ by sport
const stat=label=>about(label)?` data-stat="${attr(label)}"`:'';

const ui=(()=>{
  const make=(tag,id,cls)=>{const e=document.createElement(tag);e.id=id;e.className=cls||'';document.body.append(e);return e};
  const phone=()=>matchMedia('(max-width:640px)').matches;
  const HAS='[data-tip],[data-stat]',ACTS='button,a,input,select,label,summary,[role=option]';

  /* ---------- tooltips ---------- */
  const bubble=make('div','tip');bubble.setAttribute('role','tooltip');if(bubble.showPopover)bubble.popover='manual';
  let on=null,wait=0,left=0,finger=false,held=false,last='';
  function words(t){
    if(t.dataset.tip)return[t.dataset.tip,t.dataset.body,t.dataset.key];
    const[a,b]=about(t.dataset.stat)||[],small=t.querySelector('.sub');
    return[a,b,'',small&&!small.offsetParent&&small.textContent];
  }
  function show(t,said){
    clearTimeout(wait);hide();const[title,body,key,more]=said||words(t);if(!title||!t.isConnected)return;
    bubble.innerHTML=`<b>${attr(title)}${key?`<kbd>${attr(key)}</kbd>`:''}</b>${body?`<span>${attr(body)}</span>`:''}${more?`<span>${attr(more)}</span>`:''}`;
    bubble.showPopover?bubble.showPopover():bubble.classList.add('on');
    on=t;spot();t.setAttribute('aria-describedby','tip');
  }
  function spot(){
    const t=on,r=t.getBoundingClientRect(),w=bubble.offsetWidth,h=bubble.offsetHeight,up=r.top-h-6;
    bubble.style.left=Math.max(8,Math.min(innerWidth-w-8,r.left+r.width/2-w/2))+'px';
    bubble.style.top=Math.max(8,up<8||t.closest('#top')?Math.min(r.bottom+6,innerHeight-h-8):up)+'px';
  }
  function hide(){clearTimeout(wait);if(!on)return;on.removeAttribute('aria-describedby');on=null;left=performance.now();bubble.hidePopover?bubble.hidePopover():bubble.classList.remove('on')}
  const over=x=>x.target.closest?.(HAS);
  document.addEventListener('pointerover',x=>{
    if(x.pointerType==='touch'||last)return;const t=over(x);if(t===on)return clearTimeout(wait);
    const quick=on||performance.now()-left<250;hide();if(t)quick?show(t):wait=setTimeout(show,450,t);
  });
  document.addEventListener('pointermove',()=>{last=''},{passive:true});
  document.addEventListener('focusin',x=>{const t=over(x);if(t&&/^(Tab|Arrow)/.test(last))show(t)});
  document.addEventListener('focusout',hide);
  addEventListener('scroll',()=>{if(on&&on===document.activeElement&&/^(Tab|Arrow)/.test(last))spot();else hide()},{passive:true,capture:true});
  // A finger: a tap explains whatever has no other job, and holding explains everything else.
  document.addEventListener('pointerdown',x=>{finger=x.pointerType==='touch';held=false;last='';const t=over(x);if(!finger)return hide();if(on&&t!==on)hide();if(t&&t.closest(ACTS))wait=setTimeout(()=>{held=true;show(t)},480)});
  for(const k of['pointerup','pointercancel'])document.addEventListener(k,x=>{if(x.pointerType==='touch')clearTimeout(wait)});
  document.addEventListener('click',x=>{
    if(held){held=false;x.preventDefault();x.stopPropagation();return}
    if(!finger)return;const t=over(x);if(t&&!x.target.closest(ACTS))on===t?hide():show(t);
  },true);
  document.addEventListener('keydown',x=>{last=x.key;if(x.key==='Escape')hide()},true);

  // The category list is one stop for Tab; the arrow keys walk its names.
  document.addEventListener('keydown',x=>{
    const step={ArrowDown:1,ArrowUp:-1}[x.key],me=x.target;if(!step||!me.matches('.row>[tabindex],.pair span[data-stat]'))return;
    const all=[...me.closest('#cats,table').querySelectorAll('.row>[tabindex],span[data-stat]')],to=all[all.indexOf(me)+step];if(!to)return;
    x.preventDefault();me.tabIndex=-1;to.tabIndex=0;to.focus({preventScroll:true});to.scrollIntoView({block:'nearest'});show(to);
  });

  /* ---------- lists: arrow keys, Enter and the mouse all move the same highlight ---------- */
  let ids=0;
  function nav(field,list,pick){
    let at=-1;field.walk?.abort();field.walk=new AbortController();list.id=list.id||'list'+ ++ids;field.setAttribute('aria-controls',list.id);
    const all=()=>[...list.querySelectorAll('[role=option]')];
    const mark=(i,see)=>{const l=all();at=l.length?(i+l.length)%l.length:-1;l.forEach((o,j)=>{o.id=o.id||'opt'+ ++ids;o.setAttribute('aria-selected',j===at)});if(l[at]){field.setAttribute('aria-activedescendant',l[at].id);if(see)l[at].scrollIntoView({block:'nearest'})}};
    const none=()=>{at=-1;field.removeAttribute('aria-activedescendant');all().forEach(o=>o.setAttribute('aria-selected',false))};
    list.onmousemove=x=>{const o=x.target.closest('[role=option]');if(o&&o.getAttribute('aria-selected')!=='true')mark(all().indexOf(o))};
    list.onmousedown=x=>x.preventDefault(); // the field keeps the focus
    list.onclick=x=>{const o=x.target.closest('[role=option]');if(o)pick(all().indexOf(o))};
    field.addEventListener('keydown',x=>{
      const n=all().length;if(!n||list.hidden||x.isComposing)return;
      if(x.key==='ArrowDown')mark(at+1,1);else if(x.key==='ArrowUp')mark(at<0?-1:at-1,1);
      else if(field.tagName!=='INPUT'&&x.key==='Home')mark(0,1);else if(field.tagName!=='INPUT'&&x.key==='End')mark(-1,1);
      else if((x.key==='Enter'||x.key===' '&&field.tagName!=='INPUT')&&at>=0)pick(at);else return;
      x.preventDefault();
    },{signal:field.walk.signal});
    return{mark,none};
  }

  /* ---------- popovers: beside the button on a computer, a sheet from the bottom on a phone ---------- */
  const dlg=make('dialog','pop');let from=null,key='';
  const anchor=()=>from&&from.isConnected?from:key&&document.querySelector(`[data-set="${CSS.escape(key)}"]`);
  function place(){
    const s=dlg.style;s.cssText='';if(!dlg.open)return;
    if(phone()){const v=visualViewport;if(v)s.bottom=Math.max(0,innerHeight-v.height-v.offsetTop)+'px';return} // above the keyboard
    const a=anchor();if(!a)return;const r=a.getBoundingClientRect(),w=dlg.offsetWidth,h=dlg.offsetHeight,down=innerHeight-r.bottom-12,up=r.top-12;
    s.left=Math.max(8,Math.min(innerWidth-w-8,r.left))+'px';
    if(h<=down||down>=up){s.top=r.bottom+4+'px';s.maxHeight=down+'px'}else{s.bottom=innerHeight-r.top+4+'px';s.top='auto';s.maxHeight=up+'px'}
  }
  function pop(a,title,body){
    hide();from=a;key=a.dataset.set||'';a.setAttribute('aria-expanded','true');dlg.setAttribute('aria-label',title);
    dlg.innerHTML=`<header><h2 tabindex="-1">${attr(title)}</h2><button type="button" class="ib" data-x aria-label="Close">${icon('x')}</button></header>${body}`;
    dlg.showModal();place();return dlg;
  }
  dlg.onclick=x=>{if(x.target===dlg){const r=dlg.getBoundingClientRect();if(x.clientX<r.left||x.clientX>r.right||x.clientY<r.top||x.clientY>r.bottom)dlg.close()}else if(x.target.closest('[data-x]'))dlg.close()};
  dlg.onclose=()=>{const a=anchor();if(a){a.removeAttribute('aria-expanded');const f=document.activeElement;if(!f||f===document.body||dlg.contains(f))a.focus({preventScroll:true})}};
  addEventListener('resize',place);window.visualViewport?.addEventListener('resize',place);

  const option=o=>`<li role="option" aria-selected="false">${o.html||`<span>${attr(o.t)}${o.sub?`<small>${attr(o.sub)}</small>`:''}</span>`}${o.on?`${icon('check')}<span class="vh">, chosen</span>`:''}</li>`;
  // items: {t, sub, on, run, h: the heading they come under}. num and text add a field with a Set button; find looks people up as you type.
  function menu(a,{title,why,items,num,text,find}){
    const sift=!find&&items.length>9,f=num||text;let shown=items,late,turn=0;
    pop(a,title,`${why?`<p class="why">${attr(why)}</p>`:''}${f?`<form><input ${num?`type="number" inputmode="numeric" min="${num.min||1}" max="${num.max||2000}"`:'type="text" autocomplete="off"'} value="${attr(f.v)}" aria-label="${attr(f.label)}">${num?`<span class="mut">${attr(num.unit||'games')}</span>`:''}<button class="btn pri">Set</button></form>`:''}${sift||find?`<input type="search" autocomplete="off" autocapitalize="off" spellcheck="false" role="combobox" aria-expanded="true" placeholder="${find?'Someone else':'Find'}" aria-label="${find?'Search for another player':'Find an option'}">`:''}<ul role="listbox" tabindex="0" aria-label="${attr(title)}"></ul>`);
    const form=dlg.querySelector('form'),search=dlg.querySelector('input[type=search]'),list=dlg.querySelector('ul');
    const draw=(l,empty)=>{shown=l;list.innerHTML=l.map((o,i)=>(o.h&&o.h!==l[i-1]?.h?`<li class="ph" role="presentation">${o.h}</li>`:'')+option(o)).join('')||(empty?`<li class="none">${empty}</li>`:'');list.hidden=!list.innerHTML;walk.none();place()};
    const walk=nav(search||list,list,i=>{dlg.close();shown[i].run()});draw(items);
    if(form)form.onsubmit=x=>{x.preventDefault();const v=form.firstChild.value.trim();if(num?Math.round(+v)>0:v){dlg.close();f.set(num?Math.round(+v):v)}};
    if(search)search.oninput=()=>{const v=search.value.trim(),me=++turn;clearTimeout(late);walk.none();
      if(!find)return draw(items.filter(o=>o.t.toLowerCase().includes(v.toLowerCase())),'Nothing matches'),v&&shown.length&&walk.mark(0);
      if(v.length<2)return draw(items);
      late=setTimeout(async()=>{try{const l=await find(v);if(me===turn){draw(l,'No one by that name');if(l.length)walk.mark(0)}}catch{if(me===turn)draw([],'Search isn’t working right now')}},180)};
    const first=phone()?dlg.querySelector('h2'):form?form.firstChild:search||list;first.focus({preventScroll:true});if(form&&!phone())form.firstChild.select();
    if(first===list)walk.mark(Math.max(0,items.findIndex(o=>o.on)));
  }

  /* ---------- wide tables: shade the edge that hides columns, and keep the header in sight ---------- */
  const float=make('div','float');float.hidden=true;float.setAttribute('aria-hidden','true');let host=null,due=0;
  const edges=w=>{const p=w.parentNode;p.classList.toggle('wide',w.scrollWidth>p.clientWidth+1);p.classList.toggle('less',w.scrollLeft>1);p.classList.toggle('more',w.scrollWidth-w.clientWidth-w.scrollLeft>1);if(w===host)float.scrollLeft=w.scrollLeft};
  function settle(){
    due=0;const line=document.getElementById('top')?.offsetHeight||0;let hit=null;
    if(line)for(const w of document.querySelectorAll('.wrap')){const r=w.getBoundingClientRect();if(r.width&&r.top<line&&r.bottom>line+90)hit=w}
    if(!hit){host=null;float.hidden=true;return}
    if(host!==hit){host=hit;const t=hit.querySelector('table'),c=t.cloneNode(false),h=t.tHead.cloneNode(true),was=t.tHead.rows[0].cells;c.append(h);c.style.width=t.offsetWidth+'px';
      [...h.rows[0].cells].forEach((x,i)=>{x.style.width=x.style.minWidth=x.style.maxWidth=was[i].getBoundingClientRect().width+'px'});h.querySelectorAll('button').forEach(b=>b.tabIndex=-1);
      float.className=hit.className;float.replaceChildren(c)}
    const r=hit.getBoundingClientRect();float.style.cssText=`left:${r.left}px;width:${r.width}px;top:${line}px`;float.hidden=false;edges(hit);
  }
  const soon=()=>{due=due||requestAnimationFrame(settle)};
  addEventListener('scroll',soon,{passive:true});
  const tables=()=>{host=null;document.querySelectorAll('.wrap').forEach(w=>{edges(w);w.onscroll=()=>edges(w)});soon()};
  addEventListener('resize',tables);document.fonts?.ready.then(tables);
  // A tap on the floating header is a tap on the real one.
  float.onclick=x=>{const b=x.target.closest('[data-sort]');if(b)host?.querySelector(`thead [data-sort="${b.dataset.sort}"]`)?.click()};

  function copy(b){
    const done=()=>{const was=b.innerHTML;b.innerHTML=icon('check')+'<span>Copied</span>';show(b,['Link copied']);setTimeout(()=>{b.innerHTML=was;hide()},1600)};
    navigator.clipboard?navigator.clipboard.writeText(location.href).then(done,()=>prompt('Copy this link',location.href)):prompt('Copy this link',location.href);
  }
  return{pop,menu,nav,tables,copy,phone,option,busy:()=>!!document.querySelector('dialog[open]')};
})();
