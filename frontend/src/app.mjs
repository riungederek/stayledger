import {money,esc,parseDollars,mediaType,renderResult} from './pricing.mjs';
import * as caseflow from './caseflow.mjs';
// Two tabs: review a new claim with the pricing agent, and look back at issued claims and their outcomes.
const $=s=>document.querySelector(s),KEY='stayledger-claims-v1';
const OFFLINE='The review agent isn’t running. Start Ollama, then in a terminal run: cd backend && python -m stayledger.pricing_demo, and open http://127.0.0.1:4183';
const OUTCOMES={pending:['Awaiting outcome','gray'],paid_guest:['Paid by guest','green'],paid_airbnb:['Paid through Airbnb','green'],partial:['Partly paid','amber'],denied:['Denied','red']};
// Synthetic examples from docs/evidence-assessment-training-data.json (requested and supported amounts); outcomes are illustrative.
const SAMPLES=[
 {id:'EX-06',date:'2026-10-23',title:'Cracked double-pane bedroom window',requested:46000,recommended:46000,outcome:'pending',received:null,sample:true},
 {id:'EX-04',date:'2026-10-05',title:'Doorknob hole in drywall',requested:15000,recommended:15000,outcome:'pending',received:null,sample:true},
 {id:'EX-11',date:'2026-09-28',title:'Smoke odor, with cleaning-fee offset',requested:60000,recommended:45000,outcome:'denied',received:0,sample:true},
 {id:'EX-02',date:'2026-09-08',title:'Pet urine on carpet',requested:240000,recommended:80000,outcome:'partial',received:60000,sample:true},
 {id:'EX-03',date:'2026-08-18',title:'Broken dishwasher door',requested:90000,recommended:45000,outcome:'paid_airbnb',received:45000,sample:true},
 {id:'EX-16',date:'2026-07-25',title:'Floor gouge',requested:150000,recommended:25000,outcome:'paid_airbnb',received:25000,sample:true},
 {id:'EX-17',date:'2026-06-15',title:'Broken microwave tray',requested:28000,recommended:6200,outcome:'paid_guest',received:6200,sample:true},
 {id:'EX-18',date:'2026-05-24',title:'Party damage: walls and door jamb',requested:70000,recommended:70000,outcome:'paid_guest',received:70000,sample:true},
];
let tab=globalThis.location?.hash==='#past'?'past':'new',items=[{name:'',amount:''}],docs=[],next=1,stay={check_in:'',check_out:'',notes:''},run={status:'idle'},editing=null,editError='',claims=load();

const CURRENT='hostmortem-current-case',share=id=>{try{id?localStorage.setItem(CURRENT,id):localStorage.removeItem(CURRENT);}catch{}};
function track(v){if(tab==='new')share(v.case_id);let c=claims.find(x=>x.caseId===v.case_id);
  if(!c){c={id:v.case_id,caseId:v.case_id,date:stay.check_out||new Date().toISOString().slice(0,10),title:v.items.map(i=>i.name).join(', '),requested:run.result?.requested_cents,recommended:v.proposed_cents,outcome:'pending',received:null};claims.unshift(c);run.saved=true;}
  const paid=v.money_status==='received';Object.assign(c,{recommended:v.approved_cents??v.proposed_cents,outcome:paid?(v.payers.includes('platform')?'paid_airbnb':'paid_guest'):'pending',received:paid?v.finances.received_cents:null});persist();}
async function syncPast(){for(const c of claims.filter(x=>x.caseId&&x.outcome==='pending')){try{track(await caseflow.call('/api/cases/'+c.caseId));}catch{}}if(tab==='past')render();}
function load(){try{const s=JSON.parse(localStorage.getItem(KEY));if(Array.isArray(s))return s;}catch{}return SAMPLES.map(c=>({...c}));}
function persist(){try{localStorage.setItem(KEY,JSON.stringify(claims));}catch{}}
const icon=n=>`<i class="ph ph-${n}" aria-hidden="true"></i>`;
const tabBtn=(k,label,n)=>`<button role="tab" aria-selected="${tab===k}" class="${tab===k?'on':''}" data-tab="${k}">${label}${n!=null?`<span class="count">${n}</span>`:''}</button>`;

function newClaim(){const busy=run.status==='running';return `<div class="intro"><h1>Check a damage claim</h1><p>Upload your evidence and what you plan to charge. The agent reads the photos and documents, checks the damage against the stay, and recommends a fair amount, citing a source for every number. You decide what to send.</p></div>
<div class="grid2"><section class="card"><h2>Evidence</h2><label class="drop" for="files">${icon('upload-simple')}<b>Drop files or click to choose</b><span>Check-in and checkout photos, quotes, receipts, messages. Images, PDF or text.</span></label><input id="files" type="file" multiple accept="image/jpeg,image/png,image/webp,image/gif,application/pdf,text/plain,.txt,.md,.csv" hidden>${docs.length?`<div class="docs">${docs.map(d=>`<div class="doc" id="tile-${d.id}">${d.preview?`<img src="${d.preview}" alt="">`:`<div class="thumb">${d.media_type==='application/pdf'?'PDF':'TXT'}</div>`}<b>${d.id}</b><span title="${esc(d.name)}">${esc(d.name)}</span><button class="icon" data-remove="${d.id}" aria-label="Remove ${esc(d.name)}" ${busy?'disabled':''}>${icon('x')}</button></div>`).join('')}</div>`:''}</section>
<section class="card"><h2>What you plan to charge</h2><div class="items">${items.map((it,n)=>`<div class="row"><input data-item="${n}" data-f="name" placeholder="Item, e.g. Sofa arm tear repair" value="${esc(it.name)}" aria-label="Item ${n+1}"><input data-item="${n}" data-f="amount" placeholder="$ amount" inputmode="decimal" value="${esc(it.amount)}" aria-label="Amount for item ${n+1}"><button class="icon" data-act="rm-item" data-n="${n}" aria-label="Remove item ${n+1}" ${items.length===1?'disabled':''}>${icon('x')}</button></div>`).join('')}</div><button data-act="add-item">${icon('plus')}Add item</button>
<div class="fields"><label>Check-in<input type="date" data-stay="check_in" value="${esc(stay.check_in)}"></label><label>Checkout<input type="date" data-stay="check_out" value="${esc(stay.check_out)}"></label><label class="full">Notes (optional)<textarea data-stay="notes" placeholder="Anything the reviewer should know">${esc(stay.notes)}</textarea></label></div></section></div>
<div class="runbar"><button class="primary" data-act="run" ${busy?'disabled':''}>${busy?'Reviewing…':'Review claim'}</button>${run.error?`<span class="err">${esc(run.error)}</span>`:''}</div>${result()}`;}

function result(){
  if(run.status==='running')return crew();
  if(run.status!=='done')return '';
  const live=caseflow.section(run.result.review_id);
  return `<section class="result">${renderResult(run.result,new Map(docs.map(d=>[d.id,d.name])))}${live}<div class="savebar">${live?'':run.saved?`<span class="ok">${icon('check-circle')}Saved to past claims</span>`:`<button class="primary" data-act="save">Save to past claims</button>`}<button data-act="reset">Start a new claim</button></div></section>`;
}

// While a review runs only the pricing reviewer is working; the others start after you open the case, so they show as waiting.
const CREW=[
 {name:'Pricing reviewer',short:'PR',tasks:()=>[`Reviewing ${docs.map(d=>d.id).join(', ')} and ${run.claim.length} item${run.claim.length>1?'s':''} with the model`],hand:null},  // one model call; no fake sub-steps
 {name:'Evidence investigator',short:'EI',tasks:()=>[],hand:null},
 {name:'Claims coordinator',short:'CC',tasks:()=>[],hand:null},
 {name:'Finance agent',short:'FA',tasks:()=>[],hand:null},
 {name:'Policy agent',short:'PA',tasks:()=>[],hand:null,waits:'Starts after the money is received'}];
const TICK=1700;let crewTimer=null;
function crewAt(k){const steps=CREW.flatMap((a,i)=>a.tasks().map(t=>[i,t]));const [agent,task]=steps[k%steps.length];return {agent,task};}
function crew(){const {agent,task}=crewAt(run.k||0);
  return `<section class="crew" role="status" aria-label="Agents reviewing your claim"><div class="crewhead"><div><b>Your agents are reviewing the claim</b><p><span class="mono" id="crew-time">${clock()}</span> elapsed · a local model can take several minutes</p></div><span class="livedot" aria-hidden="true"></span></div>
<ol class="agents">${CREW.map((a,i)=>`${i?`<li class="link ${i===agent?'on':''}" aria-hidden="true"><i></i></li>`:''}<li class="agent ${i===agent?'on':i<agent?'done':''}" data-agent="${i}"><span class="av">${a.short}</span><b>${a.name}</b><small>${i===agent?esc(task):a.waits||'Starts after you open the case'}</small></li>`).join('')}</ol>
<ul class="handoffs">${(run.log||[]).map(l=>`<li>${l}</li>`).join('')}</ul>
<p class="crewnote">Only the pricing reviewer is working now. The investigator, coordinator and finance agent start after you open the case; the policy agent reviews the case last, once the money is received.</p></section>`;}
function clock(){const t=Math.floor((Date.now()-(run.started||Date.now()))/1000);return `${Math.floor(t/60)}:${String(t%60).padStart(2,'0')}`;}
function crewTick(){if(run.status!=='running')return;const before=crewAt(run.k).agent;run.k++;const {agent,task}=crewAt(run.k);
  if(agent!==before&&CREW[before].hand)run.log=[...(run.log||[]).slice(-3),`<b>${CREW[before].name}</b> → <b>${CREW[agent].name}</b>: ${CREW[before].hand}`];
  const el=document.querySelector('.crew');if(!el)return;
  el.querySelectorAll('.agent').forEach((a,i)=>{a.className='agent '+(i===agent?'on':i<agent?'done':'');a.querySelector('small').textContent=i===agent?task:CREW[i].waits||'Starts after you open the case';});
  el.querySelectorAll('.link').forEach((l,i)=>l.classList.toggle('on',i+1===agent));
  el.querySelector('.handoffs').innerHTML=(run.log||[]).map(l=>`<li>${l}</li>`).join('');el.querySelector('#crew-time').textContent=clock();}

function pastClaims(){const sum=f=>claims.reduce((n,c)=>n+(f(c)||0),0),pending=claims.filter(c=>c.outcome==='pending').length;
  return `<div class="intro"><h1>Past claims</h1><p>Damage claims you’ve issued and what came back.</p></div>
<div class="stats"><div><span>Claims</span><b>${claims.length}</b></div><div><span>Recommended</span><b>${money(sum(c=>c.recommended))}</b></div><div><span>Received</span><b>${money(sum(c=>c.received))}</b></div><div><span>Awaiting outcome</span><b>${pending}</b></div></div>
${claims.length?`<div class="card flush"><div class="tablewrap"><table class="claims"><thead><tr><th>Checkout</th><th>Claim</th><th class="r">Requested</th><th class="r">Recommended</th><th>Outcome</th><th class="r">Received</th><th></th></tr></thead><tbody>${claims.map(row).join('')}</tbody></table></div></div>`:`<div class="card empty"><p>No claims yet. Review one in New claim and save it here.</p></div>`}
${claims.some(c=>c.sample)?`<p class="note">Rows marked Sample are synthetic examples from the project’s test data, with illustrative outcomes. <button class="link" data-act="clear-samples">Remove samples</button></p>`:''}`;}

function row(c){const [label,cls]=OUTCOMES[c.outcome];
  return `<tr><td class="mono" data-label="Checkout">${esc(c.date)}</td><td class="title"><b>${esc(c.title)}</b>${c.sample?'<span class="tag">Sample</span>':''}</td><td class="r mono" data-label="Requested">${money(c.requested)}</td><td class="r mono" data-label="Recommended">${money(c.recommended)}</td><td data-label="Outcome"><span class="pill ${cls}">${label}</span></td><td class="r mono" data-label="Received">${c.outcome==='pending'?'—':money(c.received)}</td><td class="r act"><button class="small" data-act="edit" data-id="${esc(c.id)}">${c.outcome==='pending'?'Record outcome':'Edit'}</button></td></tr>${editing===c.id?`<tr class="editrow"><td colspan="7"><div class="edit"><label>Outcome<select id="o-outcome">${Object.entries(OUTCOMES).map(([k,[l]])=>`<option value="${k}" ${k===c.outcome?'selected':''}>${l}</option>`).join('')}</select></label><label>Amount received<input id="o-received" inputmode="decimal" placeholder="$0.00" value="${c.received?(c.received/100).toFixed(2):''}"></label><button class="primary" data-act="save-outcome" data-id="${esc(c.id)}">Save</button><button data-act="cancel">Cancel</button>${editError?`<span class="err">${esc(editError)}</span>`:''}</div></td></tr>`:''}`;}

const LOGO='<svg viewBox="0 0 30 32" aria-hidden="true"><path fill="currentColor" d="M3 8 15 1l12 7v16l-12 7L3 24zm5 3v10l7 4 7-4V11l-7-4z"/><path fill="currentColor" d="m11 12 8 5-8 5v-5l8-5v5l-8-5z"/></svg>';
function render(){$('#app').innerHTML=`<header class="top"><div class="wrap"><a class="brand" href="landing.html" aria-label="HostMortem home">${LOGO}<span>HostMortem<i>.</i></span></a><nav class="tabs" role="tablist" aria-label="Sections">${tabBtn('new','New claim')}${tabBtn('past','Past claims',claims.length)}</nav><a class="home" href="party.html?as=guest" target="_blank" rel="noopener">${icon('user')}Guest screen</a><a class="home" href="party.html?as=airbnb" target="_blank" rel="noopener" style="margin-left:0">${icon('buildings')}Airbnb screen</a><a class="home" href="landing.html" style="margin-left:0">Home</a></div></header><main class="wrap">${tab==='new'?newClaim():pastClaims()}</main>`;}

const read=(file,asText)=>new Promise((ok,fail)=>{const r=new FileReader();r.onload=()=>ok(r.result);r.onerror=()=>fail(r.error);asText?r.readAsText(file):r.readAsDataURL(file);});
async function addFiles(list){for(const f of [...list]){const media_type=mediaType(f);if(!media_type){run.error=`${f.name}: unsupported file type`;continue;}const text=media_type.startsWith('text/'),raw=await read(f,text),doc={id:`DOC-${next++}`,name:f.name,media_type};if(text)doc.text=raw;else{doc.data=raw.slice(raw.indexOf(',')+1);if(media_type.startsWith('image/'))doc.preview=raw;}docs.push(doc);}render();}

async function review(){
  const claim=items.map((it,n)=>({id:`item-${n+1}`,name:it.name.trim(),requested_cents:parseDollars(it.amount)})).filter(i=>i.name||i.requested_cents);
  if(!claim.length||claim.some(i=>!i.name||!i.requested_cents)){run={status:'idle',error:'Each item needs a name and a dollar amount, like 450 or 450.00.'};return render();}
  if(!docs.length){run={status:'idle',error:'Upload at least one evidence file.'};return render();}
  share(null);caseflow.reset();run={status:'running',claim,k:0,log:[],started:Date.now()};render();clearInterval(crewTimer);crewTimer=setInterval(crewTick,TICK);
  try{const res=await fetch('/api/pricing-review',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({claim:{items:claim,check_in:stay.check_in||undefined,check_out:stay.check_out||undefined,notes:stay.notes.trim()||undefined},documents:docs.map(({preview,...d})=>d)})});
    const body=await res.json().catch(()=>null);if(!body)throw new Error(OFFLINE);if(!res.ok)throw new Error(body.error||res.statusText);
    run={status:'done',result:body,claim};
  }catch(err){run={status:'idle',error:err.message==='Failed to fetch'?OFFLINE:err.message};}
  clearInterval(crewTimer);render();
}

function act(a,b){
  if(a==='add-item')items.push({name:'',amount:''});
  else if(a==='rm-item')items.splice(+b.dataset.n,1);
  else if(a==='run')return review();
  else if(a==='save'){const r=run.result;claims.unshift({id:`C-${Date.now()}`,date:stay.check_out||new Date().toISOString().slice(0,10),title:run.claim.map(i=>i.name).join(', '),requested:r.requested_cents,recommended:r.recommended_cents,outcome:'pending',received:null});persist();run.saved=true;}
  else if(a==='reset'){items=[{name:'',amount:''}];docs=[];stay={check_in:'',check_out:'',notes:''};run={status:'idle'};caseflow.reset();share(null);}
  else if(a.startsWith('cf-'))return caseflow.act(a,b);
  else if(a==='edit'){editing=b.dataset.id;editError='';}
  else if(a==='cancel'){editing=null;editError='';}
  else if(a==='save-outcome'){const c=claims.find(x=>x.id===b.dataset.id),outcome=$('#o-outcome').value,raw=$('#o-received').value.trim(),cents=raw?parseDollars(raw):0;
    if(outcome!=='pending'&&cents==null){editError='Enter the amount received in dollars, like 450 or 450.00.';return render();}
    Object.assign(c,{outcome,received:outcome==='pending'?null:cents});editing=null;editError='';persist();}
  else if(a==='clear-samples'){claims=claims.filter(c=>!c.sample);persist();}
  render();
}

document.addEventListener('click',e=>{const t=e.target;
  const tb=t.closest('[data-tab]');if(tb){tab=tb.dataset.tab;editing=null;if(tab==='past')syncPast();try{history.replaceState(null,'',tab==='past'?'#past':location.pathname);}catch{}return render();}
  const rm=t.closest('[data-remove]');if(rm){docs=docs.filter(d=>d.id!==rm.dataset.remove);return render();}
  const c=t.closest('[data-cite]');if(c){const tile=document.getElementById('tile-'+c.dataset.cite);if(tile){tile.scrollIntoView({behavior:'smooth',block:'center'});tile.classList.add('hit');setTimeout(()=>tile.classList.remove('hit'),1600);}return;}
  const b=t.closest('[data-act]');if(b&&!b.disabled)act(b.dataset.act,b);});
document.addEventListener('input',e=>{const d=e.target.dataset;if(d.item!=null)items[+d.item][d.f]=e.target.value;else if(d.stay)stay[d.stay]=e.target.value;});
document.addEventListener('change',e=>{if(e.target.id==='files'){addFiles(e.target.files);e.target.value='';}});
document.addEventListener('dragover',e=>{const z=e.target.closest?.('.drop');if(z){e.preventDefault();z.classList.add('over');}});
document.addEventListener('dragleave',e=>{e.target.closest?.('.drop')?.classList.remove('over');});
document.addEventListener('drop',e=>{const z=e.target.closest?.('.drop');if(z){e.preventDefault();addFiles(e.dataTransfer.files);}});
// Evidence attached on the landing page arrives through IndexedDB (see landing.html) and is read once.
function takeHandoff(){return new Promise(ok=>{try{const r=indexedDB.open('hostmortem',1);r.onupgradeneeded=()=>r.result.createObjectStore('handoff');r.onerror=()=>ok([]);r.onsuccess=()=>{const s=r.result.transaction('handoff','readwrite').objectStore('handoff'),g=s.get('files');s.delete('files');g.onsuccess=()=>ok(Array.isArray(g.result)?g.result:[]);g.onerror=()=>ok([]);};}catch{ok([]);}});}
caseflow.init(()=>render(),track);render();if(tab==='past')syncPast();takeHandoff().then(list=>list.length&&addFiles(list));
