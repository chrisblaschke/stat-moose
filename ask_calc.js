// Runs the comparison page's own static/app.js under node, so answers and the page share one set of formulas.
// stdin: {basis, lg, groups:[{rows:[game rows as the page gets them], cut, sums:[{s,p,sec,n,w,flags,m:what the plays miss with him on and off the floor}]}]}   stdout: [{raw:{}, text:{}}]
'use strict';
const fs=require('fs'),path=require('path'),vm=require('vm');
// The page touches the DOM as it loads; this stand-in accepts anything and does nothing.
const nil=new Proxy(function(){},{get:(t,k)=>k===Symbol.toPrimitive?()=>'':k===Symbol.iterator?function*(){}:nil,set:()=>true,apply:()=>nil,construct:()=>nil});
const box={document:nil,location:{hash:'',search:''},history:nil,addEventListener(){},setTimeout(){},clearTimeout(){},setInterval(){},clearInterval(){},fetch:()=>new Promise(()=>{}),URLSearchParams,console,localStorage:nil,navigator:nil,matchMedia:()=>nil};
box.window=box;box.globalThis=box;box.self=box;
const page=['old.js','app.js'].map(f=>fs.readFileSync(path.join(__dirname,'static',f),'utf8')).join('\n'),src=page.slice(0,page.lastIndexOf('\nif(window.DATA)')); // everything but the last line, which starts the page
const api=vm.runInNewContext(src+';({vec,sum,metrics,cats,ut,NM,L,F1,P1,set(d,b){D=d;st.basis=b;cache.clear()}})',box,{filename:'app.js'});
const q=JSON.parse(fs.readFileSync(0,'utf8')),z=n=>Array(n).fill(0);
api.set({lg:q.lg},q.basis);
const seg=(p,sec)=>({p,sec,tsec:0,on:[z(14),z(14),z(2)],off:[z(14),z(14),z(2)],z:z(4),zm:z(4),a:z(3),m:z(4),c:z(9),sh:[]});
let id=0;
// Many box scores already added up: one pretend game with those totals, then the per-game counts put back.
const lump=x=>{const v=api.vec({id:'s'+id++,tm:'',s:x.s,sc:[0,0],bpm:[0,0],seg:x.seg||[seg(x.p,x.sec),seg(z(14),0)]},x.cut||0);
  v[101]=x.n;v[102]=x.w;v[122]=x.p20;v[123]=x.p30;v[124]=x.p40;v[125]=x.dd;v[126]=x.td;if(x.bpm!==undefined)v[100]=x.bpm;if(x.m)[v[136],v[137]]=x.m;return v};
const fmt={},lab={};for(const[,l]of api.cats(api.ut()))for(const[k,t,sub,f,low]of l){fmt[k]=f;lab[k]=[t,sub,low?1:0]}
const{F1,P1}=api;
Object.assign(fmt,{min:F1,usg:P1,tpar:P1,self:P1,step:F1,dunk:F1,rimr:P1});
const out=q.groups.map(g=>{const vs=g.sums?g.sums.map(lump):g.rows.map(r=>api.vec(r,g.cut||0)),v=api.sum(vs),m=api.metrics(v,q.basis),raw={},text={};
  m.max=g.max!==undefined?g.max:Math.max(...vs.map(x=>x[13]));
  for(const k in m){raw[k]=Number.isFinite(m[k])?m[k]:null;text[k]=Number.isFinite(m[k])?(fmt[k]||F1)(m[k]):null}
  return {raw,text,p:Array.from(v.slice(0,14)),sec:v[14],poss:(v[44]+v[45])/2}});
process.stdout.write(JSON.stringify({out,lab}));
