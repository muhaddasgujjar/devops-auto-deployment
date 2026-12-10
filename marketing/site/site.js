const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const reduce=matchMedia('(prefers-reduced-motion: reduce)').matches;

/* features grid content */
const feats=[["box","Zero-config builds","Language detection and generated, non-root images. Bring a Dockerfile if you have one."],["shield","Vulnerability gate","Images are scanned before rollout. Critical findings block the release."],["pulse","Release checks","Every new version is tested through its public address against your error and latency limits."],["undo","Automatic rollback","The previous version is restored exactly when a release fails its checks."],["globe","Public addresses","Each project gets a routed address, checked after every change."],["key","Sign in your way","Password, Google or GitHub accounts, with owner, developer and viewer roles."],["lock","Resource limits","Default CPU and memory limits per project, editable with full change history."],["list","Audit trail","Who changed what on each project, with before and after values."],["spark","Plain-language summaries","\"What went wrong\" explained in sentences, not stack traces."]];
$('#featCards').innerHTML=feats.map((f,i)=>`<article class="card tilt rv d${i%3+1}"><div class="ico"><svg><use href="#${f[0]}"/></svg></div><h3>${f[1]}</h3><p>${f[2]}</p></article>`).join('');

/* marquee */
/* only what the lab builds by itself today; other languages bring their own Dockerfile */
const stacks=["Python","Node.js","Static sites","Any Dockerfile","Kubernetes","Trivy","Traefik","GitHub"];
$('#marq').innerHTML=[...stacks,...stacks].map(s=>`<span><svg><use href="#box"/></svg>${s}</span>`).join('');
$('#chips').innerHTML=["Python","Node.js","Static","Dockerfile"].map(s=>`<span class="chip"><span class="d"></span>${s}</span>`).join('');
$$('#chips .chip').forEach((c,i)=>c.style.transitionDelay=i*.08+'s');

/* router: #/page or #/page/section; old names keep working */
const alias={company:'about'},anchors={quiz:'quizSec',calc:'calcSec',glossary:'glossary',faq:'faq'};
function route(){
  const parts=(location.hash.replace('#/','')||'home').split('/'),r=alias[parts[0]]||parts[0];
  const name=$(`[data-page="${r}"]`)?r:'notfound';
  $$('.page').forEach(p=>p.classList.toggle('on',p.dataset.page===name));
  $$('.nav-links a').forEach(a=>a.classList.toggle('active',a.dataset.r===name));
  scrollTo({top:0,behavior:'instant'});
  requestAnimationFrame(observe);
  const target=anchors[parts[1]];
  if(target)setTimeout(()=>document.getElementById(target)?.scrollIntoView({behavior:reduce?'auto':'smooth'}),300);
  document.dispatchEvent(new CustomEvent('page',{detail:name}));
}
addEventListener('hashchange',route);

/* reveal on scroll */
const io=new IntersectionObserver(es=>es.forEach(e=>{if(e.isIntersecting){e.target.classList.add('in');io.unobserve(e.target);if(e.target.id==='stats')count();}}),{threshold:.15});
function observe(){$$('.page.on .rv, .page.on .viz, .page.on #stats').forEach(el=>{if(!el.classList.contains('in'))io.observe(el)});bindTilt();}

/* card tilt + spotlight */
function bindTilt(){$$('.card,.panel.tilt').forEach(c=>{if(c._t)return;c._t=1;
  c.addEventListener('pointermove',e=>{const r=c.getBoundingClientRect(),x=(e.clientX-r.left)/r.width,y=(e.clientY-r.top)/r.height;
    c.style.setProperty('--mx',x*100+'%');c.style.setProperty('--my',y*100+'%');
    if(!reduce&&c.classList.contains('tilt'))c.style.transform=`perspective(900px) rotateX(${(.5-y)*6}deg) rotateY(${(x-.5)*8}deg) translateY(-4px)`;});
  c.addEventListener('pointerleave',()=>c.style.transform='');});}

/* nav shadow + cursor glow */
addEventListener('scroll',()=>$('#nav').classList.toggle('scrolled',scrollY>10),{passive:true});
addEventListener('pointermove',e=>{const g=$('#glow');g.style.left=e.clientX+'px';g.style.top=e.clientY+'px';},{passive:true});

/* hero word swap */
const words=['build','scan','deploy','verify','prove'];let wi=0;
setInterval(()=>{wi=(wi+1)%words.length;$('#swap').innerHTML=`<span>${words[wi]}</span>`;},2200);

/* steps progress line */
const stepsIo=new IntersectionObserver(es=>es.forEach(e=>{if(!e.isIntersecting)return;const st=$$('#steps .step');let k=0;
  const t=setInterval(()=>{if(k<st.length){st[k].classList.add('lit');$('#steps').style.setProperty('--prog',((k+1)/st.length*100)+'%');k++}else clearInterval(t)},550);stepsIo.disconnect();}),{threshold:.4});
stepsIo.observe($('#steps'));

/* counters */
function count(){$$('#stats .n').forEach(n=>{const to=+n.dataset.to,suf=n.querySelector('small')?.outerHTML||'';let s=null;
  const f=t=>{s??=t;const p=Math.min((t-s)/1400,1),v=Math.round(to*(1-Math.pow(1-p,3)));n.innerHTML=v+suf;if(p<1)requestAnimationFrame(f)};requestAnimationFrame(f);});}

/* pricing toggle */
$$('#billing button').forEach((b,i)=>b.addEventListener('click',()=>{$$('#billing button').forEach(x=>x.classList.toggle('on',x===b));
  const k=$('#billing .knob');k.style.width=b.offsetWidth+'px';k.style.transform=`translateX(${b.offsetLeft-4}px)`;
  $$('.amt[data-m]').forEach(a=>{const v=a.dataset[b.dataset.b];a.style.opacity=0;setTimeout(()=>{a.innerHTML=`$${v}<small> / month</small>`;a.style.opacity=1},180)});}));
requestAnimationFrame(()=>{const b=$('#billing button'),k=$('#billing .knob');k.style.width=b.offsetWidth+'px';});
$$('.amt').forEach(a=>a.style.transition='opacity .18s');

route();


/* ---------- connection to the lab ---------- */
const meta=n=>(document.querySelector(`meta[name="${n}"]`)?.content||'').trim();
const portal=(meta('lab-portal')||'/').replace(/\/*$/,'/');
$$('[data-lab="signin"]').forEach(a=>a.href=portal);
$$('[data-lab="console"]').forEach(a=>a.href=portal+'#/projects');

/* live status from the lab's liveness endpoint, which needs no key */
(async()=>{const s=$('#labStatus');if(!s)return;
  const show=(ok,text)=>{s.classList.remove('checking');s.classList.toggle('down',!ok);s.lastChild.textContent=text;};
  try{const ctrl=new AbortController();setTimeout(()=>ctrl.abort(),5000);
    const r=await fetch(portal+'health/live',{cache:'no-store',signal:ctrl.signal,credentials:'omit'});
    const body=r.ok?await r.json():null;show(!!body?.alive,body?.alive?'Lab online':'Lab not responding');
  }catch{show(false,'Lab status unavailable');}})();

/* contact: goes to the operator by email when one is configured; otherwise the visitor is pointed at sign-up */
$('#accessForm')?.addEventListener('submit',e=>{e.preventDefault();
  const note=$('#formNote'),contact=meta('lab-contact'),v=id=>$('#'+id).value.trim();
  note.replaceChildren();
  if(contact){
    const body=`Name: ${v('n')}\nEmail: ${v('e')}\nTopic: ${v('t')}\nTeam size: ${v('s')}\n\n${v('m')}`;
    location.href=`mailto:${encodeURIComponent(contact)}?subject=${encodeURIComponent('Release Lab: '+v('t'))}&body=${encodeURIComponent(body)}`;
    note.append('Your email app should open with the message ready to send.');
  }else{
    const a=document.createElement('a');a.href=portal;a.textContent='create an account';
    note.append('Messages are not being received here yet. The quickest way to start is to ',a,' and deploy. It takes about a minute.');
  }
  note.hidden=false;});


/* =====================================================================
   v2: floating shapes, scroll progress, new pages and interactive tools
   ===================================================================== */
const el=(tag,cls,html)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(html!==undefined)e.innerHTML=html;return e;};
const icon=n=>`<svg><use href="#${n}"/></svg>`;
const sleep=ms=>new Promise(r=>setTimeout(r,reduce?Math.min(ms,60):ms));
if(reduce)$$('svg').forEach(s=>s.pauseAnimations?.());

/* floating icon bubbles in every hero, drifting with the pointer */
const floatIcons=['git','box','shield','globe','pulse','undo','key','check','spark'];
$$('.hero,.phero').forEach((h,k)=>{const f=el('div','floaters');f.setAttribute('aria-hidden','true');
  floatIcons.forEach((n,i)=>{const kind=i%4===3?' sm':'';f.append(el('span',`fl p${i+1}${kind}`,icon(floatIcons[(i+k)%floatIcons.length])));});
  f.append(el('span','fl dotty p2'),el('span','fl ring p9'));
  h.prepend(f);});
addEventListener('pointermove',e=>{const d=document.documentElement.style;d.setProperty('--px',(e.clientX/innerWidth-.5).toFixed(3));d.setProperty('--py',(e.clientY/innerHeight-.5).toFixed(3));},{passive:true});

/* scroll progress bar and back-to-top */
const bar=el('div');bar.id='progress';document.body.append(bar);
const toTop=el('button','to-top',icon('arrow'));toTop.type='button';toTop.setAttribute('aria-label','Back to top');document.body.append(toTop);
toTop.addEventListener('click',()=>scrollTo({top:0,behavior:reduce?'auto':'smooth'}));
addEventListener('scroll',()=>{const h=document.documentElement.scrollHeight-innerHeight;bar.style.transform=`scaleX(${h>0?scrollY/h:0})`;toTop.classList.toggle('show',scrollY>700);},{passive:true});

/* ---------- services ---------- */
const services=[
  ['box','Automatic builds','We work out what your project is and package it for you.','No build files to write for Python, Node.js or static sites.'],
  ['shield','Security scanning','Every package is checked against public lists of known security holes.','Serious problems are stopped before anyone can reach them.'],
  ['globe','One-click deploys','Your app gets its own web address and starts next to the old version.','Visitors keep being served while the new version starts.'],
  ['pulse','Release checks','40 real requests test the new version through its public address.','You know it works, not just that it started.'],
  ['undo','Automatic rollback','If the check fails, the previous version is put back by itself.','A bad release costs seconds, not an evening.'],
  ['git','Deploy on every commit','Turn on auto-deploy and new commits on your branch go out by themselves.','Push your code and get on with your day.'],
  ['key','Secrets kept safe','Passwords and API keys are stored encrypted and given to your app only while it runs.','No more passwords sitting in your code.'],
  ['users','Teams and roles','Owners, developers and viewers. Sign in with a password, Google or GitHub.','Everyone gets exactly the access they need.'],
  ['bell','Live health view','The platform keeps asking each live app "are you okay?" and shows the answer.','Spot a problem before your users report it.'],
  ['list','Full history','Every build, release and setting change, with who made it.','Answer "what changed?" in seconds.']];
const svcGrid=$('#svcGrid');
if(svcGrid){svcGrid.innerHTML=services.map((s,i)=>`<article class="card tilt svc rv d${i%4+1}"><div class="ico">${icon(s[0])}</div><h3>${s[1]}</h3><p>${s[2]}</p><div class="means"><b>For you:</b> ${s[3]}</div></article>`).join('');}

const who=[
  ['Students & learners','Your first real deployment',"You've built something and want it online for your portfolio or a class. You don't want to learn servers first.",['Sign up and deploy in minutes','Plain-language explanations when something breaks','Learn what each step does with the animated guide']],
  ['Solo builders','Ship without a DevOps hire','You run a product on your own. Every hour spent on servers is an hour not spent on customers.',['Auto-deploy on every commit','A bad release fixes itself','Secrets and private repositories handled']],
  ['Agencies','Many client apps, one place','You look after several client projects and need each one live, separate and accountable.',['One project per client app, each with its own address','Give clients viewer access to see their releases','Full history of who changed what']],
  ['Small teams','Confidence for everyone','Several people push code. You want releases to be safe whoever presses the button.',['Owner, developer and viewer roles','Every release checked the same way','Audit trail and live health in one console']]];
const tabs=$('#whoTabs'),panel=$('#whoPanel');
function showWho(i){$$('#whoTabs button').forEach((b,k)=>{b.setAttribute('aria-selected',k===i);b.tabIndex=k===i?0:-1;});
  const w=who[i];panel.replaceChildren();panel.append(el('div','',`<h3>${w[1]}</h3><p>${w[2]}</p><ul>${w[3].map(x=>`<li>${icon('check')}${x}</li>`).join('')}</ul>`));
  panel.style.animation='none';void panel.offsetWidth;panel.style.animation='';}
if(tabs){who.forEach((w,i)=>{const b=el('button','',`${w[0]}<small>${w[1]}</small>`);b.type='button';b.setAttribute('role','tab');b.addEventListener('click',()=>showWho(i));
    b.addEventListener('keydown',e=>{if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();const n=(i+(e.key==='ArrowDown'?1:who.length-1))%who.length;showWho(n);tabs.children[n].focus();}});tabs.append(b);});showWho(0);}

const compareRows=[['Packaging your app','Write and maintain build files','Detected and built for you'],['Security','Remember to check libraries yourself','Scanned on every build'],['Going live','Copy files, restart, hope','New version starts beside the old one'],['Knowing it works','Click around and hope','40 real requests check it'],['When it breaks','Notice late, fix in a panic','Previous version restored automatically'],['Passwords and keys','Often end up in the code','Encrypted, out of the code'],['What changed?','Ask around','Full history with names']];
const cmp=$('#compare');
if(cmp)compareRows.forEach((r,i)=>{const row=el('div','cmp-row',`<b>${r[0]}</b><span class="no">${icon('plus')}${r[1]}</span><span class="yes">${icon('check')}${r[2]}</span>`);row.style.animationDelay=(i*.09)+'s';cmp.append(row);});

const stacks2=[['box','Python','Django, Flask, FastAPI…'],['box','Node.js','Express, Next.js, …'],['globe','Static sites','HTML, CSS, JavaScript'],['spark','Anything else','with a Dockerfile']];
const stackRow=$('#stackRow');if(stackRow)stackRow.innerHTML=stacks2.map(s=>`<div class="stack"><span class="ic">${icon(s[0])}</span><div>${s[1]}<small>${s[2]}</small></div></div>`).join('');

/* ---------- how it works: journey, story, map, glossary ---------- */
const journey=$('.journey');
if(journey){const steps=$$('#journeySteps li'),svg=journey.querySelector('svg');let start=0,timer;
  const tickJ=()=>{const t=((performance.now()-start)/1000)%9,i=Math.min(5,Math.floor(t/1.45));steps.forEach((s,k)=>s.classList.toggle('now',k===i));};
  new IntersectionObserver(es=>es.forEach(e=>{if(e.isIntersecting&&!timer){start=performance.now();try{svg.setCurrentTime(0)}catch{}if(!reduce)timer=setInterval(tickJ,250);}
    else if(!e.isIntersecting&&timer){clearInterval(timer);timer=null;}}),{threshold:.3}).observe(journey);
  steps.forEach((s,k)=>s.addEventListener('mouseenter',()=>{if(reduce){steps.forEach(x=>x.classList.remove('now'));s.classList.add('now');}}));}

const story=$('#story');
if(story){const items=$$('#storySteps li'),state=story.querySelector('.v2-state'),labels={1:'not started',2:'starting…',3:'errors!',4:'stopped'};let n=1,auto=null;
  const show=k=>{n=k;story.dataset.scene=k;items.forEach(li=>li.classList.toggle('now',+li.dataset.n===k));state.textContent=labels[k];};
  const play=()=>{stop();$('#storyPlay').textContent='Pause';auto=setInterval(()=>show(n%4+1),2800);};
  const stop=()=>{clearInterval(auto);auto=null;$('#storyPlay').textContent='Play';};
  $('#storyPlay').addEventListener('click',()=>auto?stop():(show(1),play()));
  $('#storyNext').addEventListener('click',()=>{stop();show(n%4+1);});
  items.forEach(li=>li.addEventListener('click',()=>{stop();show(+li.dataset.n);}));
  show(1);
  new IntersectionObserver(es=>es.forEach(e=>{if(e.isIntersecting&&!auto&&!reduce&&!story.dataset.touched){story.dataset.touched=1;play();}if(!e.isIntersecting)stop();}),{threshold:.4}).observe(story);}

const tips={visitors:['Visitors','The people using your app, from anywhere, on any device. They only ever see your address, never the machinery behind it.'],
  address:['Your address','Every project gets its own web address. It sends each visitor to a healthy copy of your app, and is re-tested after every release.'],
  copy:['Copies of your app','Your app runs as one or more identical copies. If one copy is busy or restarting, the others keep answering.'],
  platform:['The platform around it','Release Lab gives each app memory and CPU limits, hands it its secrets, and keeps checking that it answers.']};
const tip=$('#mapTip');
$$('.part').forEach(p=>{const showTip=()=>{const t=tips[p.dataset.tip];$$('.part').forEach(x=>x.classList.toggle('on',x===p));tip.replaceChildren(el('b','',t[0]),el('p','',t[1]));tip.classList.remove('flash');void tip.offsetWidth;tip.classList.add('flash');};
  p.addEventListener('mouseenter',showTip);p.addEventListener('focus',showTip);p.addEventListener('click',showTip);});

const glossary=[['git','Repository','Where your code lives','The folder of your project, with its full history, kept on a service like GitHub.'],
  ['box','Image','A ready-to-run box','Your app and everything it needs, packed together so it runs the same everywhere.'],
  ['shield','Vulnerability','A known weakness','A security hole someone found in a library and listed publicly. We check for these.'],
  ['globe','Deploy','Putting it online','Starting a new version of your app so people can use it at its address.'],
  ['pulse','Health check','"Are you okay?"','A quick request the platform sends your app. A good answer means it can take visitors.'],
  ['undo','Rollback','Going back a version','Putting the previous working version back when a new one misbehaves.'],
  ['key','Secret','A password your app needs','Like a database password. Stored encrypted and never written in your code.'],
  ['spark','Release check','A test with real requests','40 requests to the new version. Too many errors or too slow means it fails.']];
const flipGrid=$('#flipGrid');
if(flipGrid)glossary.forEach((g,i)=>{const b=el('button',`flip rv d${i%4+1}`,`<span class="in3d"><span class="face front">${icon(g[0])}<span><b>${g[1]}</b><br><small>${g[2]}</small></span></span><span class="face back">${g[3]}<i>Tap to flip back</i></span></span>`);
  b.type='button';b.setAttribute('aria-pressed','false');b.addEventListener('click',()=>{const on=b.classList.toggle('on');b.setAttribute('aria-pressed',on);});flipGrid.append(b);});

/* ---------- playground: deploy simulator ---------- */
const sim=$('#sim');
if(sim){let stack='python',busy=false;const score={live:0,blocked:0,saved:0};
  const meter=$('#simMeter');for(let i=0;i<40;i++)meter.append(el('i'));
  $$('#simStack button').forEach(b=>b.addEventListener('click',()=>{if(busy)return;stack=b.dataset.v;$$('#simStack button').forEach(x=>x.setAttribute('aria-checked',x===b));}));
  const kinds={python:['requirements.txt','a Python app','urllib3 1.24.1','my-api'],node:['package.json','a Node.js app','lodash 4.17.4','my-site'],static:['index.html','a static website','an old bundled jQuery 1.8','my-page']};
  const log=$('#simLog'),res=$('#simResult'),stage=k=>sim.querySelector(`.sp[data-k="${k}"]`);
  const say=(text,cls='')=>{log.append(el('div',cls,text));log.scrollTop=log.scrollHeight;};
  const set=(k,c)=>{const s=stage(k);s.className='sp '+c;};
  const finish=(kind,title,text,ic)=>{res.className='sim-result '+kind;res.replaceChildren();res.insertAdjacentHTML('beforeend',`${icon(ic)}<div><b>${title}</b><p>${text}</p></div>`);res.hidden=false;
    $('#scLive').textContent=score.live;$('#scBlocked').textContent=score.blocked;$('#scSaved').textContent=score.saved;};
  $('#simGo').addEventListener('click',async()=>{if(busy)return;busy=true;const go=$('#simGo');go.disabled=true;
    const bug=$('#simBug').checked,vuln=$('#simVuln').checked,slow=$('#simSlow').checked,[file,what,lib,name]=kinds[stack];
    log.replaceChildren();res.hidden=true;$$('.sp').forEach(s=>s.className='sp');meter.querySelectorAll('i').forEach(i=>i.className='');
    try{
      set('fetch','run');say('→ Fetching your code from the main branch…');await sleep(900);say('✓ Got the latest commit (4f2a1c9)','ok');set('fetch','ok');
      set('build','run');say(`→ Found ${file}: this is ${what}`);await sleep(800);say('→ Packaging it into an image (a ready-to-run box)…');await sleep(1100);say('✓ Image built in 38 s','ok');set('build','ok');
      set('scan','run');say('→ Checking every library against public lists of known security holes…');await sleep(1300);
      if(vuln){set('scan','bad');['deploy','check'].forEach(k=>set(k,'skip'));say(`✗ 1 CRITICAL problem: ${lib} has a known security hole`,'bad');say('■ Stopped here. Nothing was deployed, so your visitors never saw it.','warn');
        score.blocked++;finish('blocked','Blocked by the safety scan',`The old library (${lib}) has a known security hole. Update it and deploy again. Your current version kept running the whole time.`,'shield');return;}
      say('✓ 0 critical, 0 high: safe to continue','ok');set('scan','ok');
      set('deploy','run');say('→ Starting the new version next to the current one…');await sleep(1100);say('✓ New version says it is ready. Sending visitors to it.','ok');set('deploy','ok');
      set('check','run');say('→ Release check: sending 40 real requests to the public address…');
      const cells=[...meter.querySelectorAll('i')];let errors=0,slowN=0;
      for(let i=0;i<40;i++){const err=bug&&(i%10===2||i%10===5||i%10===8),sl=!err&&slow&&i%10<7;errors+=err;slowN+=sl;cells[i].className=err?'err':sl?'slow':'ok';await sleep(55);}
      const p95=slow?3120:142,errPct=Math.round(errors/40*100);
      say(`  ${40-errors} answered OK · ${errors} errors (${errPct}%) · p95 ${p95} ms`,errors||slow?'warn':'');
      if(errors||slow){set('check','bad');say(errors?`✗ Too many errors: ${errPct}% is over your 5% limit`:`✗ Too slow: p95 of ${p95} ms is over your 1000 ms limit`,'bad');
        say('→ Putting the previous version back…','warn');await sleep(1000);say('✓ Previous version restored and answering on the public address','ok');
        score.saved++;finish('rolled','Rolled back automatically',`${errors?'The new version returned errors':'The new version was far too slow'}, so the previous version was put back within seconds. The release page shows the reason in plain words.`,'undo');return;}
      set('check','ok');say('✓ Release check passed. The new version stays live.','ok');
      score.live++;finish('live','Live and verified',`Your app is serving at https://${name}.your-lab.example, checked with 40 real requests. Try planting a bug and deploying again.`,'check');
    }finally{busy=false;go.disabled=false;}});}

/* ---------- playground: readiness quiz ---------- */
const quiz=$('#quiz');
if(quiz){const qs=[['Is your code in a Git repository (GitHub, GitLab or similar)?','Put your code in a Git repository. Release Lab builds from a branch.'],
    ['Is it a Python, Node.js or static website, or does it have a Dockerfile?','Other languages need a Dockerfile for now. More languages are planned.'],
    ['Does it answer web requests on a port (like 3000 or 8000)?','Release Lab runs websites and APIs. Background-only scripts are not supported yet.'],
    ['Does some page answer when the app is healthy (the home page counts)?','Add a simple health page, like /health returning OK. The home page works too.'],
    ['Are passwords and API keys kept out of your code?','Move them into environment variables. You will add them in the Secrets panel.']];
  const ans=Array(qs.length).fill(null);
  qs.forEach((q,i)=>{const d=el('div','qq',`<p>${i+1}. ${q[0]}</p>`),yn=el('div','yn');
    ['Yes','No'].forEach(t=>{const b=el('button','',t);b.type='button';b.setAttribute('aria-pressed','false');
      b.addEventListener('click',()=>{ans[i]=t==='Yes';yn.querySelectorAll('button').forEach(x=>x.setAttribute('aria-pressed',x===b));update();});yn.append(b);});
    d.append(yn);quiz.append(d);});
  function update(){const yes=ans.filter(a=>a===true).length,done=ans.every(a=>a!==null);
    $('#quizScore').textContent=yes;$('#ringFg').style.strokeDashoffset=327*(1-yes/qs.length);
    $('#ringFg').style.stroke=yes>=4?'#176951':yes>=2?'#d9a53a':'#bc4946';
    $('#quizVerdict').textContent=!done?'Keep going…':yes===5?'Ready to deploy. Go for it!':yes>=3?'Almost there. Fix these first:':'A few things to sort out first:';
    const tipsEl=$('#quizTips');tipsEl.replaceChildren(...qs.filter((q,i)=>ans[i]===false).map(q=>el('li','',q[1])));
    $('#quizCta').hidden=!done;}
}

/* ---------- playground: time-saved calculator ---------- */
const calc=$('#calc');
if(calc){const inputs=['c1','c2','c3','c4'].map(id=>$('#'+id));
  const fmt=m=>m>=60?`${(m/60).toFixed(m>=600?0:1)} h`:`${Math.round(m)} min`;
  const run=()=>{const [w,m,f,fix]=inputs.map(i=>+i.value);inputs.forEach((i,k)=>$('#o'+(k+1)).textContent=i.value);
    const r=w*4.33,today=r*m+r*f/100*fix,us=r*2+r*f/100*5,saved=Math.max(0,today-us)/60;
    $('#cHours').textContent=saved>=10?Math.round(saved):saved.toFixed(1);
    $('#barToday').style.transform='scaleX(1)';$('#barUs').style.transform=`scaleX(${today?Math.max(.02,us/today):0})`;
    $('#tToday').textContent=fmt(today);$('#tUs').textContent=fmt(us);};
  inputs.forEach(i=>i.addEventListener('input',run));run();}

/* cards built above appear after the first route(): watch them too */
requestAnimationFrame(observe);

/* =====================================================================
   v3: interactive home, compressing nav, revealing footer
   ===================================================================== */

/* ---------- navbar: a floating pill when scrolled, full width on hover ---------- */
const nav=$('#nav');let lastY=scrollY;
const navState=()=>{const y=scrollY;nav.classList.toggle('compact',y>140);
  nav.classList.toggle('hide-links',y>lastY+4&&y>220);if(y<lastY-4||y<220)nav.classList.remove('hide-links');lastY=y;};
addEventListener('scroll',navState,{passive:true});navState();

/* ---------- magnetic buttons ---------- */
function magnets(){$$('.magnet').forEach(b=>{if(b._m||reduce)return;b._m=1;
  b.addEventListener('pointermove',e=>{const r=b.getBoundingClientRect();b.style.transform=`translate(${(e.clientX-r.left-r.width/2)*.22}px,${(e.clientY-r.top-r.height/2)*.35}px)`;});
  b.addEventListener('pointerleave',()=>b.style.transform='');});}
magnets();

/* ---------- hero: a network of servers that reacts to the pointer ---------- */
const net=$('#net'),hero=$('#hero');
if(net&&hero){const ctx=net.getContext('2d');let W=0,H=0,nodes=[],pulses=[],run=false;const m={x:-999,y:-999};
  const size=()=>{const r=hero.getBoundingClientRect(),d=Math.min(2,devicePixelRatio||1);W=r.width;H=r.height;net.width=W*d;net.height=H*d;ctx.setTransform(d,0,0,d,0,0);
    nodes=Array.from({length:Math.min(90,Math.round(W*H/15000))},()=>({x:Math.random()*W,y:Math.random()*H,vx:(Math.random()-.5)*.3,vy:(Math.random()-.5)*.3,r:Math.random()*1.5+1.2,lit:0}));};
  const frame=()=>{if(!run)return;ctx.clearRect(0,0,W,H);
    for(const n of nodes){if(!reduce){n.x+=n.vx;n.y+=n.vy;if(n.x<0||n.x>W)n.vx*=-1;if(n.y<0||n.y>H)n.vy*=-1;
        const dx=n.x-m.x,dy=n.y-m.y,d=Math.hypot(dx,dy);if(d<110&&d>0){n.x+=dx/d*1.4;n.y+=dy/d*1.4;}}
      n.lit*=.95;}
    for(let i=0;i<nodes.length;i++)for(let k=i+1;k<nodes.length;k++){const a=nodes[i],b=nodes[k],d=Math.hypot(a.x-b.x,a.y-b.y);
      if(d<120){ctx.strokeStyle=`rgba(23,105,81,${(1-d/120)*.16+Math.max(a.lit,b.lit)*.35})`;ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(a.x,a.y);ctx.lineTo(b.x,b.y);ctx.stroke();}}
    for(const n of nodes){const d=Math.hypot(n.x-m.x,n.y-m.y);
      if(d<170){ctx.strokeStyle=`rgba(23,105,81,${(1-d/170)*.45})`;ctx.beginPath();ctx.moveTo(n.x,n.y);ctx.lineTo(m.x,m.y);ctx.stroke();}
      ctx.fillStyle=n.lit>.05?`rgba(23,105,81,${.35+n.lit*.65})`:'rgba(23,105,81,.28)';ctx.beginPath();ctx.arc(n.x,n.y,n.r+n.lit*3,0,7);ctx.fill();}
    pulses=pulses.filter(p=>(p.r+=5)<p.max);
    for(const p of pulses){ctx.strokeStyle=`rgba(23,105,81,${(1-p.r/p.max)*.5})`;ctx.lineWidth=2;ctx.beginPath();ctx.arc(p.x,p.y,p.r,0,7);ctx.stroke();
      for(const n of nodes)if(Math.abs(Math.hypot(n.x-p.x,n.y-p.y)-p.r)<6)n.lit=1;}
    requestAnimationFrame(frame);};
  const pos=e=>{const r=hero.getBoundingClientRect();return{x:e.clientX-r.left,y:e.clientY-r.top};};
  hero.addEventListener('pointermove',e=>Object.assign(m,pos(e)),{passive:true});
  hero.addEventListener('pointerleave',()=>{m.x=m.y=-999;});
  hero.addEventListener('click',e=>{if(e.target.closest('a,button,label,input,.console,.preview'))return;const p=pos(e);pulses.push({...p,r:0,max:Math.max(W,H)*.6});});
  window.heroPulse=(x,y)=>{const r=hero.getBoundingClientRect();pulses.push({x:x-r.left,y:y-r.top,r:0,max:Math.max(W,H)*.7});};
  addEventListener('resize',size);size();
  new IntersectionObserver(es=>es.forEach(e=>{const was=run;run=e.isIntersecting;if(run&&!was)requestAnimationFrame(frame);})).observe(hero);}

/* ---------- hero: deploy a sample yourself ---------- */
const samples={
  site:{name:'my-portfolio',file:'index.html',kind:'a static site'},
  api:{name:'shop-api',file:'requirements.txt',kind:'Python 3.13'},
  chat:{name:'chat-app',file:'package.json',kind:'Node.js 22'}};
const ver={site:1,api:1,chat:1};let sample='site',busy=false,runs=0;
const hex=()=>Math.random().toString(16).slice(2,9),rnd=n=>Math.floor(Math.random()*n);
function previewBody(k,v,state){const b=el('div','pv-'+k+(state==='broken'?' pv-broken':''));
  if(state==='broken'){b.append(el('b','','500'),el('span','','Something went wrong on this page.'));return b;}
  if(k==='site'){b.append(el('div','pv-nav','<i></i><i></i><i></i>'),el('h4','',v>1?`Hi, I'm Sam. Portfolio v${v}`:"Hi, I'm Sam."),el('p','','Designer & developer. Here are a few things I made.'),el('div','pv-tiles','<i></i><i></i><i></i>'));}
  if(k==='api'){const pre=el('pre','mono');pre.textContent=`GET /orders\n{\n  "status": "ok",\n  "version": ${v},\n  "orders": ${120+v*8}\n}`;b.append(pre);}
  if(k==='chat'){b.append(el('div','msg in','Hey! Is the new version up?'),el('div','msg out',v>1?`Yes, v${v} is live 🎉`:'Not yet. Deploying now…'),el('div','msg in','Looks great.'));}
  return b;}
function showPreview(state,v){const pv=$('#preview'),s=samples[sample];$('#pvUrl').textContent=`${s.name}.your-lab.example`;
  const tag=$('#pvVer');tag.textContent=state==='restored'?`v${v} · restored`:state==='broken'?`v${v} · failing`:`v${v} · live`;tag.className='pv-ver '+(state==='broken'?'bad':state==='restored'?'warn':'');
  const body=$('#pvBody');body.replaceChildren(previewBody(sample,v,state));pv.classList.add('show');pv.classList.remove('flash');void pv.offsetWidth;pv.classList.add('flash');}
function resetConsole(){const s=samples[sample];$('#cUrl').textContent=`releaselab.local/projects/${s.name}`;$('#cTitle').textContent=`${s.name} · Build #${ver[sample]}`;}
$$('#tryPick button').forEach(b=>b.addEventListener('click',()=>{if(busy)return;sample=b.dataset.k;
  $$('#tryPick button').forEach(x=>x.setAttribute('aria-checked',x===b));resetConsole();$('#preview').classList.remove('show');}));
async function heroDeploy(auto){if(busy||!$('#log'))return;busy=true;const go=$('#tryGo'),bug=!auto&&$('#tryBug').checked,s=samples[sample],v=ver[sample],next=v+1;
  go.disabled=true;go.classList.remove('nudge');$('#tryGoT').textContent='Deploying…';$('#tryDone').hidden=true;
  const log=$('#log'),st=$$('#stages .stage'),tag=$('#ctag'),tagt=$('#ctagt');
  const r=go.getBoundingClientRect();if(!auto)window.heroPulse?.(r.left+r.width/2,r.top+r.height/2);
  log.replaceChildren();st.forEach(x=>x.className='stage');tag.className='tag run';tagt.textContent='Building';
  $('#cTitle').textContent=`${s.name} · Build #${next}`;$('#m1').textContent='0';$('#m2').textContent='0.0%';$('#m3').textContent='–';$('#mErrBox').classList.remove('bad');
  const say=(c,t)=>{const d=el('div',c);d.textContent=t;log.append(d);log.scrollTop=log.scrollHeight;};
  const stage=i=>st.forEach((x,k)=>x.className='stage'+(k<i?' done':k===i?' active':''));
  const lines=[[0,'t',`$ releaselab deploy ${s.name}`],[0,'',`→ fetching main@${hex()}`],[1,'ok',`✓ found ${s.file}: this is ${s.kind}`],[1,'','→ packaging it into a ready-to-run image'],
    [1,'ok',`✓ image built in ${28+rnd(20)}s`],[2,'k','→ checking libraries for known security holes'],[2,'ok','✓ 0 critical · 0 high'],[3,'',`→ starting v${next} next to v${v}`],[4,'k','→ release check: 40 real requests through the public address']];
  try{
    for(const [i,c,t] of lines){stage(i);say(c,t);await sleep(auto?650:520);}
    tagt.textContent='Verifying';let req=0;
    for(let i=0;i<10;i++){req+=4;$('#m1').textContent=req;if(bug&&i>3){$('#m2').textContent=(i*2.6).toFixed(1)+'%';$('#mErrBox').classList.add('bad');}await sleep(110);}
    if(bug){showPreview('broken',next);st[4].className='stage fail';say('bad','✗ 9 of 40 requests failed (22%). Your limit is 5%.');tag.className='tag bad';tagt.textContent='Rolling back';
      $('#f2t').textContent='Release check failed';$('#f2s').textContent='22% errors · restoring v'+v;await sleep(1200);
      say('k',`↺ putting v${v} back`);await sleep(800);say('ok',`✓ v${v} is serving again. Visitors barely noticed.`);showPreview('restored',v);
      $('#m2').textContent='0.0%';$('#mErrBox').classList.remove('bad');$('#m3').textContent=`${130+rnd(40)}ms`;tag.className='tag good';tagt.textContent='Restored';
      $('#tryDoneT').textContent=`Caught it. v${next} broke, so v${v} came back on its own, and the release page explains why in plain words. That's what happens with your real code too.`;
    }else{const p95=110+rnd(70);say('ok',`✓ 40 of 40 answered · p95 ${p95}ms`);say('ok',`✓ v${next} is live at ${s.name}.your-lab.example`);
      stage(5);st.forEach(x=>x.className='stage done');tag.className='tag good';tagt.textContent='Verified';$('#m3').textContent=p95+'ms';
      $('#f2t').textContent='Release check passed';$('#f2s').textContent=`error rate 0.0% · p95 ${p95}ms`;ver[sample]=next;showPreview('live',next);
      $('#tryDoneT').textContent=runs?`Live again, now v${next}. Next, flip on "Sneak in a bug" and see what happens.`:`Your ${s.kind} is live and proven in about 10 seconds. Now flip on "Sneak in a bug" and deploy again.`;}
    if(!auto){runs++;$('#tryDone').hidden=false;magnets();}
  }finally{busy=false;go.disabled=false;$('#tryGoT').textContent=auto?'Deploy it':'Deploy again';if(auto)go.classList.add('nudge');}}
$('#tryGo')?.addEventListener('click',()=>heroDeploy(false));
if($('#tryGo')){resetConsole();setTimeout(()=>heroDeploy(true),900);}

/* ---------- before / after slider ---------- */
const ba=$('#ba');
if(ba){const h=$('#baHandle');
  $$('#ba .pin').forEach(p=>{p.style.setProperty('--x',p.dataset.x+'%');p.style.setProperty('--y',p.dataset.y+'%');});
  const set=v=>{v=Math.max(0,Math.min(100,v));ba.style.setProperty('--cut',v+'%');h.setAttribute('aria-valuenow',Math.round(v));};
  const fromEvent=e=>{const r=ba.getBoundingClientRect();set((e.clientX-r.left)/r.width*100);};
  let drag=false;
  ba.addEventListener('pointerdown',e=>{drag=true;ba.setPointerCapture(e.pointerId);ba.classList.add('dragging');fromEvent(e);});
  ba.addEventListener('pointermove',e=>{if(drag)fromEvent(e);});
  ba.addEventListener('pointerup',()=>{drag=false;ba.classList.remove('dragging');});
  h.addEventListener('keydown',e=>{const v=+h.getAttribute('aria-valuenow');if(e.key==='ArrowLeft'){e.preventDefault();set(v-5);}if(e.key==='ArrowRight'){e.preventDefault();set(v+5);}});
  set(50);
  /* a small hint: sweep once when it first appears */
  new IntersectionObserver((es,o)=>es.forEach(e=>{if(!e.isIntersecting||reduce)return;o.disconnect();let t0=null;
    const sweep=t=>{t0??=t;const p=(t-t0)/1800;if(p>1||drag)return;set(50+Math.sin(p*Math.PI*2)*22);requestAnimationFrame(sweep);};requestAnimationFrame(sweep);}),{threshold:.6}).observe(ba);}

/* ---------- footer: revealed from under the page, big wordmark rises ---------- */
const footer=$('#footer'),fWord=$('#fWord');
if(fWord){const txt=fWord.textContent;fWord.textContent='';[...txt].forEach((c,i)=>{const s=el('span',i>=7?'lt':'');s.textContent=c;s.style.setProperty('--i',i);fWord.append(s);});}
if(footer){const mainEl=$("main");const upd=()=>{const h=Math.min(footer.offsetHeight,innerHeight),p=Math.max(0,Math.min(1,(innerHeight-mainEl.getBoundingClientRect().bottom)/h));
    footer.style.setProperty('--fp',p.toFixed(3));footer.classList.toggle('in',p>.35);};
  const flat=()=>footer.classList.toggle('flat',footer.offsetHeight>innerHeight-30);addEventListener('scroll',upd,{passive:true});addEventListener('resize',()=>{flat();upd();});flat();upd();}
