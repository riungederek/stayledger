import {money,esc} from './pricing.mjs';
// Simulated guest and Airbnb screens. Every button is a recorded backend command; this page only reads what was delivered to it.
// It shows the case the host's dashboard is working on (shared through this browser's storage), or ?case=ID when given.
const q=new URLSearchParams(location.search),pinned=q.get('case')||'',as=q.get('as')==='airbnb'?'airbnb':'guest',KEY='hostmortem-current-case';
const WHO={guest:{title:'Guest inbox',tag:'Simulated guest screen',wait:'Waiting for a message from the host…'},
 airbnb:{title:'Airbnb resolution desk',tag:'Simulated Airbnb screen · not connected to Airbnb',wait:'No claim yet. A claim arrives here only if the guest disagrees.'}}[as];
let id='',view=null,error='',busy=false,shown='';
const icon=n=>`<i class="ph ph-${n}" aria-hidden="true"></i>`;
const current=()=>{if(pinned)return pinned;try{return localStorage.getItem(KEY)||'';}catch{return '';}};
async function call(path,body){const r=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});
  const j=await r.json().catch(()=>({error:'The HostMortem app server is not running.'}));if(!r.ok)throw Error(j.error||r.statusText);return j;}
async function load(){id=current();
  try{view=id?await call(`/api/cases/${encodeURIComponent(id)}?as=${as}`):null;error='';}catch(e){view=null;error=e.message;}
  const now=JSON.stringify([id,view,error,busy]);if(now!==shown){shown=now;render();}}  // redraw only on change, so a click is never lost
async function act(kind){busy=true;render();
  try{if(kind==='agree'||kind==='disagree')view=await call(`/api/cases/${encodeURIComponent(id)}/respond`,{as,stance:kind==='agree'?'agreed':'refused'});
    else if(kind==='pay'){if(as==='airbnb')await call(`/api/cases/${encodeURIComponent(id)}/respond`,{as,stance:'agreed'});  // Airbnb agrees by paying
      view=await call(`/api/cases/${encodeURIComponent(id)}/pay`,{as});}
    error='';}catch(e){error=e.message;}busy=false;shown='';load();}
function body(){
  const m=view?.messages.at(-1),r=m&&view.replies.find(x=>x.message_id===m.id&&x.stance),paid=view?.paid;
  const can={agree:m&&!r&&!busy,disagree:m&&!r&&!busy,pay:m&&!paid&&!busy&&(as==='airbnb'?!r:r?.stance==='agreed')};
  const btn=(k,label,ic,primary)=>`<button class="${primary?'primary':''}" data-act="${k}" ${can[k]?'':'disabled'}>${icon(ic)}${label}</button>`;
  const status=!m?(view?.settled_elsewhere?(as==='airbnb'?'The guest agreed to pay the host directly. Nothing for Airbnb on this case.':WHO.wait):WHO.wait):paid?(as==='guest'?'Payment sent. The host’s dashboard now shows it as received.':'Payout sent. The host’s dashboard now shows it as received.')
    :!r?(as==='guest'?'Do you agree to pay this amount?':'The guest disagreed, so the host is asking you to pay.')
    :r.stance==='agreed'?`You agreed. Send ${money(view.owes_cents)} to finish.`:as==='guest'?'You disagreed. The host’s agents will take this to Airbnb.':'You declined this claim.';
  const buttons=as==='guest'?btn('agree','Agree','check',true)+btn('disagree','Disagree','x')+btn('pay','Send money','currency-dollar',true)
    :btn('pay',`Send money${m?` · ${money(m.amount_cents)}`:''}`,'currency-dollar',true);
  return `<section class="card party">${m?`<div class="lbl">${as==='guest'?`From the host of ${esc(view.property)}`:`Host claim · case ${esc(view.case_id)}`}</div>
<p class="partybody">${esc(m.body)}</p><div class="partyamt"><span>Amount</span><b>${money(m.amount_cents)}</b></div>
<div class="small">Supporting records: ${m.sources.map(s=>`<span class="tag">${esc(s)}</span>`).join(' ')}</div>`:''}
<p class="partystatus ${paid?'ok':''}">${paid?icon('check-circle'):''}${status}</p><div class="partyact">${buttons}</div>${error?`<p class="err">${esc(error)}</p>`:''}</section>`;}
function render(){document.querySelector('#app').innerHTML=`<header class="top"><div class="wrap"><span class="ptitle">${as==='guest'?icon('user'):icon('buildings')}<span>${WHO.title}</span></span><span class="home">${WHO.tag}</span></div></header>
<main class="wrap narrow"><div class="intro"><h1>${as==='guest'?'Your stay':'Claims received'}</h1><p>${id?`Case ${esc(id)}. `:''}Buttons here are recorded on the case, and the host’s agents react on their own.</p></div>${body()}</main>`;}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(b&&!b.disabled)act(b.dataset.act);});
addEventListener('storage',e=>{if(e.key===KEY){shown='';load();}});  // the dashboard opened or cleared a case
render();load();setInterval(()=>{if(!busy)load();},1500);
