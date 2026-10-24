import tempfile
import unittest
from pathlib import Path
from stayledger.agents import AGENTS, AgentRun, Citation, Proposal
from stayledger.domain import DomainError
from stayledger.fixtures import seed_case
from stayledger.service import ROLES, Service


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
            self.assertNotIn('approve_request', spec.commands)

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
