const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const reduce=matchMedia('(prefers-reduced-motion: reduce)').matches;

/* features grid content */
const feats=[["box","Zero-config builds","Language detection and generated, non-root images. Bring a Dockerfile if you have one."],["shield","Vulnerability gate","Images are scanned before rollout. Critical findings block the release."],["pulse","Release checks","Every new version is tested through its public address against your error and latency limits."],["undo","Automatic rollback","The previous version is restored exactly when a release fails its checks."],["globe","Public addresses","Each project gets a routed address, checked after every change."],["key","GitHub sign-in","Allow-listed GitHub accounts with owner, developer and viewer roles."],["lock","Resource limits","Default CPU and memory limits per project, editable with full change history."],["list","Audit trail","Who changed what on each project, with before and after values."],["spark","Plain-language summaries","\"What went wrong\" explained in sentences, not stack traces."]];
$('#featCards').innerHTML=feats.map((f,i)=>`<article class="card tilt rv d${i%3+1}"><div class="ico"><svg><use href="#${f[0]}"/></svg></div><h3>${f[1]}</h3><p>${f[2]}</p></article>`).join('');

/* marquee */
/* only what the lab builds by itself today; other languages bring their own Dockerfile */
const stacks=["Python","Node.js","Static sites","Any Dockerfile","Kubernetes","Trivy","Traefik","GitHub"];
$('#marq').innerHTML=[...stacks,...stacks].map(s=>`<span><svg><use href="#box"/></svg>${s}</span>`).join('');
$('#chips').innerHTML=["Python","Node.js","Static","Dockerfile"].map(s=>`<span class="chip"><span class="d"></span>${s}</span>`).join('');
$$('#chips .chip').forEach((c,i)=>c.style.transitionDelay=i*.08+'s');

/* router */
function route(){
  const r=(location.hash.replace('#/','')||'home').split('/')[0];
  const name=$(`[data-page="${r}"]`)?r:'notfound';
  $$('.page').forEach(p=>p.classList.toggle('on',p.dataset.page===name));
  $$('.nav-links a').forEach(a=>a.classList.toggle('active',a.dataset.r===name));
  scrollTo({top:0,behavior:'instant'});
  requestAnimationFrame(observe);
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

/* live console simulation */
const lines=[["t","$ releaselab deploy checkout-api"],["","→ cloning main@4f2a1c9"],["ok","✓ detected python 3.13 (requirements.txt)"],["","→ generating non-root image"],["ok","✓ image sha256:4f2a…91c built in 41s"],["k","→ scanning: 0 critical, 2 low"],["ok","✓ vulnerability gate passed"],["","→ rolling update on checkout-api.localtest.me"],["k","→ release check: 40 requests, error rate & p95"],["ok","✓ release check passed · now live"]];
const stageAt=[0,1,5,7,9];
function runConsole(){const log=$('#log'),st=$$('#stages .stage');log.innerHTML='';st.forEach(s=>s.className='stage');
  $('#ctag').className='tag run';$('#ctagt').textContent='Building';let i=0,req=0;
  const tick=setInterval(()=>{if(i>=lines.length){clearInterval(tick);st.forEach(s=>s.className='stage done');$('#ctag').className='tag good';$('#ctagt').textContent='Verified';setTimeout(runConsole,4200);return;}
    const [c,t]=lines[i];log.insertAdjacentHTML('beforeend',`<div class="${c}">${t}</div>`);log.scrollTop=log.scrollHeight;
    stageAt.forEach((at,si)=>{if(i===at){st.forEach((s,k)=>{if(k<si)s.className='stage done'});st[si].className='stage active';}});
    if(i>=7){$('#ctagt').textContent='Verifying';}
    i++;},900);
  const rq=setInterval(()=>{req+=Math.floor(Math.random()*90+40);$('#m1').textContent=req.toLocaleString();if(i>=lines.length)clearInterval(rq);},300);}
runConsole();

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

/* access requests go to the operator by email when one is configured; otherwise people are sent to sign in */
$('#accessForm')?.addEventListener('submit',e=>{e.preventDefault();
  const note=$('#formNote'),contact=meta('lab-contact'),v=id=>$('#'+id).value.trim();
  note.replaceChildren();
  if(contact){
    const body=`Name: ${v('n')}\nEmail: ${v('e')}\nTeam size: ${v('s')}\n\n${v('m')}`;
    location.href=`mailto:${encodeURIComponent(contact)}?subject=${encodeURIComponent('Release Lab access request')}&body=${encodeURIComponent(body)}`;
    note.append('Your email app should open with the request ready to send.');
  }else{
    const a=document.createElement('a');a.href=portal;a.textContent='sign in to the console';
    note.append('This lab does not take requests here. If you already have access, ',a,'.');
  }
  note.hidden=false;});
