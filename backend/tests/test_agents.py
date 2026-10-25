import tempfile
import unittest
from pathlib import Path
from unittest import mock
from stayledger.agents import AGENTS, AgentRun, Citation, Proposal
from stayledger.domain import DomainError
from stayledger.fixtures import seed_case, settle
from stayledger.service import AGENT_ROLES, HUMAN_ONLY, ROLES, Service

# Literal on purpose: adding a human-only command means adding it here and to HUMAN_ONLY.
HUMAN_ONLY_COMMANDS = {'approve_request', 'record_settlement', 'activate_policy', 'rollback_policy', 'evaluate_policy',
                       'import_bank_line', 'resolve_escalation', 'accept_lesson', 'propose_sandbox', 'activate_sandbox',
                       'approve_message', 'record_reply', 'respond'}
SB1 = {'auto_match_ceiling_cents': 50000, 'max_fee_bps': 500,
       'agent_payers': ['guest', 'platform'], 'always_escalate': ['insurer', 'outgoing']}


class AgentContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.service = Service(Path(self.temp.name) / 'agents.sqlite')
        seed_case(self.service, include_outcome=False)

    def tearDown(self): self.temp.cleanup()

    def run_for(self, name, **kw): return AgentRun(self.service, AGENTS[name], **kw)

    def verify_proposal(self, revision, citations=()):
        return Proposal('CL-1042', revision, 'verify', {}, 'Re-check gates after historical ruling', citations)

    def test_agent_commands_stay_inside_their_service_role(self):
        for spec in AGENTS.values():
            self.assertIn(spec.role, ROLES)
            self.assertLessEqual(spec.commands, ROLES[spec.role])

    def test_agents_never_hold_human_only_commands(self):
        self.assertEqual(len(HUMAN_ONLY_COMMANDS), 13)
        self.assertLessEqual(HUMAN_ONLY_COMMANDS, HUMAN_ONLY)
        for spec in AGENTS.values():
            self.assertIn(spec.role, AGENT_ROLES, spec.name)
            self.assertFalse(spec.commands & HUMAN_ONLY, spec.name)
        for role in AGENT_ROLES:
            self.assertFalse(ROLES[role] & HUMAN_ONLY, role)

    def test_service_refuses_human_only_even_if_roles_misconfigured(self):
        revision = self.service.get('CL-1042')['case']['revision']
        with mock.patch.dict(ROLES, {r: ROLES[r] | HUMAN_ONLY for r in AGENT_ROLES}):
            for role in sorted(AGENT_ROLES):
                for command in sorted(HUMAN_ONLY):
                    with self.assertRaisesRegex(DomainError, 'Agents never run human-only commands', msg=(role, command)):
                        self.service.command('agent', role, command, 'CL-1042', {'id': 'L-1'}, f'{role}:{command}', revision)
        self.assertEqual(ROLES['reconciliation_agent'], {'record_receipt', 'escalate', 'propose_lesson'})
        self.assertEqual(AGENTS['finance_agent'].commands, ROLES['reconciliation_agent'])
        self.assertEqual(self.service.get('CL-1042')['case']['revision'], revision)

    def test_citations_checked_against_their_own_table(self):
        settle(self.service, 'CASE-A', {'guest': 20000}, {'guest': 'Synth Guest A'})
        self.service.command('sam', 'finance_reviewer', 'propose_sandbox', '', {'id': 'SB-1', 'sandbox': SB1}, 'sb')
        self.service.command('dana', 'finance_reviewer', 'activate_sandbox', '', {'id': 'SB-1'}, 'sb-on')
        self.service.command('bank-feed', 'bank_feed', 'import_bank_line', '', {
            'bank_id': 'BL-A1', 'posted_on': '2026-10-27', 'amount_cents': 20000, 'currency': 'USD',
            'counterparty': 'SYNTH GUEST A', 'memo': 'GUEST PAYMENT HMA2Q9'}, 'line')
        run = self.run_for('finance_agent', run_id='pass:BL-A1')
        d = run.read('decide', 'BL-A1')
        case = run.read_case('CASE-A')['case']
        run.submit(Proposal('CASE-A', case['revision'], 'record_receipt', {**d['action']['payload'], 'run_id': run.run_id, 'model': 'parser'},
                            'Exact guest payment', (Citation('BL-A1', kind='bank_line'), Citation('DECISION-A'))))
        self.assertEqual([(s['tool'], s['status']) for s in run.trace], [('read', 'ok'), ('read_case', 'ok'), ('submit', 'accepted')])
        revision = self.service.get('CL-1042')['case']['revision']
        good = (Citation('MAINT-088'), Citation('BL-A1', kind='bank_line'), Citation('D-1', kind='decision'))
        for bad in (Citation('BL-A1'), Citation('MAINT-088', kind='bank_line'), Citation('D-2', kind='decision'),
                    Citation('BL-A1', kind='decision'), Citation('IV-1', kind='invoice'), Citation('L-1', kind='lesson'),
                    Citation('MAINT-088', kind='photo')):
            with self.assertRaisesRegex(DomainError, r'Citations not in case evidence or finance records: \[.+\]', msg=bad):
                self.run_for('evidence_investigator').submit(self.verify_proposal(revision, good + (bad,)))
        self.assertEqual(self.service.get('CL-1042')['case']['revision'], revision)
        self.run_for('evidence_investigator').submit(self.verify_proposal(revision, good))
        self.assertEqual(self.service.read('citable', 'CASE-A', [('evidence', 'DECISION-A')]), [])  # evidence: same case only
        self.assertEqual(self.service.read('citable', 'CL-1042', [('evidence', 'DECISION-A')]), ['DECISION-A'])

    def test_bounded_run_reads_and_submits_cited_proposal(self):
        run = self.run_for('evidence_investigator')
        case = run.read_case('CL-1042')['case']
        result = run.submit(self.verify_proposal(case['revision'], (Citation('MAINT-088', 'pre-existing table damage'),)))
        self.assertEqual(result['case']['verification']['proposed_cents'], 90000)
        self.assertEqual([s['status'] for s in run.trace], ['ok', 'accepted'])
        self.assertEqual(run.trace[1]['citations'], ['MAINT-088'])

    def test_agent_cannot_propose_outside_its_spec(self):
        run = self.run_for('evidence_investigator')
        with self.assertRaisesRegex(DomainError, 'may not propose'):
            run.submit(Proposal('CL-1042', 1, 'approve_request', {}, 'approve it'))
        self.assertEqual(run.trace[-1]['status'], 'rejected')

    def test_unknown_citation_is_rejected_before_writing(self):
        run = self.run_for('evidence_investigator')
        revision = run.read_case('CL-1042')['case']['revision']
        with self.assertRaisesRegex(DomainError, 'Citations not in case evidence'):
            run.submit(self.verify_proposal(revision, (Citation('INVENTED-1'),)))
        self.assertEqual(self.service.get('CL-1042')['case']['revision'], revision)

    def test_stale_revision_is_rejected_by_service(self):
        run = self.run_for('evidence_investigator')
        with self.assertRaisesRegex(DomainError, 'Stale revision'):
            run.submit(self.verify_proposal(1))
        self.assertIn('Stale revision', run.trace[-1]['reason'])

    def test_replaying_a_run_step_does_not_write_twice(self):
        revision = self.service.get('CL-1042')['case']['revision']
        first = self.run_for('evidence_investigator', run_id='run-1').submit(self.verify_proposal(revision))
        again = self.run_for('evidence_investigator', run_id='run-1').submit(self.verify_proposal(revision))
        self.assertEqual(first, again)
        self.assertEqual(self.service.get('CL-1042')['case']['revision'], revision + 1)

    def test_step_budget_stops_the_run(self):
        run = self.run_for('claims_coordinator')
        for _ in range(AGENTS['claims_coordinator'].max_steps): run.read_case('CL-1042')
        with self.assertRaisesRegex(DomainError, 'Step budget exhausted'):
            run.read_case('CL-1042')


if __name__ == '__main__':
    unittest.main()
