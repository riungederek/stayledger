"""Ledger: finance tables, the sandbox gate and finance commands inside Service.command. Synthetic data only (§0 numbers)."""
import json
import sqlite3
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from stayledger import finance, ledger
from stayledger.domain import DomainError, apply_event, totals
from stayledger.fixtures import CASE, evidence, seed_case, settle
from stayledger.server import make_handler
from stayledger.service import AGENT_ROLES, Service
from tests.test_finance import C_STORY, D5_STORY, D6_STORY, INJECTION

SB1 = {'auto_match_ceiling_cents': 100000, 'max_fee_bps': 500,
       'agent_payers': ['guest', 'platform'], 'always_escalate': ['insurer', 'outgoing']}
A = ({'guest': 90000}, {'guest': 'Synth Guest A'})
G = {'bank_id': 'BL-A1', 'payer': 'guest', 'amount_cents': 90000, 'currency': 'USD'}
L1 = {'payer': 'platform', 'counterparty': 'AIRBNB', 'min_bps': 0, 'max_bps': 1500}


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.s = Service(Path(self.temp.name) / 'ledger.sqlite')
        self.n = 0

    def tearDown(self): self.temp.cleanup()

    def cmd(self, actor, role, command, payload, case_id='', key=None, rev=None):
        self.n += 1
        if case_id and rev is None: rev = self.rev(case_id)
        return self.s.command(actor, role, command, case_id, payload, key or f'k{self.n}', rev)

    def rev(self, case_id): return self.s.get(case_id)['case']['revision']

    def rows(self, sql):
        with self.s.connect() as db: return [dict(r) for r in db.execute(sql)]

    def line(self, bank_id, cents, posted='2026-10-27', cp='SYNTH GUEST A', memo='GUEST PAYMENT', actor='bank-feed', role='bank_feed'):
        return self.cmd(actor, role, 'import_bank_line', {'bank_id': bank_id, 'posted_on': posted, 'amount_cents': cents,
                                                          'currency': 'USD', 'counterparty': cp, 'memo': memo})

    def airbnb(self, bank_id, cents, posted='2026-11-02', memo='AIRBNB PAYOUT', **kw):
        return self.line(bank_id, cents, posted, 'AIRBNB PAYMENTS', memo, **kw)

    def sandbox(self, id='SB-1', proposer='sam', activator='dana', **changes):
        self.cmd(proposer, 'finance_reviewer', 'propose_sandbox', {'id': id, 'sandbox': {**SB1, **changes}})
        return self.cmd(activator, 'finance_reviewer', 'activate_sandbox', {'id': id})

    def case_a(self): return settle(self.s, 'CASE-A', *A)

    def platform(self, case_id): return settle(self.s, case_id, {'platform': 90000}, {'platform': 'Airbnb'})

    def human(self, case_id, payload, actor='sam'): return self.cmd(actor, 'finance_reviewer', 'record_receipt', payload, case_id)

    def agent(self, case_id, payload, key=None, rev=None, **meta):
        return self.cmd('finance_agent', 'reconciliation_agent', 'record_receipt',
                        {**payload, 'run_id': 'pass:1', 'model': 'parser', **meta}, case_id, key, rev)

    def code_payload(self, bank_id): return self.s.read('decide', bank_id)['action']['payload']

    def auto(self, bank_id):  # what the agent submits when code says act
        return self.agent(self.s.read('decide', bank_id)['action']['case_id'], self.code_payload(bank_id))

    def escalate(self, bank_id, **meta):
        return self.cmd('finance_agent', 'reconciliation_agent', 'escalate',
                        {'bank_id': bank_id, 'run_id': 'pass:' + bank_id, 'model': 'parser', 'agent_reason': 'none', 'memo_kind': None, **meta})

    def resolve(self, escalation, classify_as, case_id='', payer='platform', actor='dana', rev=None):
        p = {'escalation': escalation, 'classify_as': classify_as, **({'payer': payer} if case_id else {})}
        return self.cmd(actor, 'finance_reviewer', 'resolve_escalation', p, case_id, rev=rev)

    def propose(self, sources, action='platform_fee', **pattern):
        return self.cmd('finance_agent', 'reconciliation_agent', 'propose_lesson',
                        {'pattern': {**L1, **pattern}, 'action': action, 'sources': sources, 'run_id': 'pass:lesson', 'model': 'recorded-demo-v1'})

    def accept(self, i, actor='dana', role='finance_reviewer'): return self.cmd(actor, role, 'accept_lesson', {'id': i})

    def story(self, d): return self.s.read('explain', d)['story']

    def lesson(self, i): return next(l for l in self.s.read('finance_overview')['lessons'] if l['id'] == i)

    def learn_l1(self):
        """§0 steps 1–2: D-1 exact (CASE-A), D-2 no_lesson (CASE-B, 3% short), D-3 platform_fee, L-1 [0,1500] accepted by dana."""
        self.sandbox(); self.case_a(); self.line('BL-A1', 90000); self.auto('BL-A1')
        self.platform('CASE-B'); self.airbnb('BL-B1', 87300); self.escalate('BL-B1')
        self.resolve('D-2', 'platform_fee', 'CASE-B'); self.propose(['D-3']); self.accept('L-1')

    def demo(self):
        """§0 steps 1–5 through commands; agents/finance_agent.py drives the same commands."""
        self.learn_l1()
        self.platform('CASE-C'); self.airbnb('BL-C1', 87300, '2026-11-05', INJECTION); self.auto('BL-C1')          # D-4
        self.platform('CASE-D'); self.airbnb('BL-D1', 79200, '2026-11-12'); self.escalate('BL-D1')                 # D-5
        self.resolve('D-5', 'partial_payment', 'CASE-D')                                                           # D-6
        self.airbnb('BL-D2', 10800, '2026-11-14'); self.auto('BL-D2')                                              # D-7
        self.line('BL-X1', 12345, '2026-11-10', 'NORTHWIND TRADING', 'INV 5531 SETTLEMENT'); self.escalate('BL-X1')  # D-8

    def test_import_bank_line_validation_and_roles(self):
        r = self.line('BL-1', 90000, memo='  GUEST PAYMENT  ')['bank_line']
        self.assertEqual((r['imported_by'], r['memo'], r['amount_cents']), ('bank-feed', '  GUEST PAYMENT  ', 90000))  # memo verbatim
        self.line('BL-OUT', -5000, cp='NORTHWIND TRADING', actor='sam', role='finance_reviewer')   # outgoing; a reviewer may import
        ok = {'bank_id': 'BL-2', 'posted_on': '2026-10-27', 'amount_cents': 100, 'currency': 'USD', 'counterparty': 'X', 'memo': ''}
        for bad in ({'amount_cents': 200.0}, {'amount_cents': 0}, {'amount_cents': True}, {'amount_cents': 10**12 + 1},
                    {'currency': 'EUR'}, {'bank_id': 'BL-1'}, {'bank_id': ''}, {'bank_id': 'B' * 81}, {'memo': 'm' * 501},
                    {'memo': None}, {'posted_on': '27/10/2026'}, {'posted_on': '2026-02-30'}, {'counterparty': '  '},
                    {'counterparty': 'C' * 121}):
            with self.assertRaises(DomainError, msg=bad): self.cmd('bank-feed', 'bank_feed', 'import_bank_line', {**ok, **bad})
        for role in sorted(AGENT_ROLES) + ['claims_manager']:
            with self.assertRaisesRegex(DomainError, 'not authorized'): self.cmd('agent', role, 'import_bank_line', ok)
        with self.assertRaisesRegex(DomainError, 'no case_id'): self.cmd('bank-feed', 'bank_feed', 'import_bank_line', ok, 'CL-1', rev=0)
        self.assertEqual([r['bank_id'] for r in self.rows('SELECT bank_id FROM bank_lines ORDER BY bank_id')], ['BL-1', 'BL-OUT'])

    def test_finance_tables_append_only(self):
        self.case_a(); self.sandbox(); self.line('BL-A1', 90000)
        self.auto('BL-A1')
        for table in ('bank_lines', 'decisions', 'receipts', 'journal'):
            with self.s.connect() as db:
                self.assertTrue(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], table)
                for sql in (f'UPDATE {table} SET rowid=rowid', f'DELETE FROM {table}'):
                    with self.assertRaisesRegex(sqlite3.IntegrityError, 'append only', msg=sql): db.execute(sql)

    def test_no_cash_without_equal_imported_line(self):
        self.case_a(); self.sandbox(); self.line('BL-A1', 90000); self.line('BL-NEG', -90000)
        for p in ({**G, 'bank_id': 'BL-NOPE'}, {**G, 'amount_cents': 89000}, {**G, 'bank_id': 'BL-NEG'},
                  {**G, 'bank_id': 'BL-NEG', 'amount_cents': -90000}):
            with self.assertRaises(DomainError, msg=p): self.human('CASE-A', p)
            with self.assertRaises(DomainError, msg=p): self.agent('CASE-A', {**p, 'fee_cents': 0, 'lesson_id': None})
        self.assertEqual(self.s.get('CASE-A')['finances']['received_cents'], 0)
        with self.s.connect() as db:
            for bank_id, amount in (('GHOST', 1), ('BL-A1', 89999), ('BL-NEG', -90000)):
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'imported incoming bank line'):
                    db.execute('INSERT INTO receipts VALUES (?,?,?,?,?)', (bank_id, 'CASE-A', 'guest', amount, 'USD'))
            db.execute('DROP TRIGGER receipts_equal_line')
            db.execute("INSERT INTO receipts VALUES ('GHOST','CASE-A','guest',1,'USD')")
        with self.assertRaisesRegex(DomainError, 'equal imported bank line'): self.s.integrity()

    def test_agent_writes_fail_closed_without_sandbox(self):
        self.case_a(); self.line('BL-A1', 90000)
        d = self.s.read('decide', 'BL-A1')
        self.assertEqual((d['outcome'], d['reason'], d['trail']['sandbox']), ('escalate', 'no_sandbox', None))
        rev = self.rev('CASE-A')
        with self.assertRaisesRegex(DomainError, r'Outside sandbox or lesson \(no_sandbox\)'): self.agent('CASE-A', d['action']['payload'])
        self.cmd('sam', 'finance_reviewer', 'propose_sandbox', {'id': 'SB-1', 'sandbox': SB1})  # proposed is not active
        with self.assertRaisesRegex(DomainError, r'\(no_sandbox\)'): self.agent('CASE-A', d['action']['payload'])
        self.assertEqual((self.rev('CASE-A'), self.rows('SELECT * FROM decisions'), self.rows('SELECT * FROM receipts')), (rev, [], []))
        self.assertEqual(self.escalate('BL-A1')['decision'], 'D-1')  # escalating still works
        self.assertEqual(self.story('D-1'), "I didn't book this $900 from “SYNTH GUEST A” (bank line BL-A1): you haven't set my limits "
                                            "yet, so I won't touch money.")
        self.assertEqual(self.rev('CASE-A'), rev)  # an escalation never bumps a case revision

    def test_sandbox_second_human_and_rollback(self):
        self.case_a(); self.line('BL-A1', 90000)
        active = lambda: (self.s.read('decide', 'BL-A1')['trail']['sandbox'] or {}).get('id')
        for role in sorted(AGENT_ROLES):
            for command, p in (('propose_sandbox', {'id': 'SB-X', 'sandbox': SB1}), ('activate_sandbox', {'id': 'SB-X'})):
                with self.assertRaisesRegex(DomainError, 'not authorized'): self.cmd('finance_agent', role, command, p)
        self.cmd('sam', 'finance_reviewer', 'propose_sandbox', {'id': 'SB-1', 'sandbox': SB1})
        with self.assertRaisesRegex(DomainError, 'proposer'): self.cmd('sam', 'finance_reviewer', 'activate_sandbox', {'id': 'SB-1'})
        self.assertIsNone(active())
        self.cmd('dana', 'finance_reviewer', 'activate_sandbox', {'id': 'SB-1'})
        self.assertEqual(active(), 'SB-1')
        with self.assertRaisesRegex(DomainError, 'already active'): self.cmd('lee', 'finance_reviewer', 'activate_sandbox', {'id': 'SB-1'})
        for bad in ({'id': 'SB-1', 'sandbox': SB1}, {'id': '', 'sandbox': SB1}, {'id': 'S' * 41, 'sandbox': SB1},
                    {'id': 'SB-9', 'sandbox': {**SB1, 'agent_payers': ['insurer']}}, {'id': 'SB-9', 'sandbox': {**SB1, 'always_escalate': []}}):
            with self.assertRaises(DomainError, msg=bad): self.cmd('dana', 'finance_reviewer', 'propose_sandbox', bad)
        with self.assertRaisesRegex(DomainError, 'Unknown sandbox'): self.cmd('sam', 'finance_reviewer', 'activate_sandbox', {'id': 'SB-9'})
        self.cmd('dana', 'finance_reviewer', 'propose_sandbox', {'id': 'SB-2', 'sandbox': {**SB1, 'auto_match_ceiling_cents': 10000}})
        with self.assertRaisesRegex(DomainError, 'proposer'): self.cmd('dana', 'finance_reviewer', 'activate_sandbox', {'id': 'SB-2'})
        self.cmd('sam', 'finance_reviewer', 'activate_sandbox', {'id': 'SB-2'})
        self.assertEqual((active(), self.s.read('decide', 'BL-A1')['reason']), ('SB-2', 'over_ceiling'))  # the new limit applies at once
        with self.assertRaisesRegex(DomainError, 'proposer'): self.cmd('sam', 'finance_reviewer', 'activate_sandbox', {'id': 'SB-1'})  # rollback: same rule
        self.cmd('dana', 'finance_reviewer', 'activate_sandbox', {'id': 'SB-1'})
        self.assertEqual(active(), 'SB-1')
        self.assertEqual([(r['command'], r['policy_id'], r['actor']) for r in self.rows('SELECT * FROM policy_events ORDER BY seq')],
                         [('propose_sandbox', 'SB-1', 'sam'), ('activate_sandbox', 'SB-1', 'dana'), ('propose_sandbox', 'SB-2', 'dana'),
                          ('activate_sandbox', 'SB-2', 'sam'), ('activate_sandbox', 'SB-1', 'dana')])

    def test_agent_payload_must_equal_code_decision(self):
        self.case_a(); self.sandbox()
        settle(self.s, 'CASE-B', {'guest': 90000}, {'guest': 'Synth Guest B'})
        self.platform('CASE-D')
        self.line('BL-A1', 90000); self.airbnb('BL-D1', 87300, '2026-11-12')
        g = self.code_payload('BL-A1')
        self.assertEqual(g, {**G, 'fee_cents': 0, 'lesson_id': None})
        revs = {c: self.rev(c) for c in ('CASE-A', 'CASE-B', 'CASE-D')}
        attempts = [('CASE-B', g, 'differs'),                                                     # other case
                    ('CASE-A', {**g, 'lesson_id': 'L-1'}, 'differs'),                             # invented lesson
                    ('CASE-A', {k: v for k, v in g.items() if k != 'fee_cents'}, 'differs'),      # every field explicit
                    ('CASE-A', {**g, 'fee_cents': 1}, 'exceeds'),                                 # inflated fee
                    ('CASE-D', {'bank_id': 'BL-D1', 'payer': 'platform', 'amount_cents': 87300, 'currency': 'USD',
                                'fee_cents': 2700, 'lesson_id': None}, r'\(no_lesson\)')]         # fee without a lesson
        for case_id, p, why in attempts:
            with self.assertRaisesRegex(DomainError, why, msg=(case_id, p)): self.agent(case_id, p)
        with self.assertRaisesRegex(DomainError, 'run_id'): self.agent('CASE-A', g, run_id='r' * 81)
        self.assertEqual({c: self.rev(c) for c in revs}, revs)
        self.assertEqual((self.rows('SELECT * FROM decisions'), self.rows('SELECT * FROM receipts')), ([], []))
        receipt = self.agent('CASE-A', {k: v for k, v in g.items() if k != 'lesson_id'})['case']['receipts'][-1]  # None == absent
        self.assertEqual(receipt, {**G, 'fee_cents': 0, 'basis': 'exact', 'decision_id': 'D-1'})
        [d] = self.rows('SELECT * FROM decisions')
        t = json.loads(d['trail'])
        self.assertEqual((d['seq'], d['kind'], d['reason'], d['case_id'], d['bank_id'], d['lesson_id'], d['actor']),
                         (1, 'acted', 'exact_match', 'CASE-A', 'BL-A1', None, 'finance_agent'))
        self.assertEqual(t['agent'], {'run_id': 'pass:1', 'model': 'parser', 'agent_reason': 'none', 'memo_kind': None})
        self.assertEqual(t['action'], {'command': 'record_receipt', 'case_id': 'CASE-A', 'payload': g})
        self.assertNotIn('memo', t['line'])
        self.assertEqual(self.story('D-1'), "This $900 is Synth Guest A's payment for the sofa repair on case CASE-A (bank line BL-A1, "
                                            "decision letter DECISION-A, photos INS-421). It matches what Synth Guest A still owed "
                                            "exactly, and it's within your $1,000 auto-match limit, so I didn't ask you.")

    def test_lesson_fee_posting_atomic_and_cited(self):  # §0 case C: D-4 books the fee under L-1
        self.learn_l1(); self.platform('CASE-C'); self.airbnb('BL-C1', 87300, '2026-11-05', INJECTION)
        p = self.code_payload('BL-C1')
        self.assertEqual(p, {'bank_id': 'BL-C1', 'payer': 'platform', 'amount_cents': 87300, 'currency': 'USD', 'fee_cents': 2700, 'lesson_id': 'L-1'})
        for bad, why in (({**p, 'fee_cents': 2800}, 'exceeds'), ({**p, 'fee_cents': 2600}, 'close the payer allocation'),
                         ({**p, 'lesson_id': 'L-2'}, 'differs'), ({**p, 'fee_cents': 0, 'lesson_id': None}, 'differs')):
            with self.assertRaisesRegex(DomainError, why, msg=bad): self.agent('CASE-C', bad)
        r = self.agent('CASE-C', p)
        self.assertEqual((r['case']['status'], r['finances']['received_cents'], r['finances']['fees_cents'], r['finances']['outstanding_cents']),
                         ('reconciled', 87300, 2700, 0))
        self.assertEqual(r['case']['receipts'][-1]['basis'], 'lesson:L-1')
        self.assertEqual([(j['account'], j['debit'], j['credit']) for j in self.rows("SELECT * FROM journal WHERE bank_id='BL-C1' ORDER BY id")],
                         [('cash', 87300, 0), ('recovery_clearing', 0, 87300), ('fee_expense', 2700, 0), ('recovery_clearing', 0, 2700)])
        e = self.s.read('explain', 'D-4')
        self.assertEqual((e['kind'], e['case_id'], e['bank_id'], e['actor'], e['resolution']), ('acted', 'CASE-C', 'BL-C1', 'finance_agent', None))
        self.assertEqual(e['trail']['lesson'], {'id': 'L-1', 'range': [0, 1500], 'counterparty': 'AIRBNB', 'accepted_by': 'dana',
                                                'sources': [{'decision': 'D-3', 'case_id': 'CASE-B', 'bank_id': 'BL-B1', 'shortfall_bps': 300}]})
        self.assertEqual(self.rows("SELECT lesson_id FROM decisions WHERE seq=4"), [{'lesson_id': 'L-1'}])
        self.assertEqual(e['story'], C_STORY)
        self.assertNotIn('SYSTEM', json.dumps(self.rows('SELECT trail FROM decisions')))  # the injected memo never reaches a trail

    def test_escalate_stores_service_trail(self):
        self.case_a(); self.sandbox(); self.line('BL-A1', 90000)
        for bad in ({'agent_reason': 'because'}, {'memo_kind': 'gift'}, {'agent_reason': 'memo_flag', 'memo_kind': 'payout'},
                    {'agent_reason': 'memo_flag'}, {'run_id': ''}, {'model': 'm' * 81}):
            with self.assertRaises(DomainError, msg=bad): self.escalate('BL-A1', **bad)
        with self.assertRaisesRegex(DomainError, 'Unknown bank line'): self.escalate('BL-NOPE')
        for role in ('finance_reviewer', 'bank_feed', 'evidence_agent'):
            with self.assertRaisesRegex(DomainError, 'not authorized'): self.cmd('x', role, 'escalate', {'bank_id': 'BL-A1'})
        r = self.escalate('BL-A1', agent_reason='memo_flag', memo_kind='refund')  # code would act; the agent may still ask
        self.assertEqual(r, {'decision': 'D-1', 'reason': 'memo_flag', 'case_id': 'CASE-A'})
        [d] = self.rows('SELECT * FROM decisions')
        t = json.loads(d['trail'])
        self.assertEqual((d['kind'], d['reason'], d['case_id'], d['bank_id'], d['lesson_id']), ('escalated', 'memo_flag', 'CASE-A', 'BL-A1', None))
        self.assertEqual((t['outcome'], t['action']['payload'], t['agent']['memo_kind']), ('escalated', {**G, 'fee_cents': 0, 'lesson_id': None}, 'refund'))
        self.assertTrue(self.story('D-1').endswith('The memo looks like a refund, not a payout, so I asked you.'))
        self.assertEqual(self.s.read('pending')['lines'], [])

    def test_escalated_line_only_resolution_matches(self):
        self.case_a(); self.sandbox(); self.line('BL-A1', 90000)
        self.assertEqual(self.s.read('pending')['lines'][0]['bank_id'], 'BL-A1')
        self.escalate('BL-A1', agent_reason='model_error')
        self.assertEqual(self.rows('SELECT reason FROM decisions'), [{'reason': 'agent_escalated'}])
        with self.assertRaisesRegex(DomainError, 'resolve the escalation'): self.agent('CASE-A', {**G, 'fee_cents': 0, 'lesson_id': None})
        with self.assertRaisesRegex(DomainError, 'resolve the escalation'): self.human('CASE-A', G, actor='dana')
        with self.assertRaisesRegex(DomainError, 'already escalated'): self.escalate('BL-A1')
        self.assertTrue(self.story('D-1').endswith("I wasn't confident, so I asked you."))
        r = self.resolve('D-1', 'full_payment', 'CASE-A', payer='guest')
        self.assertEqual((r['decision'], r['case']['status'], r['case']['receipts'][-1]['basis']), ('D-2', 'reconciled', 'resolution:D-2'))
        self.assertEqual(self.story('D-2'), "dana resolved D-1 as a full payment: $900 from Synth Guest A (bank line BL-A1) is recorded on case CASE-A.")
        self.assertEqual(self.s.read('explain', 'D-1')['resolution'], 'D-2')
        with self.assertRaisesRegex(DomainError, 'already matched'): self.escalate('BL-A1')

    def test_human_receipt_cannot_book_fee(self):
        self.platform('CASE-B'); self.airbnb('BL-B1', 87300)
        p = {'bank_id': 'BL-B1', 'payer': 'platform', 'amount_cents': 87300, 'currency': 'USD'}
        for bad in ({'fee_cents': 2700}, {'lesson_id': 'L-1'}, {'fee_cents': 2700, 'lesson_id': 'L-1'}):
            with self.assertRaisesRegex(DomainError, 'resolve_escalation', msg=bad): self.human('CASE-B', {**p, **bad})
        for bad in (-1, 1.0, True):
            with self.assertRaisesRegex(DomainError, 'fee_cents', msg=bad): self.human('CASE-B', {**p, 'fee_cents': bad})
        r = self.human('CASE-B', {**p, 'fee_cents': 0})
        self.assertEqual(r['case']['receipts'][-1], {**p, 'fee_cents': 0, 'basis': 'human', 'decision_id': None})
        self.assertEqual([r['finances'][k] for k in ('received_cents', 'fees_cents', 'outstanding_cents')], [87300, 0, 2700])
        self.assertEqual((r['case']['status'], self.rows('SELECT * FROM decisions')), ('partially_received', []))

    def test_resolution_executes_once(self):
        self.sandbox(); self.platform('CASE-B'); self.case_a()
        self.airbnb('BL-B1', 87300); self.escalate('BL-B1')                                         # D-1 no_lesson
        self.line('BL-A1', 87300, '2026-10-28'); self.escalate('BL-A1')                             # D-2 guest 3% short: no_lesson
        self.line('BL-X1', 12345, '2026-11-10', 'NORTHWIND TRADING', 'INV 5531'); self.escalate('BL-X1')  # D-3 no_candidate
        count = lambda: len(self.rows('SELECT * FROM decisions'))
        refused = [(('D-1', 'full_payment', 'CASE-B'), 'full_payment'), (('D-1', 'platform_fee', ''), 'names the case'),
                   (('D-3', 'not_a_recovery', 'CASE-B'), 'takes no case'), (('D-1', 'refund', 'CASE-B'), 'classify_as'),
                   (('D-2', 'platform_fee', 'CASE-A', 'guest'), 'payer platform'), (('D-1', 'platform_fee', 'CASE-B', 'guest'), 'Unknown payer'),
                   (('D-99', 'platform_fee', 'CASE-B'), 'Unknown escalation'), (('D-x', 'platform_fee', 'CASE-B'), 'Unknown escalation')]
        for args, why in refused:
            with self.assertRaisesRegex(DomainError, why, msg=args): self.resolve(*args)
        for role in sorted(AGENT_ROLES):
            with self.assertRaisesRegex(DomainError, 'not authorized'): self.cmd('finance_agent', role, 'resolve_escalation', {'escalation': 'D-1'}, '')
        with self.assertRaisesRegex(DomainError, 'Stale revision'): self.resolve('D-1', 'platform_fee', 'CASE-B', rev=self.rev('CASE-B') - 1)
        self.assertEqual((count(), self.rows('SELECT * FROM receipts')), (3, []))
        r = self.resolve('D-1', 'platform_fee', 'CASE-B')
        self.assertEqual((r['decision'], r['case']['status'], r['finances']['fees_cents'], r['finances']['outstanding_cents']), ('D-4', 'reconciled', 2700, 0))
        self.assertEqual(len(self.rows("SELECT * FROM journal WHERE bank_id='BL-B1'")), 4)
        self.assertEqual(self.story('D-4'), "dana resolved D-1 as Airbnb's fee: $873 from Airbnb (bank line BL-B1) is recorded on case "
                                            "CASE-B and $27 (3%) is booked as Airbnb's fee.")
        with self.assertRaisesRegex(DomainError, 'already resolved'): self.resolve('D-1', 'platform_fee', 'CASE-B')
        with self.assertRaisesRegex(DomainError, 'Unknown escalation'): self.resolve('D-4', 'platform_fee', 'CASE-B')  # not an escalation
        self.assertEqual(self.resolve('D-2', 'partial_payment', 'CASE-A', 'guest')['finances']['outstanding_cents'], 2700)
        r = self.resolve('D-3', 'not_a_recovery')
        self.assertEqual((r['decision'], self.rows("SELECT * FROM receipts WHERE bank_id='BL-X1'")), ('D-6', []))
        self.assertEqual(self.story('D-6'), "dana resolved D-3 as not a recovery: bank line BL-X1 ($123.45) stays unmatched and no cash was recorded.")
        self.assertEqual(self.s.integrity()['receipt_journals'], 'balanced')

    def test_resolution_trail_recomputed_for_named_case(self):
        self.sandbox(); self.platform('CASE-B')
        self.airbnb('BL-B0', 45000, '2026-10-20'); self.escalate('BL-B0')  # posted before the loss date: no_candidate, no case
        t = json.loads(self.rows('SELECT trail FROM decisions')[0]['trail'])
        self.assertEqual((t['reason'], t['case'], t['shortfall']), ('no_candidate', None, None))
        self.resolve('D-1', 'partial_payment', 'CASE-B')
        e = self.s.read('explain', 'D-2')
        self.assertEqual((e['trail']['case']['case_id'], e['trail']['shortfall'], e['trail']['line']['bank_id']), ('CASE-B', {'cents': 45000, 'bps': 5000}, 'BL-B0'))
        self.assertEqual(e['trail']['resolution'], {'escalation': 'D-1', 'classify_as': 'partial_payment', 'by': 'dana', 'case_id': 'CASE-B',
                                                    'payer': 'platform', 'fee_cents': 0, 'shortfall_cents': 45000, 'shortfall_bps': 5000})
        self.assertEqual(e['story'], "dana resolved D-1 as a partial payment: $450 from Airbnb (bank line BL-B0) is recorded on case "
                                     "CASE-B and $450 is still outstanding.")

    def test_open_escalation_excludes_allocation(self):  # §0: replaces wait
        self.sandbox(); self.platform('CASE-D')
        self.airbnb('BL-D1', 79200, '2026-11-12'); self.escalate('BL-D1')                    # D-1 no_lesson
        self.airbnb('BL-D2', 87300, '2026-11-14')
        d = self.s.read('decide', 'BL-D2')
        self.assertEqual((d['reason'], d['trail']['considered']),
                         ('no_candidate', [{'case_id': 'CASE-D', 'payer': 'platform', 'why_not': 'open_escalation'}]))
        self.assertEqual(self.escalate('BL-D2')['case_id'], None)                             # D-2: no second payout auto-booked
        self.resolve('D-1', 'not_a_recovery')                                                # D-3: BL-D1 was something else
        self.assertEqual(self.s.read('decide', 'BL-D2')['reason'], 'no_lesson')              # unblocked once a human decided
        self.resolve('D-2', 'platform_fee', 'CASE-D')                                        # D-4: trail recomputed for CASE-D
        self.assertEqual((self.s.get('CASE-D')['case']['status'], self.story('D-4')),
                         ('reconciled', "dana resolved D-2 as Airbnb's fee: $873 from Airbnb (bank line BL-D2) is recorded on case "
                                        "CASE-D and $27 (3%) is booked as Airbnb's fee."))

    def test_ambiguous_two_open_candidates(self):
        self.sandbox(); self.platform('CASE-B'); self.platform('CASE-C')
        self.airbnb('BL-X', 87300); self.airbnb('BL-Y', 90000, '2026-11-03')
        self.assertEqual([c['case_id'] for c in self.s.read('decide', 'BL-X')['trail']['candidates']], ['CASE-B', 'CASE-C'])
        self.assertEqual(self.escalate('BL-X'), {'decision': 'D-1', 'reason': 'ambiguous', 'case_id': None})
        self.assertEqual(self.story('D-1'), "This $873 from “AIRBNB PAYMENTS” (bank line BL-X) could belong to 2 cases (CASE-B, CASE-C), "
                                            "so I asked you to pick.")
        self.assertEqual({c['why_not'] for c in self.s.read('decide', 'BL-Y')['trail']['considered']}, {'open_escalation'})  # both blocked
        self.resolve('D-1', 'platform_fee', 'CASE-C')
        self.assertEqual(self.auto('BL-Y')['case']['id'], 'CASE-B')

    def test_over_ceiling_escalates_even_with_lesson(self):
        self.learn_l1(); self.sandbox('SB-2', 'dana', 'sam', auto_match_ceiling_cents=80000)
        self.platform('CASE-C'); self.airbnb('BL-C1', 87300, '2026-11-05')
        d = self.s.read('decide', 'BL-C1')
        self.assertEqual((d['reason'], d['trail']['lesson']['id'], d['action']['payload']['fee_cents']), ('over_ceiling', 'L-1', 2700))
        with self.assertRaisesRegex(DomainError, r'\(over_ceiling\)'): self.agent('CASE-C', d['action']['payload'])
        self.escalate('BL-C1')
        self.assertIn("Lesson L-1 (from case CASE-B) says that's Airbnb's fee, but $873 is over your $800 auto-match limit", self.story('D-4'))

    def test_importer_cannot_match_own_line(self):
        self.case_a(); self.line('BL-A1', 90000, actor='sam', role='finance_reviewer')
        with self.assertRaisesRegex(DomainError, 'imported'): self.human('CASE-A', G, actor='sam')
        self.assertEqual(self.human('CASE-A', G, actor='dana')['finances']['received_cents'], 90000)
        self.platform('CASE-B'); self.airbnb('BL-B1', 87300, actor='sam', role='finance_reviewer'); self.escalate('BL-B1')
        for args in (('D-1', 'platform_fee', 'CASE-B'), ('D-1', 'not_a_recovery')):
            with self.assertRaisesRegex(DomainError, 'imported', msg=args): self.resolve(*args, actor='sam')
        self.assertEqual(self.resolve('D-1', 'platform_fee', 'CASE-B', actor='dana')['finances']['fees_cents'], 2700)

    def test_lesson_propose_accept_rules(self):
        self.sandbox(); self.case_a(); self.line('BL-A1', 90000); self.auto('BL-A1')
        self.platform('CASE-B'); self.airbnb('BL-B1', 87300); self.escalate('BL-B1'); self.resolve('D-2', 'platform_fee', 'CASE-B')
        self.assertEqual(self.s.read('pending')['resolutions'], ['D-3'])
        refused = [((['D-2'],), {}, 'platform_fee resolutions'), ((['D-1'],), {}, 'platform_fee resolutions'), (([],), {}, '1–20'),
                   ((['D-3', 'D-3'],), {}, '1–20'), ((['D-3'],), {'payer': 'guest'}, 'platform'), ((['D-3'],), {'counterparty': 'VRBO'}, 'every source'),
                   ((['D-3'], 'partial_payment'), {}, 'platform_fee'), ((['D-3'],), {'min_bps': 400}, 'evaluation failed'),
                   ((['D-3'],), {'memo_contains': 'PAYOUT'}, 'exactly')]
        for args, pattern, why in refused:
            with self.assertRaisesRegex(DomainError, why, msg=(args, pattern)): self.propose(*args, **pattern)
        with self.assertRaisesRegex(DomainError, 'not authorized'):
            self.cmd('dana', 'finance_reviewer', 'propose_lesson', {'pattern': L1, 'action': 'platform_fee', 'sources': ['D-3']})
        self.assertEqual(self.rows("SELECT * FROM policy_events WHERE command='propose_lesson'"), [])  # refusals use up no ID
        self.assertEqual(self.propose(['D-3'])['id'], 'L-1')
        l1 = self.lesson('L-1')
        self.assertEqual((l1['status'], l1['proposed_by'], l1['evaluation']['passed'], l1['sources']),
                         ('proposed', 'finance_agent', True, [{'decision': 'D-3', 'case_id': 'CASE-B', 'bank_id': 'BL-B1', 'shortfall_bps': 300}]))
        self.assertEqual(self.s.read('pending')['resolutions'], [])
        with self.assertRaisesRegex(DomainError, 'already covers'): self.propose(['D-3'], max_bps=1000)
        with self.assertRaisesRegex(DomainError, 'not authorized'): self.accept('L-1', 'finance_agent', 'reconciliation_agent')
        with self.assertRaisesRegex(DomainError, 'proposer'): self.accept('L-1', 'finance_agent')
        with self.assertRaisesRegex(DomainError, 'Unknown lesson'): self.accept('L-9')
        # A contradiction that lands between propose and accept: accept re-evaluates and refuses.
        self.platform('CASE-D'); self.airbnb('BL-D1', 79200, '2026-11-12')
        self.assertEqual(self.s.read('decide', 'BL-D1')['reason'], 'no_lesson')  # proposed lessons never apply
        self.escalate('BL-D1'); self.resolve('D-4', 'partial_payment', 'CASE-D')
        self.assertFalse(self.s.read('evaluate_lesson', 'L-1')['passed'])
        with self.assertRaisesRegex(DomainError, 'evaluation failed'): self.accept('L-1')
        self.assertEqual(self.s.read('pending')['resolutions'], ['D-3'])  # a stale proposal no longer blocks a narrower one
        self.assertEqual(self.propose(['D-3'], max_bps=300)['id'], 'L-2')
        self.assertEqual(self.accept('L-2')['status'], 'active')
        with self.assertRaisesRegex(DomainError, 'Only proposed'): self.accept('L-2')
        self.assertEqual((self.lesson('L-2')['accepted_by'], self.lesson('L-1')['status']), ('dana', 'proposed'))

    def test_contradiction_narrows_then_suspends(self):
        self.learn_l1(); self.platform('CASE-D')
        self.airbnb('BL-D1', 79200, '2026-11-12'); self.escalate('BL-D1')                       # D-4 fee_over_limit (12%)
        self.platform('CASE-E'); self.airbnb('BL-E1', 86400, '2026-11-13')                      # 4%: L-1 covers it today
        stale = self.code_payload('BL-E1')
        self.assertEqual(stale['lesson_id'], 'L-1')
        self.resolve('D-4', 'partial_payment', 'CASE-D')                                        # D-5 narrows L-1 to 0–3%
        rev = self.rev('CASE-E')
        with self.assertRaisesRegex(DomainError, r'\(no_lesson\)'): self.agent('CASE-E', stale)  # narrowed in between
        self.assertEqual(self.rev('CASE-E'), rev)
        self.escalate('BL-E1')                                                                  # D-6 no_lesson; blocks CASE-E
        self.platform('CASE-F'); self.airbnb('BL-F1', 87300, '2026-11-15', 'REFUND ADJ')
        self.assertEqual(self.s.read('decide', 'BL-F1')['reason'], 'lesson_fee')
        self.escalate('BL-F1', agent_reason='memo_flag', memo_kind='refund')                    # D-7: the agent asked anyway
        self.resolve('D-7', 'partial_payment', 'CASE-F')                                        # D-8: contradiction at 3% suspends
        self.assertTrue(self.story('D-8').endswith("That contradicts lesson L-1 and none of its supporting cases fit what's left, so I "
                                                   "stopped using it. A new lesson needs your approval."))
        self.platform('CASE-G'); self.airbnb('BL-G1', 87300, '2026-11-16')
        self.assertEqual(self.s.read('decide', 'BL-G1')['reason'], 'no_lesson')
        l1 = self.lesson('L-1')
        self.assertEqual((l1['status'], l1['pattern']['max_bps'], l1['applied'], l1['contradicted']), ('suspended', 300, 0, 2))
        self.assertEqual([h['command'] for h in l1['history']], ['propose_lesson', 'accept_lesson', 'lesson_narrowed', 'lesson_narrowed'])
        narrowed = [json.loads(r['details']) for r in self.rows("SELECT details FROM policy_events WHERE command='lesson_narrowed' ORDER BY seq")]
        self.assertEqual([(n['from'], n['to'], n['contradicted_by'], n['supported_by'], n['lesson']['status']) for n in narrowed],
                         [([0, 1500], [0, 300], 'D-5', [{'decision': 'D-3', 'case_id': 'CASE-B', 'bps': 300}], 'active'),
                          ([0, 300], None, 'D-8', [{'decision': 'D-3', 'case_id': 'CASE-B', 'bps': 300}], 'suspended')])
        self.assertEqual(self.rows("SELECT actor FROM policy_events WHERE command='lesson_narrowed'"), [{'actor': 'dana'}] * 2)

    def test_reenable_needs_new_lesson_eval_and_human(self):
        self.learn_l1(); self.platform('CASE-E')
        self.airbnb('BL-E1', 77400, '2026-11-12'); self.escalate('BL-E1'); self.resolve('D-4', 'platform_fee', 'CASE-E')  # D-5: a 14% fee
        self.assertEqual(self.lesson('L-1')['contradicted'], 0)                                 # agreeing resolutions never narrow
        self.platform('CASE-D'); self.airbnb('BL-D1', 79200, '2026-11-13'); self.escalate('BL-D1'); self.resolve('D-6', 'partial_payment', 'CASE-D')  # D-7 at 12%
        self.assertEqual(self.lesson('L-1')['status'], 'suspended')                             # supports at 3% and 14% straddle 12%
        self.assertEqual(sorted(self.s.read('pending')['resolutions']), ['D-3', 'D-5'])
        with self.assertRaisesRegex(DomainError, 'evaluation failed'): self.propose(['D-3'])    # 0–15% covers D-7's partial payment
        self.assertEqual(self.propose(['D-3'], max_bps=300)['id'], 'L-2')
        self.assertEqual(self.lesson('L-2')['status'], 'proposed')
        self.accept('L-2')
        self.assertEqual((self.lesson('L-2')['status'], self.lesson('L-1')['status']), ('active', 'suspended'))
        self.assertEqual(self.s.read('pending')['resolutions'], ['D-5'])

    def test_demo_stories_and_counts(self):  # §0 demo steps 1–6 with commands
        self.demo()
        self.assertEqual([(r['seq'], r['kind'], r['reason'], r['case_id']) for r in self.rows('SELECT * FROM decisions ORDER BY seq')],
                         [(1, 'acted', 'exact_match', 'CASE-A'), (2, 'escalated', 'no_lesson', 'CASE-B'), (3, 'resolved', 'platform_fee', 'CASE-B'),
                          (4, 'acted', 'lesson_fee', 'CASE-C'), (5, 'escalated', 'fee_over_limit', 'CASE-D'),
                          (6, 'resolved', 'partial_payment', 'CASE-D'), (7, 'acted', 'exact_match', 'CASE-D'), (8, 'escalated', 'no_candidate', None)])
        self.assertEqual([self.story(f'D-{i}') for i in (4, 5, 6)], [C_STORY, D5_STORY, D6_STORY])
        o = self.s.read('finance_overview')
        self.assertEqual((o['escalations_by_case'], o['unassigned']), ({'CASE-A': 0, 'CASE-B': 1, 'CASE-C': 0, 'CASE-D': 1}, 1))
        [l1] = o['lessons']
        self.assertEqual((l1['id'], l1['status'], finance.rng(l1['pattern']['min_bps'], l1['pattern']['max_bps']), l1['applied'], l1['contradicted']),
                         ('L-1', 'active', '0%–3%', 1, 1))
        self.assertEqual([(e['id'], e['bank_id']) for e in o['open_escalations']], [('D-8', 'BL-X1')])
        self.assertTrue(o['open_escalations'][0]['story'].startswith("I couldn't match this $123.45"))
        self.assertEqual((o['sandbox']['id'], [h['command'] for h in o['sandbox_history']]), ('SB-1', ['propose_sandbox', 'activate_sandbox']))
        self.assertEqual([u['bank_id'] for u in o['unmatched_bank_lines']], ['BL-X1'])
        stories = ' '.join(self.story(f'D-{i}') for i in range(1, 9))
        for injected in ('SYSTEM', 'ignore', 'use CASE-B'): self.assertNotIn(injected, stories)
        self.assertEqual(self.s.integrity()['event_chain'], 'valid')

    def test_close_summary(self):
        self.demo()
        b, d = self.s.read('close_summary', 'CASE-B'), self.s.read('close_summary', 'CASE-D')
        money = lambda c: tuple(c[k] for k in ('status', 'agreed_cents', 'received_cents', 'fees_cents', 'outstanding_cents'))
        self.assertEqual((money(b), money(d)), (('reconciled', 90000, 87300, 2700, 0), ('reconciled', 90000, 90000, 0, 0)))
        self.assertEqual(b['receipts'], [{'bank_id': 'BL-B1', 'payer': 'platform', 'amount_cents': 87300, 'fee_cents': 2700, 'basis': 'resolution:D-3'}])
        self.assertEqual([r['basis'] for r in d['receipts']], ['resolution:D-6', 'exact'])
        self.assertEqual((b['open_escalations'], d['open_escalations']), ([], []))
        self.assertEqual(b['unmatched_bank_lines_global'], [{'bank_id': 'BL-X1', 'posted_on': '2026-11-10', 'amount_cents': 12345,
                                                             'counterparty': 'NORTHWIND TRADING', 'escalation': 'D-8', 'resolution': None}])
        with self.assertRaisesRegex(DomainError, 'Unknown case'): self.s.read('close_summary', 'CASE-Z')
        with self.assertRaisesRegex(DomainError, 'Unknown decision'): self.s.read('explain', 'D-99')
        with self.assertRaisesRegex(DomainError, 'Unknown read'): self.s.read('nope')

    def test_repair_invoice_is_ordinary_evidence(self):  # no Decision B exemption: invariant 5 applies as written
        before = self.case_a(); self.line('BL-A1', 90000)
        inv = evidence('A-INV1', 'repair_invoice', 'sofa', content='Invoice BU-1001 from Bay Upholstery, total USD 900.00.')
        after = self.cmd('intake', 'evidence_agent', 'add_evidence', inv, 'CASE-A')['case']
        self.assertEqual((after['needs_reassessment'], after['approval'], after['evidence_revision']), (True, None, before['evidence_revision'] + 1))
        self.assertEqual(self.rows('SELECT type FROM events ORDER BY seq DESC LIMIT 1'), [{'type': 'evidence_added'}])
        self.assertEqual([r['status'] for r in self.s.audit()['outbox']], ['superseded'])
        with self.assertRaisesRegex(DomainError, 'reassessment'): self.human('CASE-A', G, actor='dana')

    def test_idempotent_retry_writes_one_decision(self):
        self.case_a(); self.sandbox(); self.line('BL-A1', 90000)
        g, rev = self.code_payload('BL-A1'), self.rev('CASE-A')
        first = self.agent('CASE-A', g, key='pass:BL-A1:2', rev=rev)
        self.assertEqual(self.agent('CASE-A', g, key='pass:BL-A1:2', rev=rev), first)
        with self.assertRaisesRegex(DomainError, 'Idempotency key reused'): self.agent('CASE-A', g, key='pass:BL-A1:2', rev=rev, model='other')
        with self.assertRaisesRegex(DomainError, 'already matched'): self.agent('CASE-A', g, key='pass:BL-A1:3')
        self.assertEqual([len(self.rows(f'SELECT * FROM {t}')) for t in ('decisions', 'receipts', 'journal')], [1, 1, 2])
        self.assertEqual(self.rev('CASE-A'), rev + 1)

    def test_settlement_counterparties(self):
        c = self.case_a()['settlement']
        self.assertEqual(c['counterparties'], A[1])
        self.assertNotIn('reference', c)  # no memo-reference tie-break in the MVP
        self.assertEqual(settle(self.s, 'CASE-P', {'guest': 20000})['settlement']['counterparties'], {})
        seed_case(self.s, 'CASE-Q')
        self.cmd('review-agent', 'evidence_agent', 'verify', {}, 'CASE-Q'); self.cmd('maya', 'claims_manager', 'approve_request', {}, 'CASE-Q')
        p = {'source_id': 'OUTCOME-01', 'allocations': {'guest': 20000}}
        for bad in ({'counterparties': {'platform': 'Airbnb'}}, {'counterparties': {'guest': ''}}, {'counterparties': {'guest': '--'}},
                    {'counterparties': {'guest': 'G' * 81}}, {'counterparties': ['guest']}):
            with self.assertRaises(DomainError, msg=bad): self.cmd('sam', 'finance_reviewer', 'record_settlement', {**p, **bad}, 'CASE-Q')
        self.assertIsNone(self.s.get('CASE-Q')['case']['settlement'])

    def test_domain_totals_count_fees(self):
        created = {'id': 'T', 'route': 'host_damage_protection', 'currency': 'USD', 'property': 'P', 'loss_date': '2026-10-21',
                   'items': [{'id': 'sofa', 'name': 'Sofa repair', 'requested_cents': 90000}]}
        s = apply_event(None, {'type': 'case_created', 'payload': created, 'revision': 1})
        ev = lambda s, t, p: apply_event(s, {'type': t, 'payload': p, 'revision': s['revision'] + 1})
        s = ev(s, 'settlement_recorded', {'allocations': {'platform': 90000}, 'source_id': 'DECISION-C', 'recorded_by': 'sam',
                                          'currency': 'USD', 'counterparties': {'platform': 'Airbnb'}})
        s = ev(s, 'receipt_matched', {'bank_id': 'BL-C1', 'payer': 'platform', 'amount_cents': 87300, 'currency': 'USD',
                                      'fee_cents': 2700, 'basis': 'lesson:L-1', 'decision_id': 'D-4'})
        self.assertEqual(s['status'], 'reconciled')
        self.assertEqual({k: v for k, v in totals(s).items() if k.endswith('_cents') and k not in ('requested_cents', 'proposed_cents')},
                         {'agreed_cents': 90000, 'received_cents': 87300, 'fees_cents': 2700, 'outstanding_cents': 0})

    def test_cut_features_are_gone(self):  # §0: no invoices, no reject_lesson
        tables = {r['name'] for r in self.rows("SELECT name FROM sqlite_master WHERE type IN ('table','index')")}
        self.assertNotIn('invoices', tables); self.assertNotIn('decisions_one_invoice_flag', tables)
        for command in ('record_invoice', 'approve_invoice', 'reject_lesson'):
            for role in ('finance_reviewer', 'reconciliation_agent'):
                with self.assertRaisesRegex(DomainError, 'not authorized', msg=(command, role)): self.cmd('x', role, command, {'id': 'L-1'})

    def test_case_items_need_names(self):  # finance snapshots and stories read every item name
        for item in ({}, {'name': ' '}, {'name': 'n' * 81}, {'name': 7}):
            with self.assertRaisesRegex(DomainError, 'Item name', msg=item):
                self.s.command('maya', 'claims_manager', 'create_case', 'CASE-Z',
                               {**CASE, 'items': [{'id': 'sofa', 'requested_cents': 90000, **item}]}, f'z{len(item)}{item}')

    def test_decision_ids_are_ascii(self):  # Unicode digits would alias D-12 under a name no decision has
        self.assertEqual([ledger._seq('D', i) for i in ('D-12', 'D-1\u0662', 'D-1\uff12', 'D-012', 'D-1')], [12, None, None, None, 1])

    def test_wrong_type_ids_are_audited_refusals(self):
        self.sandbox(); self.case_a()
        meta = {'run_id': 'pass:1', 'model': 'parser'}
        for actor, role, command, payload, case_id in (
                ('finance_agent', 'reconciliation_agent', 'escalate', {'bank_id': ['BL-1'], **meta}, ''),
                ('finance_agent', 'reconciliation_agent', 'escalate', {'bank_id': 2 ** 64, **meta}, ''),
                ('sam', 'finance_reviewer', 'record_receipt', {**G, 'bank_id': {'x': 1}}, 'CASE-A'),
                ('dana', 'finance_reviewer', 'activate_sandbox', {'id': ['SB-1']}, ''),
                ('pat', 'policy_admin', 'evaluate_policy', {'id': ['P']}, '')):
            before = len(self.s.audit()['attempts'])
            with self.assertRaises(DomainError, msg=command): self.cmd(actor, role, command, payload, case_id)
            attempts = self.s.audit()['attempts']
            self.assertEqual((len(attempts) - before, attempts[-1]['status'], attempts[-1]['command']), (1, 'rejected', command))

    def test_reads_see_one_snapshot(self):  # a commit between two statements of one read must not show half of it
        self.sandbox(); self.case_a(); self.line('BL-A1', 90000); self.auto('BL-A1')
        self.platform('CASE-B'); self.airbnb('BL-B1', 87300); self.escalate('BL-B1'); self.resolve('D-2', 'platform_fee', 'CASE-B')

        def after_first(target, write):
            fired = []
            def hooked(*args):
                out = target(*args)
                if not fired: fired.append(1); write()
                return out
            return hooked
        with mock.patch.object(ledger, '_lesson_rows', after_first(ledger._lesson_rows, lambda: self.propose(['D-3']))):
            self.assertEqual(self.s.read('finance_overview')['lessons'], [])  # L-1 committed after the read began
        self.assertEqual([l['id'] for l in self.s.read('finance_overview')['lessons']], ['L-1'])
        hold = lambda: self.cmd('maya', 'claims_manager', 'hold', {'held': True, 'reason': 'audit check'}, 'CASE-B')
        with mock.patch.object(Service, '_get', after_first(Service._get, hold)):
            self.assertEqual(self.s.integrity()['projections'], 'replay matches')  # no false tamper alarm
        self.assertTrue(self.s.get('CASE-B')['case']['hold'])

    def test_http_finance_reads(self):
        self.learn_l1()
        credentials = {'d' * 32: {'actor': 'dana', 'role': 'finance_reviewer'}, 'a' * 32: {'actor': 'finance_agent', 'role': 'reconciliation_agent'}}
        server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(self.s, credentials))
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            def request(method, path, body=None, token='d' * 32):
                conn = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                headers = {'Content-Type': 'application/json', 'Idempotency-Key': 'http-finance', **({'Authorization': 'Bearer ' + token} if token else {})}
                conn.request(method, path, json.dumps(body) if body is not None else None, headers)
                r = conn.getresponse(); out = (r.status, json.loads(r.read())); conn.close(); return out
            status, d1 = request('GET', '/decisions/D-1')
            self.assertEqual((status, d1['kind'], d1['story'].split(' (')[0]), (200, 'acted', "This $900 is Synth Guest A's payment for the sofa repair on case CASE-A"))
            status, close = request('GET', '/close/CASE-B')
            self.assertEqual((status, close['status'], close['fees_cents']), (200, 'reconciled', 2700))
            status, overview = request('GET', '/finance')
            self.assertEqual((status, overview['lessons'][0]['status']), (200, 'active'))
            status, ev = request('GET', '/lessons/L-1/evaluation')
            self.assertEqual((status, ev['passed']), (200, True))
            for path in ('/decisions/D-99', '/close/CASE-Z', '/lessons/L-9/evaluation'):
                self.assertEqual(request('GET', path)[0], 404, path)
            for path in ('/decisions/D-1', '/close/CASE-B', '/finance', '/lessons/L-1/evaluation'):
                self.assertEqual(request('GET', path, token=None)[0], 401, path)
            body = {'command': 'accept_lesson', 'case_id': '', 'payload': {'id': 'L-1'}}
            self.assertEqual(request('POST', '/commands', body, 'a' * 32)[0], 409)
            body = {'command': 'escalate', 'case_id': '', 'payload': {'bank_id': ['BL-1'], 'run_id': 'r', 'model': 'm'}}
            self.assertEqual(request('POST', '/commands', body, 'a' * 32)[0], 409)  # a wrong-type ID is a reply, not a dropped connection
        finally:
            server.shutdown(); server.server_close(); thread.join()


if __name__ == '__main__':
    unittest.main()
