"""Runs a repeatable backend demonstration with no network or credentials."""
import argparse
import json
from pathlib import Path
from .domain import DomainError
from .fixtures import seed_case, evidence, EVIDENCE
from .service import Service


def run(db):
    service=Service(db)
    if service.list_cases():raise SystemExit('Use a new database path; existing records are never reset by this script.')
    seed_case(service,include_outcome=False)
    def call(actor,role,command,payload,key):
        rev=service.get('CL-1042')['case']['revision']
        return service.command(actor,role,command,'CL-1042',payload,key,rev)
    call('review-agent','evidence_agent','verify',{},'verify-1')
    call('maya','claims_manager','approve_request',{},'approval-1')
    # Arriving evidence invalidates the approved draft, even if ultimately helpful.
    call('intake','evidence_agent','add_evidence',evidence('PHOTO-NEW','inspection','sofa','new_damage','Newly supplied dated inspection corroborates sofa damage; source is still synthetic.'),'new-evidence')
    invalidated=service.get('CL-1042')['case']['approval'] is None
    call('review-agent','evidence_agent','verify',{},'verify-2')
    call('maya','claims_manager','rule_item',{'item_id':'table','decision':'exclude','reason':'Reconfirmed pre-existing scratches against the expanded evidence set.','sources':['MAINT-088']},'ruling-2')
    call('review-agent','evidence_agent','verify',{},'verify-3')
    call('maya','claims_manager','approve_request',{},'approval-2')
    call('intake','evidence_agent','add_evidence',next(e for e in EVIDENCE if e['kind']=='provider_decision'),'provider-outcome')
    call('jules','finance_reviewer','record_settlement',{'source_id':'OUTCOME-01','allocations':{'guest':20000,'platform':50000}},'settlement')
    before_cash=service.get('CL-1042')['finances']
    for bank_id,amount in (('BANK-602',20000),('BANK-619',50000)):  # no cash without an imported bank line
        service.command('bank-feed','bank_feed','import_bank_line','',{'bank_id':bank_id,'posted_on':'2026-10-27','amount_cents':amount,'currency':'USD','counterparty':'SYNTH PAYER','memo':''},'line-'+bank_id)
    call('jules','finance_reviewer','record_receipt',{'bank_id':'BANK-602','payer':'guest','amount_cents':20000,'currency':'USD'},'receipt-1')
    call('jules','finance_reviewer','record_receipt',{'bank_id':'BANK-619','payer':'platform','amount_cents':50000,'currency':'USD'},'receipt-2')
    duplicate_blocked=False
    try:call('jules','finance_reviewer','record_receipt',{'bank_id':'BANK-619','payer':'platform','amount_cents':50000,'currency':'USD'},'receipt-duplicate')
    except DomainError:duplicate_blocked=True
    service.command('learning-agent','evidence_agent','propose_policy','CL-1042',{'id':'verification-v2','changes':{'require_inventory':True}},'policy-proposal')
    seed_case(service,'CL-1043',include_inventory=False)
    report=service.command('policy-owner','policy_admin','evaluate_policy','',{'id':'verification-v2'},'policy-eval')
    service.command('policy-owner','policy_admin','activate_policy','',{'id':'verification-v2'},'policy-activate')
    new_case=service.get('CL-1043')['case']
    next_review=service.command('review-agent','evidence_agent','verify','CL-1043',{},'next-case-review',new_case['revision'])
    return {'scenario':'Synthetic property-manager recovery', 'approval_invalidated_by_new_evidence':invalidated,
            'approved_outcome_before_bank_receipts':before_cash,'final_finances':service.get('CL-1042')['finances'],
            'duplicate_receipt_blocked':duplicate_blocked,'policy_evaluation':report,
            'next_case_blockers':next_review['case']['verification']['blockers'],'integrity':service.integrity()}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--db',required=True);parser.add_argument('--report')
    args=parser.parse_args();result=run(args.db);text=json.dumps(result,indent=2)
    if args.report:Path(args.report).write_text(text,encoding='utf-8')
    print(text)
