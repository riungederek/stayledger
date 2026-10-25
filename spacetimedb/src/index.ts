import { schema, table, t, SenderError } from 'spacetimedb/server';

// Nothing containing claim data is a public table. Clients use the scoped view.
const member=table({name:'member',public:false},{identity:t.identity().primaryKey(),organization:t.string(),role:t.string()});
const snapshot=table({name:'case_snapshot',public:false},{
  key:t.string().primaryKey(),organization:t.string().index('btree'),caseId:t.string(),
  revision:t.u32(),body:t.string(),receivedAt:t.timestamp(),
});
const db=schema({member,snapshot});
export default db;

export const init=db.init(ctx=>{
  ctx.db.member.insert({identity:ctx.sender,organization:'northstar',role:'admin'});
});

export const grantAccess=db.reducer({name:'grant_access'},{identity:t.identity(),role:t.string()},(ctx,{identity,role})=>{
  const caller=ctx.db.member.identity.find(ctx.sender);
  if(!caller || caller.role!=='admin')throw new SenderError('Administrator required');
  if(identity.isEqual(ctx.sender))throw new SenderError('Cannot change administrator access');
  if(!['viewer','publisher','revoked'].includes(role))throw new SenderError('Unknown role');
  const old=ctx.db.member.identity.find(identity);
  if(old && old.organization!==caller.organization)throw new SenderError('Organization mismatch');
  const row={identity,organization:caller.organization,role};
  if(old)ctx.db.member.identity.update(row);else ctx.db.member.insert(row);
});

export const publishSnapshot=db.reducer({name:'publish_snapshot'},{organization:t.string(),caseId:t.string(),revision:t.u32(),body:t.string()},(ctx,args)=>{
  const caller=ctx.db.member.identity.find(ctx.sender);
  if(!caller || !['admin','publisher'].includes(caller.role) || caller.organization!==args.organization)
    throw new SenderError('Authorized organization publisher required');
  if(!args.caseId || args.caseId.length>80 || args.revision===0 || args.body.length>32768)
    throw new SenderError('Invalid snapshot size or revision');
  let parsed:Record<string,unknown>;
  try{parsed=JSON.parse(args.body);}catch{throw new SenderError('Invalid snapshot JSON');}
  if(!parsed || Array.isArray(parsed) || parsed.case_id!==args.caseId || parsed.revision!==args.revision)
    throw new SenderError('Snapshot identity/revision mismatch');
  // Other *_cents totals (requested, proposed) are display-only and not checked here.
  const money:Record<string,unknown>={...parsed,fees_cents:parsed.fees_cents===undefined?0:parsed.fees_cents};
  for(const name of ['agreed_cents','received_cents','fees_cents','outstanding_cents']){
    if(typeof money[name]!=='number' || !Number.isSafeInteger(money[name]) || (money[name] as number)<0)
      throw new SenderError('Invalid financial summary');
  }
  if((money.received_cents as number)+(money.fees_cents as number)+(money.outstanding_cents as number)!==money.agreed_cents)
    throw new SenderError('Financial summary does not reconcile');
  const key=JSON.stringify([args.organization,args.caseId]);
  const old=ctx.db.snapshot.key.find(key);
  if(old && old.revision>args.revision)return; // delayed delivery cannot overwrite newer state
  if(old && old.revision===args.revision){
    if(old.body!==args.body)throw new SenderError('Same revision has conflicting content');
    return; // safe retry after an acknowledgement was lost
  }
  const row={key,...args,receivedAt:ctx.timestamp};
  if(old)ctx.db.snapshot.key.update(row);else ctx.db.snapshot.insert(row);
});

export const myCases=db.view({name:'my_cases',public:true},t.array(snapshot.rowType),ctx=>{
  const caller=ctx.db.member.identity.find(ctx.sender);
  if(!caller || !['viewer','admin'].includes(caller.role))return [];
  return Array.from(ctx.db.snapshot.organization.filter(caller.organization));
});
