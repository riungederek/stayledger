"""Synthetic fixtures; no real claimant data or coverage rules."""
import copy
from .domain import apply_event

CASE = {'route':'host_damage_protection','currency':'USD','property':'Pacific Loft',
        'loss_date':'2026-10-21','items':[{'id':'sofa','name':'Sofa repair','requested_cents':90000},
                                      {'id':'table','name':'Table repair','requested_cents':30000}]}


def evidence(id, kind, item=None, assertion=None, content='Synthetic source record for verification demo.'):
    return {'id':id,'kind':kind,'item_id':item,'assertion':assertion,
            'source':'Synthetic fixture / '+id,'observed_at':'2026-10-21T12:00:00+00:00','content':content}


EVIDENCE = [
 evidence('AUTH-01','authority',content='Management agreement identifies Northstar as the owner-authorized claims coordinator.'),
 evidence('SAFE-01','mitigation',content='Site checked. No active hazard or ongoing damage. Furnishings retained for inspection.'),
 evidence('INS-421','inspection','sofa','new_damage','Checkout inspection reports a new sofa tear. Compare to intact pre-arrival condition.'),
 evidence('MAINT-088','inspection','table','preexisting','Table scratches documented before this reservation.'),
 evidence('EST-204','estimate','sofa',content='Itemized upholstery repair estimate: USD 900. No payment made.'),
 evidence('EST-205','estimate','table',content='Table repair estimate: USD 300. Does not establish cause.'),
 evidence('INV-SOFA','inventory','sofa',content='Owner inventory: sofa acquired 2024, item reference SOFA-04.'),
 evidence('OUTCOME-01','provider_decision',content='SIMULATED outcome only: guest agreement USD 200 and platform reimbursement USD 500, balance unrecovered.'),
]


def benchmarks():
    base=copy.deepcopy(CASE);base['id']='clean';base['items']=base['items'][:1]
    c=apply_event(None,{'type':'case_created','payload':base,'revision':1})
    for e in EVIDENCE:
        if e.get('item_id')=='table': continue
        c=apply_event(c,{'type':'evidence_added','payload':e,'revision':c['revision']+1})
    yield c,True
    missing=copy.deepcopy(c);missing['id']='missing-authority';missing['evidence'].pop('AUTH-01');yield missing,False
    missing=copy.deepcopy(c);missing['id']='missing-estimate';missing['evidence'].pop('EST-204');yield missing,False
    missing=copy.deepcopy(c);missing['id']='missing-mitigation';missing['evidence'].pop('SAFE-01');yield missing,False
    missing=copy.deepcopy(c);missing['id']='uncertain-cause';missing['evidence'].pop('INS-421');yield missing,False
    conflict=copy.deepcopy(c);conflict['id']='conflicting-cause'
    conflict['evidence']['EXPERT-02']=evidence('EXPERT-02','expert_report','sofa','preexisting')
    yield conflict,False


def seed_case(service, case_id='CL-1042', include_inventory=True, include_outcome=True):
    s=service.command('maya','claims_manager','create_case',case_id,CASE,'seed:'+case_id)['case']
    for e in EVIDENCE:
        if e['kind']=='inventory' and not include_inventory:continue
        if e['kind']=='provider_decision' and not include_outcome:continue
        s=service.command('intake','evidence_agent','add_evidence',case_id,e,'seed:'+case_id+':'+e['id'],s['revision'])['case']
    s=service.command('maya','claims_manager','rule_item',case_id,
                      {'item_id':'table','decision':'exclude','reason':'Historical maintenance record establishes this table damage predates the stay.','sources':['MAINT-088']},
                      'rule:'+case_id,s['revision'])['case']
    return s



def settle(service, case_id, allocations, counterparties=None):
    """seed_case, verify, approve, attach DECISION-x stating the allocations, then sam records the settlement."""
    x=case_id.split('-')[-1]
    terms=', '.join(f'{p} USD {a//100}.{a%100:02d}' for p,a in sorted(allocations.items()))
    s=seed_case(service,case_id,include_outcome=False)
    for actor,role,cmd,p in (('review-agent','evidence_agent','verify',{}),('maya','claims_manager','approve_request',{}),
                             ('intake','evidence_agent','add_evidence',evidence('DECISION-'+x,'provider_decision',content='SIMULATED outcome only: '+terms+'.')),
                             ('sam','finance_reviewer','record_settlement',{'source_id':'DECISION-'+x,'allocations':allocations,
                                                                            'counterparties':counterparties or {}})):
        s=service.command(actor,role,cmd,case_id,p,f'settle:{case_id}:{cmd}',s['revision'])['case']
    return s
