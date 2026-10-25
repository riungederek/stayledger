import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
const html=fs.readFileSync(new URL('../build/HostMortem.html',import.meta.url),'utf8');
const code=html.match(/<script type="module">([\s\S]*?)<\/script>/)[1];
assert.doesNotMatch(code,/^import /m,'Standalone bundle must not import local modules');
const app={innerHTML:''},fields={},handlers={},stored={};
// Minimal IndexedDB holding what landing.html hands over, and a FileReader that returns data URLs.
const idb={files:[{name:'sofa.jpg',type:'image/jpeg'}]},later=fn=>Promise.resolve().then(fn);
const req=fn=>{const r={};later(()=>{r.result=fn();r.onsuccess?.();});return r;};
const indexedDB={open:()=>req(()=>({transaction:()=>({objectStore:()=>({get:k=>req(()=>idb[k]),delete:k=>{later(()=>delete idb[k]);}})})}))};
class FileReader{readAsDataURL(f){later(()=>{this.result='data:'+f.type+';base64,aGk=';this.onload();});}readAsText(f){later(()=>{this.result='';this.onload();});}}
let tick;
const context=vm.createContext({Intl,console,Date,Promise,setTimeout:()=>0,setInterval:fn=>{tick=fn;return 1;},clearInterval:()=>{},fetch:()=>new Promise(()=>{}),
  localStorage:{getItem:k=>stored[k]??null,setItem:(k,v)=>{stored[k]=v;}},
  indexedDB,FileReader,
  document:{querySelector:s=>s==='#app'?app:fields[s],getElementById:()=>null,addEventListener:(name,fn)=>{handlers[name]=fn;}}});
vm.runInContext(code,context);
const el=dataset=>({dataset,closest:sel=>{const k=sel.match(/\[data-([a-z]+)\]/)?.[1];return k&&dataset[k]!==undefined?{dataset,disabled:false}:null;}});
const click=dataset=>handlers.click({target:el(dataset)});

// Evidence attached on the landing page arrives on the New claim tab, once.
await new Promise(r=>setTimeout(r,0));
assert.match(app.innerHTML,/DOC-1/);assert.match(app.innerHTML,/sofa\.jpg/);assert.equal(idb.files,undefined,'handoff is consumed once');
click({remove:'DOC-1'});

// New claim tab: upload area and validation before any agent call.
assert.match(app.innerHTML,/Check a damage claim/);assert.match(app.innerHTML,/HostMortem/);assert.match(app.innerHTML,/href="landing\.html"/);assert.match(app.innerHTML,/Drop files or click to choose/);
assert.doesNotMatch(app.innerHTML,/Northstar|Claims desk|How it works/);
handlers.input({target:{dataset:{item:'0',f:'name'},value:'Sofa arm <repair>'}});
click({act:'run'});assert.match(app.innerHTML,/Each item needs a name and a dollar amount/);
handlers.input({target:{dataset:{item:'0',f:'amount'},value:'450'}});
click({act:'run'});assert.match(app.innerHTML,/Upload at least one evidence file/);
assert.match(app.innerHTML,/Sofa arm &lt;repair&gt;/,'typed values survive re-render, escaped');

// Review claim: the agent team animation shows while the review runs.
handlers.change({target:{id:'files',files:[{name:'tear.jpg',type:'image/jpeg'}],value:''}});await new Promise(r=>setTimeout(r,0));
click({act:'run'});assert.match(app.innerHTML,/Your agents are reviewing the claim/);
assert.match(app.innerHTML,/Evidence investigator/);assert.match(app.innerHTML,/Claims coordinator/);assert.match(app.innerHTML,/Finance agent/);
assert.match(app.innerHTML,/Reviewing DOC-2 and 1 item with the model/,'the one real task names the uploaded files');assert.match(app.innerHTML,/start after you open the case/,'only the pricing reviewer is shown working');assert.match(app.innerHTML,/Policy agent<\/b><small>Starts after the money is received/,'the policy agent is listed, waiting for the money');

// Past claims tab: samples, outcome recording, sample removal.
click({tab:'past'});assert.match(app.innerHTML,/Past claims/);assert.match(app.innerHTML,/Broken microwave tray/);assert.match(app.innerHTML,/Sample/);
assert.match(app.innerHTML,/Awaiting outcome/);
click({act:'edit',id:'EX-04'});assert.match(app.innerHTML,/Amount received/);
fields['#o-outcome']={value:'paid_guest'};fields['#o-received']={value:'abc'};
click({act:'save-outcome',id:'EX-04'});assert.match(app.innerHTML,/Enter the amount received/);
fields['#o-received']={value:'150'};click({act:'save-outcome',id:'EX-04'});
assert.equal(JSON.parse(stored['stayledger-claims-v1']).find(c=>c.id==='EX-04').received,15000,'outcome stored in integer cents');
click({act:'clear-samples'});assert.match(app.innerHTML,/No claims yet/);
console.log('PASS: bundle renders both tabs, validates a new claim before calling the agent, and records outcomes in cents.');
