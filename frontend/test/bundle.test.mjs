import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
const html=fs.readFileSync(new URL('../build/Stayledger.html',import.meta.url),'utf8');
const code=html.match(/<script type="module">([\s\S]*?)<\/script>/)[1];
assert.doesNotMatch(code,/^import /m,'Standalone bundle must not import local modules');
const app={innerHTML:''},toast={textContent:'',style:{}};
let handler;
const context=vm.createContext({Intl,structuredClone,console,setTimeout:()=>0,clearTimeout(){},localStorage:{getItem:()=>null,setItem(){}},document:{querySelector:s=>s==='#app'?app:toast,addEventListener:(name,fn)=>{handler=fn;}}});
vm.runInContext(code,context);
assert.match(app.innerHTML,/Claims desk/);assert.match(app.innerHTML,/Harbor Cottage/);assert.match(app.innerHTML,/Redwood Retreat/);
function click(action,id,source){handler({target:{closest:()=>({dataset:{action,id,source}})}});}
click('review');assert.match(app.innerHTML,/Proposed request corrected/);
click('approve');click('settle');click('receipt',undefined,'guest');click('receipt',undefined,'platform');
assert.match(app.innerHTML,/Reconciled/);assert.match(app.innerHTML,/\$700\.00/);
console.log('PASS: generated HTML compiles, renders all sample cases, and completes review, approval, settlement and receipts.');
