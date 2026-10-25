// Pricing review page. Pure helpers are exported for tests; DOM wiring runs only in a browser.
export const money=n=>n==null?'—':new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(n/100);
export const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export function parseDollars(text){const m=String(text).trim().replace(/[$,\s]/g,'').match(/^(\d+)(?:\.(\d{1,2}))?$/);return m?Number(m[1])*100+Number((m[2]||'').padEnd(2,'0')):null;}
const EXT={txt:'text/plain',md:'text/markdown',csv:'text/csv',pdf:'application/pdf',jpg:'image/jpeg',jpeg:'image/jpeg',png:'image/png',webp:'image/webp',gif:'image/gif'};
export const mediaType=f=>f.type||EXT[f.name.split('.').pop().toLowerCase()]||'';
const VERDICT={reasonable:['Priced reasonably',''],overpriced:['Priced too high','red'],insufficient_evidence:['Needs more evidence','amber'],not_supported:['Not supported by evidence','gray']};
const cite=(id,docs)=>docs.has(id)?`<button class="cite" data-cite="${esc(id)}" title="${esc(docs.get(id))}">${esc(id)}</button>`:`<span class="cite bm" title="Published benchmark">${esc(id)}</span>`;
const list=(xs,cls='flags')=>xs?.length?`<ul class="${cls}">${xs.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`:'';

export function renderItem(i,docs){
  const [label,cls]=VERDICT[i.verdict]||[i.verdict,'gray'],d=i.damage;
  const lines=i.estimate_lines?.length?`<table><thead><tr><th>Reasonable repair</th><th>Qty × unit</th><th>Source</th><th>Total</th></tr></thead><tbody>${i.estimate_lines.map(l=>`<tr><td>${esc(l.description)}<small>${esc(l.detail)}</small></td><td>${l.quantity} × ${money(l.unit_cents)}</td><td>${cite(l.source,docs)}</td><td>${money(l.total_cents)}</td></tr>`).join('')}</tbody></table>`:'';
  const claimed=i.claimed_line_items?.length?`<div><div class="lbl">Host's quoted lines</div><div class="small">${i.claimed_line_items.map(l=>`${esc(l.description)} — ${money(l.amount_cents)} ${cite(l.doc_id,docs)}`).join('<br>')}</div></div>`:'';
  return `<article class="item"><div class="itemhead"><div><h2>${esc(i.name)}</h2><span class="pill ${cls}">${label}</span></div><div class="amounts">Requested <span class="${i.verdict==='overpriced'?'strike':''}">${money(i.requested_cents)}</span> → Recommended <strong>${money(i.recommended_cents)}</strong></div></div><div class="itembody">
  ${d?`<div><div class="lbl">Damage assessment · severity: ${esc(d.severity)} · consistent with stay: ${esc(d.cause_consistent_with_stay)}</div><p class="small">${esc(d.description)}${d.extent?` <em>${esc(d.extent)}</em>`:''} ${d.citations.map(c=>cite(c.doc_id,docs)).join('')}</p></div>`:''}
  ${i.scope_reasoning?`<div><div class="lbl">Scope matches damage: ${esc(i.scope_matches_damage)}</div><p class="small">${esc(i.scope_reasoning)}</p></div>`:''}
  ${claimed}${lines}
  ${i.depreciation?`<p class="small"><b>Depreciation:</b> ${esc(i.depreciation.calculation)}</p>`:''}
  ${i.explanation?`<p class="small">${esc(i.explanation)}</p>`:''}
  ${i.flags?.length?`<div class="callout"><div><div class="lbl">Flags for the reviewer</div>${list(i.flags)}</div></div>`:''}
  ${i.evidence_requests?.length?`<div><div class="lbl">Evidence to request</div>${list(i.evidence_requests,'small')}</div>`:''}
  </div></article>`;
}

export function renderResult(r,docs){
  const flagged=r.flags?.length?`<div class="callout"><div>${list(r.flags)}</div></div>`:'';
  const docsum=r.documents?.length?`<section class="card"><h2>How each document was read</h2>${r.documents.map(d=>`<p class="small">${cite(d.doc_id,docs)} <b>${esc(d.kind)}</b>${d.document_date?` · ${esc(d.document_date)}`:''} — ${esc(d.summary)}${d.authenticity_concerns.length?` <span class="pill amber">${esc(d.authenticity_concerns.join('; '))}</span>`:''}</p>`).join('')}</section>`:'';
  return `<div class="summary"><div><div class="label">Requested</div><div class="value">${money(r.requested_cents)}</div></div><div><div class="label">Recommended</div><div class="value">${money(r.recommended_cents)}</div></div><div><span class="pill ${r.overpriced?'red':''}">${r.overpriced?'Claim priced too high':'No item flagged as overpriced'}</span></div></div>${flagged}${r.items.map(i=>renderItem(i,docs)).join('')}${docsum}<p class="bottomnote">${esc(r.disclaimer)} · ${esc(r.run?.model)} · ${esc(r.run?.prompt_version)}</p>`;
}

if(typeof document!=='undefined'){
  const $=s=>document.querySelector(s);let docs=[],next=1;
  const addItem=(name='',amount='')=>{const row=document.createElement('div');row.className='row';row.innerHTML=`<input placeholder="Item, e.g. Sofa arm tear repair" value="${esc(name)}" aria-label="Item"><input placeholder="$ requested" value="${esc(amount)}" aria-label="Requested amount" inputmode="decimal"><button aria-label="Remove item">×</button>`;row.querySelector('button').onclick=()=>row.remove();$('#items').append(row);};
  const drawDocs=()=>{$('#docs').innerHTML=docs.map(d=>`<div class="doc" id="tile-${d.id}">${d.preview?`<img src="${d.preview}" alt="${esc(d.name)}">`:`<div class="ph">${d.media_type==='application/pdf'?'PDF':'TXT'}</div>`}<b>${d.id}</b><span title="${esc(d.name)}">${esc(d.name)}</span><button data-remove="${d.id}" aria-label="Remove ${esc(d.name)}">×</button></div>`).join('');};
  const read=(file,asText)=>new Promise((ok,fail)=>{const r=new FileReader();r.onload=()=>ok(r.result);r.onerror=()=>fail(r.error);asText?r.readAsText(file):r.readAsDataURL(file);});
  async function addFiles(fileList){const files=[...fileList];for(const f of files){const media_type=mediaType(f);if(!media_type){$('#status').textContent=`${f.name}: unsupported file type`;continue;}const text=media_type.startsWith('text/');const raw=await read(f,text);const doc={id:`DOC-${next++}`,name:f.name,media_type};if(text)doc.text=raw;else{doc.data=raw.slice(raw.indexOf(',')+1);if(media_type.startsWith('image/'))doc.preview=raw;}docs.push(doc);}drawDocs();}
  $('#additem').onclick=()=>addItem();addItem();
  $('#files').onchange=e=>{addFiles(e.target.files);e.target.value='';};
  const drop=$('#drop');drop.ondragover=e=>{e.preventDefault();drop.classList.add('over');};drop.ondragleave=()=>drop.classList.remove('over');drop.ondrop=e=>{e.preventDefault();drop.classList.remove('over');addFiles(e.dataTransfer.files);};
  document.addEventListener('click',e=>{const rm=e.target.closest('[data-remove]');if(rm){docs=docs.filter(d=>d.id!==rm.dataset.remove);drawDocs();}const c=e.target.closest('[data-cite]');if(c){const t=document.getElementById('tile-'+c.dataset.cite);if(t){t.scrollIntoView({behavior:'smooth',block:'center'});t.classList.add('hit');setTimeout(()=>t.classList.remove('hit'),1600);}}});
  $('#run').onclick=async()=>{
    const items=[...document.querySelectorAll('#items .row')].map((row,n)=>{const [name,amount]=row.querySelectorAll('input');return {id:`item-${n+1}`,name:name.value.trim(),requested_cents:parseDollars(amount.value)};}).filter(i=>i.name||i.requested_cents);
    const bad=items.find(i=>!i.name||!i.requested_cents);
    if(!items.length||bad){$('#status').innerHTML='<span class="err">Each item needs a name and a dollar amount, e.g. 450 or 450.00.</span>';return;}
    if(!docs.length){$('#status').innerHTML='<span class="err">Upload at least one evidence file.</span>';return;}
    const claim={items,check_in:$('#checkin').value||undefined,check_out:$('#checkout').value||undefined,notes:$('#notes').value.trim()||undefined};
    $('#run').disabled=true;$('#status').textContent='Reviewing evidence… this can take a few minutes.';$('#result').innerHTML='';
    try{const res=await fetch('/api/pricing-review',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({claim,documents:docs.map(({preview,...d})=>d)})});
      const body=await res.json().catch(()=>({error:`Server returned ${res.status}`}));
      if(!res.ok)throw new Error(body.error||res.statusText);
      $('#result').innerHTML=renderResult(body,new Map(docs.map(d=>[d.id,d.name])));$('#status').textContent='Review complete.';
    }catch(err){$('#status').innerHTML=`<span class="err">${esc(err.message==='Failed to fetch'?'Could not reach the review server. Start it with: cd backend && python -m stayledger.pricing_demo':err.message)}</span>`;}
    finally{$('#run').disabled=false;}
  };
}
