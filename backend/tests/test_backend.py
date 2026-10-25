import copy
import json
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from stayledger.domain import DomainError, valuation
from stayledger.fixtures import CASE, evidence, seed_case
from stayledger.server import make_handler
from stayledger.service import Service

TEST_ROOT=None  # system temp dir; never write outside the checkout


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=TEST_ROOT);self.path=Path(self.temp.name)/'test.sqlite'
        self.s=Service(self.path);seed_case(self.s);self.key=0

    def tearDown(self):self.temp.cleanup()

    def call(self,cmd,p=None,actor=None,role=None,key=None,revision=None):
        roles={'verify':('agent','evidence_agent'),'add_evidence':('agent','evidence_agent'),
               'record_receipt':('finance','finance_reviewer'),'record_settlement':('finance','finance_reviewer')}
        a,r=roles.get(cmd,('maya','claims_manager'));self.key+=1
        rev=self.s.get('CL-1042')['case']['revision'] if revision is None else revision
        return self.s.command(actor or a,role or r,cmd,'CL-1042',p or {},key or f'test-{self.key}',rev)

    def approved(self):self.call('verify');return self.call('approve_request')

    def settled(self):
        self.approved();return self.call('record_settlement',{'source_id':'OUTCOME-01','allocations':{'guest':20000,'platform':50000}})

    def receipt(self,bank='BANK-1',payer='guest',amount=20000):
        return {'bank_id':bank,'payer':payer,'amount_cents':amount,'currency':'USD'}

    def line(self,bank_id,cents):  # no cash without an imported bank line; the feed imports, a reviewer matches
        self.key+=1
        return self.s.command('bank-feed','bank_feed','import_bank_line','',{'bank_id':bank_id,'posted_on':'2026-10-27','amount_cents':cents,
                              'currency':'USD','counterparty':'SYNTH PAYER','memo':''},f'line-{self.key}')

    def test_preexisting_item_excluded_with_citation(self):
        r=self.call('verify');v=r['case']['verification']
        self.assertTrue(v['ready']);self.assertEqual(v['proposed_cents'],90000)
        self.assertEqual(v['findings'][1]['status'],'excluded')
        self.assertIn('MAINT-088',v['findings'][1]['sources'])

    def test_approval_requires_verification(self):
        with self.assertRaises(DomainError):self.call('approve_request')

    def test_agent_cannot_approve_and_failure_is_logged(self):
        self.call('verify')
        with self.assertRaises(DomainError):self.call('approve_request',actor='agent',role='evidence_agent')
        self.assertEqual(self.s.audit()['attempts'][-1]['status'],'rejected')

    def test_segregation_of_duties(self):
        self.call('verify',actor='maya',role='claims_manager')
        with self.assertRaisesRegex(DomainError,'Requester'):self.call('approve_request')

    def test_hold_blocks_approval(self):
        self.call('verify');self.call('hold',{'held':True,'reason':'Investigating disputed timing'})
        with self.assertRaises(DomainError):self.call('approve_request')

    def test_new_evidence_invalidates_approval_and_outbox(self):
        self.approved()
        r=self.call('add_evidence',evidence('EXPERT-NEW','expert_report','sofa','preexisting'))
        self.assertIsNone(r['case']['approval']);self.assertIsNone(r['case']['verification'])
        self.assertEqual(self.s.audit()['outbox'][0]['status'],'superseded')
        r=self.call('verify');self.assertFalse(r['case']['verification']['ready'])

    def test_provider_outcome_does_not_invalidate_factual_review(self):
        original=self.approved()['case']
        result=self.call('add_evidence',evidence('OUTCOME-NEW','provider_decision'))['case']
        self.assertEqual(result['approval'],original['approval'])
        self.assertEqual(result['evidence_revision'],original['evidence_revision'])
        self.call('record_settlement',{'source_id':'OUTCOME-NEW','allocations':{'guest':20000}})

    def test_historical_ruling_stales_with_evidence_revision(self):
        self.call('add_evidence',evidence('EXPERT-NEW','expert_report','table','cause_uncertain'))
        v=self.call('verify')['case']['verification']
        self.assertEqual(v['findings'][1]['status'],'needs_review')

    def test_new_damage_assertion_with_earlier_observation_escalates(self):
        record=evidence('EARLY','inspection','sofa','new_damage')
        record['observed_at']='2026-10-16T12:00:00+00:00'
        self.call('add_evidence',record)
        result=self.call('verify')['case']['verification']
        self.assertIn('sofa:cause',result['blockers'])

    def test_stale_revision_rejected(self):
        revision=self.s.get('CL-1042')['case']['revision'];self.call('verify')
        with self.assertRaisesRegex(DomainError,'Stale'):self.call('hold',{'held':True,'reason':'test'},revision=revision)

    def test_idempotency_returns_original_result(self):
        rev=self.s.get('CL-1042')['case']['revision']
        first=self.call('verify',key='same',revision=rev)
        second=self.call('verify',key='same',revision=rev)
        self.assertEqual(first,second)
        with self.assertRaises(DomainError):self.call('verify',{'changed':True},key='same',revision=rev)

    def test_settlement_does_not_create_cash(self):
        r=self.settled();self.assertEqual(r['finances']['received_cents'],0);self.assertEqual(r['finances']['outstanding_cents'],70000)

    def test_partial_receipts_and_balanced_journal(self):
        self.settled();self.line('BANK-1',5000);self.line('BANK-2',15000);self.line('BANK-3',50000)
        self.call('record_receipt',self.receipt(amount=5000))
        self.call('record_receipt',self.receipt(bank='BANK-2',amount=15000))
        r=self.call('record_receipt',self.receipt(bank='BANK-3',payer='platform',amount=50000))
        self.assertEqual(r['finances']['outstanding_cents'],0);self.assertEqual(r['case']['status'],'reconciled')
        self.assertEqual(self.s.integrity()['receipt_journals'],'balanced')

    def test_duplicate_bank_id_cannot_post_twice(self):
        self.settled();self.line('BANK-1',5000);self.call('record_receipt',self.receipt(amount=5000))
        with self.assertRaises(DomainError):self.call('record_receipt',self.receipt(amount=5000))
        self.assertEqual(self.s.get('CL-1042')['finances']['received_cents'],5000)

    def test_overpayment_and_wrong_currency_rejected(self):
        self.settled();self.line('BANK-1',20000);self.line('BANK-OVER',20001);self.line('BANK-OUT',-1)
        for p in [self.receipt(bank='BANK-OVER',amount=20001),{**self.receipt(),'currency':'EUR'},self.receipt(bank='BANK-OUT',amount=-1),self.receipt(amount=2.5),self.receipt(amount=True)]:
            with self.assertRaises(DomainError):self.call('record_receipt',p)
        self.assertEqual(self.s.get('CL-1042')['finances']['received_cents'],0)

    def test_total_recovery_cap(self):
        self.approved()
        with self.assertRaises(DomainError):self.call('record_settlement',{'source_id':'OUTCOME-01','allocations':{'guest':50000,'platform':50000}})

    def test_wrong_route_rejected(self):
        self.approved()
        with self.assertRaises(DomainError):self.call('record_settlement',{'source_id':'OUTCOME-01','allocations':{'insurer':50000}})

    def test_post_settlement_evidence_preserves_cash_and_blocks_more(self):
        self.settled();self.line('BANK-1',20000);self.line('BANK-2',50000);self.call('record_receipt',self.receipt())
        r=self.call('add_evidence',evidence('LATE','expert_report','sofa','preexisting'))
        self.assertTrue(r['case']['needs_reassessment']);self.assertEqual(r['finances']['received_cents'],20000)
        with self.assertRaises(DomainError):self.call('record_receipt',self.receipt(bank='BANK-2',payer='platform',amount=50000))

    def test_restart_and_replay(self):
        self.settled();self.line('BANK-1',20000);self.call('record_receipt',self.receipt())
        restarted=Service(self.path)
        self.assertEqual(restarted.get('CL-1042'),self.s.get('CL-1042'))
        self.assertEqual(restarted.integrity()['projections'],'replay matches')

    def test_event_updates_blocked(self):
        with self.s.connect() as db:
            with self.assertRaises(sqlite3.IntegrityError):db.execute("UPDATE events SET type='tampered'")

    def test_projection_corruption_detected(self):
        with self.s.connect() as db:
            c=self.s.get('CL-1042')['case'];c['property']='tampered'
            db.execute('UPDATE cases SET state=? WHERE id=?',(json.dumps(c),'CL-1042'))
        with self.assertRaises(DomainError):self.s.integrity()

    def test_concurrent_receipts_at_same_revision(self):
        self.settled();self.line('BANK-1',20000);rev=self.s.get('CL-1042')['case']['revision']
        def submit(n):
            try:self.s.command('finance','finance_reviewer','record_receipt','CL-1042',self.receipt(),f'concurrent-{n}',rev);return True
            except DomainError:return False
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(submit,[1,2]))
        self.assertEqual(sum(results),1);self.assertEqual(self.s.get('CL-1042')['finances']['received_cents'],20000)

    def policy(self,cmd,p,actor='policy-owner'):
        self.key+=1
        return self.s.command(actor,'policy_admin',cmd,'',p,f'policy-{self.key}')

    def propose(self):
        return self.s.command('learner','evidence_agent','propose_policy','CL-1042',{'id':'v2','changes':{'require_inventory':True}},'propose')

    def test_policy_requires_evaluation_and_independent_activation(self):
        self.propose()
        with self.assertRaises(DomainError):self.policy('activate_policy',{'id':'v2'})
        report=self.policy('evaluate_policy',{'id':'v2'});self.assertTrue(report['passed']);self.assertEqual(len(report['results']),6)
        with self.assertRaises(DomainError):self.policy('activate_policy',{'id':'v2'},actor='learner')
        self.policy('activate_policy',{'id':'v2'})
        self.assertEqual(self.call('verify')['case']['verification']['policy_id'],'v2')

    def test_policy_cannot_weaken_hard_controls(self):
        with self.assertRaises(DomainError):self.s.command('learner','evidence_agent','propose_policy','CL-1042',{'id':'bad','changes':{'block_unresolved_cause':False}},'bad-policy')

    def test_policy_activation_invalidates_old_approved_draft(self):
        self.approved();self.propose();self.policy('evaluate_policy',{'id':'v2'});self.policy('activate_policy',{'id':'v2'})
        self.assertIsNone(self.s.get('CL-1042')['case']['approval'])
        self.assertEqual(self.s.audit()['outbox'][0]['status'],'superseded')

    def test_policy_rollback_is_evaluated(self):
        self.propose();self.policy('evaluate_policy',{'id':'v2'});self.policy('activate_policy',{'id':'v2'})
        self.policy('evaluate_policy',{'id':'verification-v1'});self.policy('rollback_policy',{'id':'verification-v1'})
        self.assertEqual(self.call('verify')['case']['verification']['policy_id'],'verification-v1')

    def test_valuation_is_explicit_scenario(self):
        r=valuation(120000,30000,10000,200000,120000)
        self.assertEqual(r['initial_scenario_cents'],80000);self.assertEqual(r['conditional_additional_cents'],30000)
        with self.assertRaises(DomainError):valuation(100,101,0,100,100)

    def test_policy_impact_changes_next_case(self):
        seed_case(self.s,'CL-1043',include_inventory=False)
        self.propose();report=self.policy('evaluate_policy',{'id':'v2'})
        changed=next(c for c in report['impact'] if c['case']=='CL-1043')
        self.assertTrue(changed['before_ready']);self.assertFalse(changed['after_ready'])
        self.policy('activate_policy',{'id':'v2'})
        self.assertEqual(self.s.audit()['policy_events'][-1]['policy_id'],'v2')

    def test_missing_evidence_drafts_request_without_sending(self):
        self.call('add_evidence',evidence('CONFLICT','expert_report','sofa','cause_uncertain'))
        self.call('verify')
        row=self.s.audit()['outbox'][-1]
        self.assertEqual(row['kind'],'evidence_request');self.assertEqual(row['status'],'draft')

    def test_bank_id_is_unique_across_cases(self):
        self.settled();self.line('BANK-1',5000);self.call('record_receipt',self.receipt(amount=5000))
        c=seed_case(self.s,'CL-1043')
        for a,r,cmd,p in [('agent','evidence_agent','verify',{}),('maya','claims_manager','approve_request',{}),
                         ('finance','finance_reviewer','record_settlement',{'source_id':'OUTCOME-01','allocations':{'guest':20000}})]:
            c=self.s.command(a,r,cmd,'CL-1043',p,'other:'+cmd,c['revision'])['case']
        with self.assertRaises(DomainError):self.s.command('finance','finance_reviewer','record_receipt','CL-1043',self.receipt(amount=5000),'other-receipt',c['revision'])
        self.assertEqual(self.s.get('CL-1043')['finances']['received_cents'],0)

    def test_insurance_route_needs_review_of_actual_policy(self):
        case=copy.deepcopy(CASE);case['route']='property_insurance'
        self.s.command('maya','claims_manager','create_case','INS-1',case,'insurance-seed')
        revision=self.s.get('INS-1')['case']['revision']
        self.s.command('agent','evidence_agent','add_evidence','INS-1',evidence('POLICY-1','policy_document'),'insurance-doc',revision)
        context={'source_id':'POLICY-1','effective_from':'2026-01-01','effective_to':'2026-12-31',
                 'insured_property':'Pacific Loft','rental_use_reviewed':True,'valuation_basis':'replacement_cost',
                 'reason':'Reviewed synthetic rental-use endorsement and stated limits. Coverage remains undetermined.',
                 'deductible_cents':10000,'limit_cents':1000000}
        rev=self.s.get('INS-1')['case']['revision']
        with self.assertRaises(DomainError):self.s.command('maya','claims_manager','review_route','INS-1',{**context,'rental_use_reviewed':False},'insurance-bad',rev)
        with self.assertRaises(DomainError):self.s.command('maya','claims_manager','review_route','INS-1',{**context,'effective_to':'2025-12-31'},'insurance-expired',rev)
        result=self.s.command('maya','claims_manager','review_route','INS-1',context,'insurance-good',rev)
        self.assertEqual(result['case']['route_review']['coverage'],'Provider determination still required')
        r=self.s.command('agent','evidence_agent','verify','INS-1',{},'insurance-check',result['case']['revision'])
        check=next(x for x in r['case']['verification']['checks'] if x['check']=='insurance_route_review')
        self.assertTrue(check['passed']);self.assertFalse(r['case']['verification']['ready'])


class HttpTests(unittest.TestCase):
    def test_authenticated_adapter_and_body_actor_spoof(self):
        with tempfile.TemporaryDirectory(dir=TEST_ROOT) as d:
            service=Service(Path(d)/'api.sqlite')
            credentials={'m'*32:{'actor':'maya','role':'claims_manager'},'a'*32:{'actor':'agent','role':'evidence_agent'}}
            server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(service,credentials))
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                def request(method,path,body=None,token=None,origin=None):
                    conn=HTTPConnection('127.0.0.1',server.server_port,timeout=5)
                    headers={'Content-Type':'application/json','Idempotency-Key':'http-test'}
                    if token:headers['Authorization']='Bearer '+token
                    if origin:headers['Origin']=origin
                    conn.request(method,path,json.dumps(body) if body is not None else None,headers)
                    response=conn.getresponse();status=response.status;data=json.loads(response.read());conn.close();return status,data
                self.assertEqual(request('GET','/cases')[0],401)
                body={'command':'create_case','case_id':'API-1','payload':CASE,'actor':'maya','role':'claims_manager'}
                self.assertEqual(request('POST','/commands',body,'a'*32)[0],409)
                self.assertEqual(request('POST','/commands',body,'m'*32,origin='https://untrusted.example')[0],403)
                self.assertEqual(request('POST','/commands',body,'m'*32)[0],200)
                self.assertEqual(request('GET','/cases/API-1',token='m'*32)[1]['case']['id'],'API-1')
            finally:server.shutdown();server.server_close();thread.join()


if __name__=='__main__':unittest.main(verbosity=2)
