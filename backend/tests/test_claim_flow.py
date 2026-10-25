import tempfile
import unittest
from pathlib import Path
from stayledger.claim_flow import ClaimFlow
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
        self.assertEqual(self.flow.view(case)['money_status'], 'agreed')
        self.flow.pay(case, 'guest')
        v = self.flow.view(case)
        self.assertEqual((v['money_status'], v['finances']['received_cents'], v['status']), ('received', 65000, 'reconciled'))
        self.assertEqual([s['state'] for s in v['pipeline']][-1], 'done')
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
        self.assertEqual([s['key'] for s in v['pipeline']], ['pricing', 'investigator', 'host', 'coordinator', 'guest', 'airbnb', 'finance'])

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


if __name__ == '__main__':
    unittest.main()
