import tempfile
import unittest
from pathlib import Path
import copy
from stayledger.claim_flow import ClaimFlow, demo_evidence
from stayledger.domain import DomainError
from stayledger.service import Service

CLAIM = {'items': [{'id': 'item-1', 'name': 'Sofa stain cleaning', 'requested_cents': 70000},
                   {'id': 'item-2', 'name': 'Coffee table scratches', 'requested_cents': 30000}], 'check_out': '2026-10-20'}
DOCS = [{'id': 'DOC-1', 'name': 'checkout.jpg'}, {'id': 'DOC-2', 'name': 'checkin.jpg'}, {'id': 'DOC-3', 'name': 'quote.pdf'}]
REVIEW = {'items': [
    {'item_id': 'item-1', 'name': 'Sofa stain cleaning', 'requested_cents': 70000, 'recommended_cents': 65000, 'verdict': 'reasonable',
     'suggested_label': 'supported', 'damage': {'cause_consistent_with_stay': 'yes', 'citations': [{'doc_id': 'DOC-1'}, {'doc_id': 'DOC-3'}]}},
    {'item_id': 'item-2', 'name': 'Coffee table scratches', 'requested_cents': 30000, 'recommended_cents': 0, 'verdict': 'not_supported',
     'suggested_label': 'excluded_preexisting', 'damage': {'cause_consistent_with_stay': 'no', 'citations': [{'doc_id': 'DOC-2'}]}}],
    'documents': [{'doc_id': 'DOC-1', 'kind': 'inspection', 'summary': 'Checkout photo: wine stain on the sofa seats.'},
                  {'doc_id': 'DOC-2', 'kind': 'inspection', 'summary': 'Check-in photo: table already scratched, sofa clean.'},
                  {'doc_id': 'DOC-3', 'kind': 'estimate', 'summary': 'Cleaner quote: $650 for the sofa.'}]}


class FakeModel:
    model = 'fake-ollama'
    def __init__(self, replies): self.replies, self.asked = replies, []
    def complete(self, system, prompt, schema):
        self.asked.append(schema['title'])
        return self.replies[schema['title']]


class ClaimFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.flow = ClaimFlow(Service(Path(self.temp.name) / 'flow.sqlite'))

    def tearDown(self): self.temp.cleanup()

    def opened_and_sent(self):
        case = self.flow.open(self.flow.remember_review(CLAIM, DOCS, REVIEW))
        v = self.flow.view(case)
        self.assertEqual((v['proposed_cents'], v['ready'], [i['id'] for i in v['items']]), (65000, True, ['item-1']))
        self.flow.prepare(case)
        drafts = {m['id']: m['content_hash'] for m in self.flow.view(case)['messages']}
        self.assertEqual(len(drafts), 2)
        self.flow.send(case, drafts)
        return case

    def test_guest_agrees_pays_and_the_finance_agent_books_it(self):
        case = self.opened_and_sent()
        guest = self.flow.view(case, 'guest')
        self.assertEqual([m['id'] for m in guest['messages']], ['MSG-1'])  # the held Airbnb fallback stays hidden
        self.assertEqual(self.flow.view(case, 'airbnb')['messages'], [])
        self.flow.respond(case, 'guest', 'agreed')
        v = self.flow.view(case)
        self.assertEqual(v['money_status'], 'agreed')
        steps = {s['key']: s for s in v['pipeline']}
        finance = steps['finance']  # waiting for money is standing by, not working
        self.assertEqual((steps['policy']['state'], self.flow.running), ('idle', {}))  # policy waits for the money
        self.assertEqual((finance['state'], finance['detail']), ('idle', 'Standing by until the money arrives'))
        self.flow.pay(case, 'guest')
        self.flow.threads[case].join(5)
        v = self.flow.view(case)
        self.assertEqual((v['money_status'], v['finances']['received_cents'], v['status']), ('received', 65000, 'reconciled'))
        self.assertEqual([s['state'] for s in v['pipeline']][-1], 'done')
        self.assertNotIn('working', [s['state'] for s in v['pipeline']])
        self.assertNotIn('airbnb', [s['key'] for s in v['pipeline']])
        with self.assertRaisesRegex(DomainError, 'Nothing is outstanding'):
            self.flow.pay(case, 'guest')

    def test_guest_declines_so_airbnb_gets_the_preapproved_claim_and_pays(self):
        case = self.opened_and_sent()
        with self.assertRaisesRegex(DomainError, 'Nothing has been delivered'):
            self.flow.respond(case, 'airbnb', 'agreed')
        self.flow.respond(case, 'guest', 'refused')
        with self.assertRaisesRegex(DomainError, 'has not agreed'):
            self.flow.pay(case, 'guest')
        self.assertEqual([m['id'] for m in self.flow.view(case, 'airbnb')['messages']], ['MSG-2'])
        self.flow.respond(case, 'airbnb', 'agreed')
        self.flow.pay(case, 'airbnb')
        v = self.flow.view(case)
        self.assertEqual((v['money_status'], v['finances']['received_cents']), ('received', 65000))
        self.assertEqual([s['key'] for s in v['pipeline']], ['pricing', 'investigator', 'host', 'coordinator', 'guest', 'airbnb', 'finance', 'policy'])

    def test_host_must_approve_exactly_the_drafts_and_answers_are_final(self):
        case = self.flow.open(self.flow.remember_review(CLAIM, DOCS, REVIEW))
        self.flow.prepare(case)
        with self.assertRaisesRegex(DomainError, 'exactly the drafts'):
            self.flow.send(case, {'MSG-1': 'x'})
        drafts = {m['id']: m['content_hash'] for m in self.flow.view(case)['messages']}
        self.flow.send(case, drafts)
        self.flow.respond(case, 'guest', 'agreed')
        with self.assertRaisesRegex(DomainError, 'Already answered'):
            self.flow.respond(case, 'guest', 'refused')
        with self.assertRaisesRegex(DomainError, 'already opened'):
            self.flow.open('R-unknown')


class DemoEvidenceTests(unittest.TestCase):
    def thin_review(self):  # what the photo model returns without a receipt: no amount, unclear cause for the sofa
        r = copy.deepcopy(REVIEW)
        r['items'][0].update(recommended_cents=None, verdict='insufficient_evidence')
        r['items'][0]['damage']['cause_consistent_with_stay'] = 'unclear'
        return r

    def test_demo_photo_pair_stands_in_for_a_receipt_but_never_overrides_a_no(self):
        docs = [{'id': 'DOC-1', 'name': 'sofa_stained.png'}, {'id': 'DOC-2', 'name': 'Sofa_Clean.PNG'}]
        r = demo_evidence(docs, self.thin_review())
        sofa, table = r['items']
        self.assertEqual((sofa['recommended_cents'], sofa['verdict'], sofa['damage']['cause_consistent_with_stay']), (70000, 'reasonable', 'yes'))
        self.assertIn('Demo rule', sofa['flags'][-1])
        self.assertEqual((table['recommended_cents'], table['verdict']), (0, 'not_supported'))  # model said not from the stay
        self.assertIn('DEMO', r['flags'][-1])

    def test_other_uploads_are_untouched(self):
        r = demo_evidence([{'id': 'DOC-1', 'name': 'sofa_stained.png'}, {'id': 'DOC-2', 'name': 'living.png'}], self.thin_review())
        self.assertIsNone(r['items'][0]['recommended_cents'])

    def test_latest_case_lets_participant_screens_follow_without_an_id(self):
        with tempfile.TemporaryDirectory() as d:
            flow = ClaimFlow(Service(Path(d) / 'latest.sqlite'))
            self.assertEqual(flow.latest(), {'case_id': None})
            first = flow.open(flow.remember_review(CLAIM, DOCS, REVIEW))
            second = flow.open(flow.remember_review(CLAIM, DOCS, REVIEW))
            self.assertEqual(flow.latest(), {'case_id': second})
            self.assertNotEqual(first, second)


class ModelFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.model = FakeModel({'summary': {'summary': 'The sofa stain is new; $650.00 is supported.'},
                                'draft': {'body': 'Hello, we found a new wine stain on the sofa after your stay. The repair is $650.00. Could you cover it?'},
                                'policy_review': {'lesson': 'Check-in photos settled this quickly.', 'proposal': 'require_inventory',
                                                  'reason': 'Ask for inventory records.'}})
        self.flow = ClaimFlow(Service(Path(self.temp.name) / 'model.sqlite'), self.model)

    def tearDown(self): self.temp.cleanup()

    def test_agents_use_the_model_and_policy_runs_only_after_the_money(self):
        case = self.flow.open(self.flow.remember_review(CLAIM, DOCS, REVIEW))
        self.flow.prepare(case)
        v = self.flow.view(case)
        self.assertIn('written by fake-ollama', v['notes'][-1]['text'])
        self.assertTrue(v['messages'][0]['body'].startswith('Hello, we found a new wine stain'))
        self.flow.send(case, {m['id']: m['content_hash'] for m in v['messages']})
        self.flow.respond(case, 'guest', 'agreed')
        self.assertNotIn('policy_review', self.model.asked)  # the policy agent has not run before the money
        self.flow.pay(case, 'guest')
        self.flow.threads[case].join(5)
        self.assertEqual(self.model.asked[-1], 'policy_review')
        v = self.flow.view(case)
        policy = v['pipeline'][-1]
        self.assertEqual((policy['key'], policy['state'], v['closed']), ('policy', 'done', True))
        # the model asked for require_inventory, but nobody had to correct the evidence: code downgrades it
        self.assertEqual((self.flow.policy[case]['proposal'], self.flow.policy[case]['policy_id']), ('no_change', None))
        self.assertIn('Policy agent', [n['who'] for n in v['notes']])

    def test_unsafe_model_text_falls_back_to_the_template(self):
        self.model.replies['draft'] = {'body': 'Please wire $5,000.00 to my bank account today or else, and $650.00 too.'}
        case = self.flow.open(self.flow.remember_review(CLAIM, DOCS, REVIEW))
        self.flow.prepare(case)
        v = self.flow.view(case)
        self.assertTrue(v['messages'][0]['body'].startswith('Hi, after your stay'))
        self.assertIn('template (model text failed checks)', v['notes'][-1]['text'])

    def test_placeholder_text_is_not_sent(self):
        self.model.replies['draft'] = {'body': 'Hello, the sofa repair after your stay is $650.00. Could you cover it? Best regards, [Host Name]'}
        case = self.flow.open(self.flow.remember_review(CLAIM, DOCS, REVIEW))
        self.flow.prepare(case)
        self.assertNotIn('[Host Name]', self.flow.view(case)['messages'][0]['body'])


if __name__ == '__main__':
    unittest.main()
