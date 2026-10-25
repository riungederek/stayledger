import {expect,it} from 'vitest';
import {ConnectionId} from 'spacetimedb';
import {createModuleTestHarness,TestAuth} from 'spacetimedb/server/test-utils';
import schema,* as mod from './index';
const auth=(sub:string)=>TestAuth.fromJwtPayload(JSON.stringify({iss:'stayledger-tests',sub}),new ConnectionId(1n));
const owner=auth('owner'),viewer=auth('viewer'),publisher=auth('publisher'),stranger=auth('stranger');
function setup(){const h=createModuleTestHarness(schema,mod);h.withReducerTx(owner,c=>mod.init(c,{}));return h;}
function message(revision=1){return {organization:'northstar',caseId:'CL-1',revision,body:JSON.stringify({case_id:'CL-1',revision,agreed_cents:70000,received_cents:20000,outstanding_cents:50000})};}
it('only an administrator grants access',()=>{const h=setup();expect(()=>h.withReducerTx(stranger,c=>mod.grantAccess(c,{identity:h.viewContext(viewer).sender,role:'viewer'}))).toThrow();});
it('publisher can update but viewer cannot',()=>{const h=setup();h.withReducerTx(owner,c=>mod.grantAccess(c,{identity:h.viewContext(publisher).sender,role:'publisher'}));h.withReducerTx(publisher,c=>mod.publishSnapshot(c,message()));expect(h.db.snapshot.count()).toBe(1n);expect(()=>h.withReducerTx(viewer,c=>mod.publishSnapshot(c,message(2)))).toThrow();});
it('duplicate and delayed snapshots cannot regress state',()=>{const h=setup();h.withReducerTx(owner,c=>mod.publishSnapshot(c,message(2)));h.withReducerTx(owner,c=>mod.publishSnapshot(c,message(2)));h.withReducerTx(owner,c=>mod.publishSnapshot(c,message(1)));expect([...h.db.snapshot.iter()][0].revision).toBe(2);expect(h.db.snapshot.count()).toBe(1n);});
it('same revision different content is rejected atomically',()=>{const h=setup();h.withReducerTx(owner,c=>mod.publishSnapshot(c,message()));expect(()=>h.withReducerTx(owner,c=>mod.publishSnapshot(c,{...message(),body:JSON.stringify({...JSON.parse(message().body),status:'changed'})}))).toThrow();expect([...h.db.snapshot.iter()][0].body).toBe(message().body);});
it('unauthorized views reveal no cases',()=>{const h=setup();h.withReducerTx(owner,c=>mod.publishSnapshot(c,message()));expect(mod.myCases(h.viewContext(stranger))).toEqual([]);h.withReducerTx(owner,c=>mod.grantAccess(c,{identity:h.viewContext(viewer).sender,role:'viewer'}));expect(mod.myCases(h.viewContext(viewer))).toHaveLength(1);});
it('revocation immediately removes view access',()=>{const h=setup();h.withReducerTx(owner,c=>mod.publishSnapshot(c,message()));h.withReducerTx(owner,c=>mod.grantAccess(c,{identity:h.viewContext(viewer).sender,role:'viewer'}));h.withReducerTx(owner,c=>mod.grantAccess(c,{identity:h.viewContext(viewer).sender,role:'revoked'}));expect(mod.myCases(h.viewContext(viewer))).toEqual([]);});
it('cannot publish another organization',()=>{const h=setup();expect(()=>h.withReducerTx(owner,c=>mod.publishSnapshot(c,{...message(),organization:'other'}))).toThrow();});
it('inconsistent financial summary rolls back',()=>{const h=setup();const m=message();m.body=JSON.stringify({...JSON.parse(m.body),outstanding_cents:0});expect(()=>h.withReducerTx(owner,c=>mod.publishSnapshot(c,m))).toThrow();expect(h.db.snapshot.count()).toBe(0n);});
function feeMessage(fees_cents:unknown,outstanding_cents=0){const m=message();m.body=JSON.stringify({...JSON.parse(m.body),received_cents:68500,fees_cents,outstanding_cents,requested_cents:120000});return m;}
it('snapshot with a fee reconciles; extra *_cents totals are ignored',()=>{const h=setup();h.withReducerTx(owner,c=>mod.publishSnapshot(c,feeMessage(1500)));expect(h.db.snapshot.count()).toBe(1n);});
it('fee is required to reconcile once it lowers outstanding',()=>{const h=setup();const m=message();m.body=JSON.stringify({...JSON.parse(m.body),received_cents:68500,outstanding_cents:0});expect(()=>h.withReducerTx(owner,c=>mod.publishSnapshot(c,m))).toThrow();});
it('negative or non-integer fee is rejected',()=>{for(const fee of [-1500,1.5,'1500',null]){const h=setup();expect(()=>h.withReducerTx(owner,c=>mod.publishSnapshot(c,feeMessage(fee,fee===-1500?3000:0)))).toThrow();expect(h.db.snapshot.count()).toBe(0n);}});


it('accepts actual backend demo snapshots in reverse order and reconciles final cash',async()=>{
  const {default:rows}=await import('./demo-snapshots.json');
  const h=setup();
  for(const row of [...rows].reverse())h.withReducerTx(owner,c=>mod.publishSnapshot(c,{organization:'northstar',caseId:row.case_id,revision:row.revision,body:row.body}));
  const result=mod.myCases(h.viewContext(owner));
  expect(result).toHaveLength(2);
  const claim=JSON.parse(result.find(r=>r.caseId==='CL-1042')!.body);
  expect(claim.received_cents).toBe(70000);expect(claim.outstanding_cents).toBe(0);
});
