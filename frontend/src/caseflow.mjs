import {money,esc} from './pricing.mjs';
// The live case under a pricing result: real agent steps from the backend, the host's approvals, links to the guest and
// Airbnb screens, and the money status. Polls the app server; nothing here decides anything.
let cf={id:null,view:null,busy:false,running:null,error:''},rerender=()=>{},changed=()=>{},timer=null;
const icon=n=>`<i class="ph ph-${n}" aria-hidden="true"></i>`;
const AV={pricing:'PR',investigator:'EI',host:'YOU',coordinator:'CC',guest:'G',airbnb:'AB',finance:'FA',policy:'PA'};
export function init(render,onChange){rerender=render;changed=onChange||changed;}
export function reset(){clearInterval(timer);cf={id:null,view:null,busy:false,running:null,error:''};}
export const current=()=>cf.view;
export async function call(path,body){const r=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});
  const j=await r.json().catch(()=>({error:'The HostMortem app server is not running.'}));if(!r.ok)throw Error(j.error||r.statusText);return j;}
// `agent` is the step whose code runs inside this request: it shows as working only while the request is in flight.
async function step(fn,agent=null){cf.busy=true;cf.running=agent;cf.error='';rerender();try{cf.view=await fn();cf.id=cf.view.case_id;changed(cf.view);poll();}catch(e){cf.error=e.message;}cf.busy=false;cf.running=null;rerender();}
function poll(){clearInterval(timer);timer=setInterval(async()=>{if(!cf.id||cf.busy)return;try{const v=await call('/api/cases/'+cf.id);
  if(JSON.stringify([v.revision,v.notes.length,v.pipeline])!==JSON.stringify([cf.view.revision,cf.view.notes.length,cf.view.pipeline])){cf.view=v;changed(v);rerender();}
  if(v.closed)clearInterval(timer);}catch{}},1500);}  // keep polling until the policy agent has finished
export function act(a,b){const id=cf.id;
  if(a==='cf-open')return step(()=>call('/api/cases',{review_id:b.dataset.review}),'investigator');
  if(a==='cf-rule')return step(()=>call(`/api/cases/${id}/rule`,{item_id:b.dataset.item,decision:b.dataset.decision}),'investigator');
  if(a==='cf-prepare')return step(()=>call(`/api/cases/${id}/prepare`,{}),'coordinator');
  if(a==='cf-send')return step(()=>call(`/api/cases/${id}/send`,{hashes:Object.fromEntries(cf.view.messages.filter(m=>m.status==='draft').map(m=>[m.id,m.content_hash]))}));}
const tab=(as,label)=>`<a class="btnlink" href="party.html?case=${encodeURIComponent(cf.id)}&as=${as}" target="_blank" rel="noopener">${icon('arrow-square-out')}${label}</a>`;
const STATE={draft:'Draft · needs your approval',held:'Approved · held unless the guest declines',delivered:'Delivered in-app',superseded:'Superseded'};
export function section(reviewId){
  if(!cf.view)return reviewId?`<div class="savebar"><button class="primary" data-act="cf-open" data-review="${esc(reviewId)}" ${cf.busy?'disabled':''}>${icon('play')}${cf.busy?'Evidence investigator is checking the evidence…':'Open the case and start the agents'}</button>${cf.error?`<span class="err">${esc(cf.error)}</span>`:''}</div>`:'';
  const v=cf.view,f=v.finances,live=!v.closed,turn=v.pipeline.find(s=>s.state==='turn'),working=v.pipeline.find(s=>s.state==='working')||(cf.running&&v.pipeline.find(s=>s.key===cf.running)),dis=cf.busy?'disabled':'',drafts=v.messages.filter(m=>m.status==='draft'),sent=v.messages.some(m=>m.status!=='draft'&&m.status!=='superseded');
  const actions=[];
  if(!v.ready)v.items.filter(i=>i.finding==='needs_review').forEach(i=>actions.push(`<p class="small">${esc(i.name)} needs your call.</p><button data-act="cf-rule" data-item="${esc(i.id)}" data-decision="include" ${dis}>Include</button><button data-act="cf-rule" data-item="${esc(i.id)}" data-decision="exclude" ${dis}>Exclude</button>`));
  else if(!v.approved_cents)actions.push(`<button class="primary" data-act="cf-prepare" ${dis}>${icon('check')}Approve ${money(v.proposed_cents)} and draft the messages</button>`);
  else if(drafts.length)actions.push(`<button class="primary" data-act="cf-send" ${dis}>${icon('paper-plane-tilt')}Approve these exact texts and send to the guest</button>`);
  if(sent)actions.push(tab('guest','Open guest screen'),tab('airbnb','Open Airbnb screen'));
  return `<section class="crew casecrew" aria-live="polite"><div class="crewhead"><div><b>Case ${esc(v.case_id)} · ${working?`${esc(working.label)} is working`:!live?'done':turn?`waiting on ${turn.key==='host'?'you':esc(turn.label.toLowerCase())}`:v.money_status==='agreed'?'waiting for the money to arrive':'waiting'}</b><p>Green steps have happened. A pulsing step is an agent running right now; an outlined step is someone’s turn to act.</p></div>${working?'<span class="livedot" aria-hidden="true"></span>':''}</div>
<ol class="agents">${v.pipeline.map((s,i)=>`${i?`<li class="link ${s.state!=='idle'?'on':''}" aria-hidden="true"><i></i></li>`:''}<li class="agent ${s.key===cf.running||s.state==='working'?'on':s.state==='done'?'done':s.state==='turn'?'turn':''} k-${s.kind}"><span class="av">${AV[s.key]}</span><b>${esc(s.label)}</b><small>${s.state==='working'?esc(s.detail)+'…':s.key===cf.running?'Working on it now…':esc(s.detail)}</small></li>`).join('')}</ol>
<ul class="handoffs">${v.notes.slice(-5).map(n=>`<li><b>${esc(n.who)}</b> · ${esc(n.text)}</li>`).join('')}</ul></section>
<div class="moneyrow"><div><span>Supported</span><b>${money(v.approved_cents??v.proposed_cents)}</b></div><div><span>Agreed by payer</span><b>${money(f.agreed_cents)}</b></div><div><span>Received</span><b>${money(f.received_cents)}</b></div>
<div><span>Money status</span><b><span class="pill ${v.money_status==='received'?'green':v.money_status==='agreed'?'amber':'gray'}">${{received:'Received',agreed:'Agreed · waiting for money',none:'Not agreed yet'}[v.money_status]}</span></b></div></div>
${actions.length?`<div class="savebar caseacts">${actions.join('')}</div>`:''}${cf.error?`<p class="err">${esc(cf.error)}</p>`:''}
${v.messages.length?`<section class="card thread"><h2>Messages</h2>${v.messages.map(m=>`<article class="msg"><div class="lbl">${m.id} → ${m.to==='guest'?'Guest':'Airbnb desk'} · ${STATE[m.status]||m.status}</div><p class="small">${esc(m.body)}</p>${v.replies.filter(r=>r.message_id===m.id).map(r=>`<p class="reply"><b>${r.from==='guest'?'Guest':'Airbnb'}${r.stance?` · ${r.stance==='agreed'?'agreed':'declined'}`:''}:</b> ${esc(r.text)}</p>`).join('')}</article>`).join('')}</section>`:''}`;}
