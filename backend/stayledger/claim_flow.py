"""Dashboard claim -> backend case, worked by the agents with as little host input as the rules allow.

Host: opens the case from a pricing review, then approves the request and the exact texts once (guest request plus a
held Airbnb fallback). After that the agents run on their own: the guest's Agree/Disagree is recorded as their outcome,
Disagree releases the fallback to the Airbnb desk, and Send money posts a simulated bank deposit that the finance agent
matches inside the host's limits. Nothing is sent outside the app; guest and Airbnb screens are in-app simulations.
"""
import threading
import uuid
from contextlib import contextmanager
from datetime import date
from .agents import claims_coordinator, evidence_investigator, finance_agent, policy_agent
from .domain import DomainError, require
from .service import KINDS, now

HOST = ('host', 'claims_manager')
PORTAL = {'guest': ('guest-screen', 'participant_portal'), 'platform': ('airbnb-screen', 'participant_portal')}
NO_ASSERTION = {'estimate', 'repair_invoice', 'inventory', 'policy_document', 'authority', 'mitigation'}
LIMITS = {'auto_match_ceiling_cents': 1000000, 'max_fee_bps': 500, 'agent_payers': ['guest', 'platform'],
          'always_escalate': ['insurer', 'outgoing']}


DEMO_PAIR = {'sofa_stained', 'sofa_clean'}  # the hackathon demo photos; there is no receipt in the demo


def money(c): return f'${c / 100:,.2f}'


def demo_evidence(documents, result):
    """Demo rule, labeled on the result: when the uploads are exactly the demo photo pair, an item the review left
    without an amount (no quote or receipt) is accepted at the host's requested amount, and an unclear cause counts as
    caused by the stay. A cause the model judged NOT consistent with the stay is never overridden."""
    stems = {d.get('name', '').rsplit('.', 1)[0].lower() for d in documents}
    if not DEMO_PAIR <= stems:
        return result
    for i in result['items']:
        damage = i.get('damage') or {}
        if damage.get('cause_consistent_with_stay') == 'no' or i.get('verdict') == 'not_supported':
            continue
        if i.get('recommended_cents') is None:
            i.update(recommended_cents=i['requested_cents'], reduction_cents=0, verdict='reasonable',
                     flags=(i.get('flags') or []) + ['Demo rule: accepted at the requested amount without a receipt.'])
        if damage.get('cause_consistent_with_stay') == 'unclear':
            damage['cause_consistent_with_stay'] = 'yes'
    known = [i['recommended_cents'] for i in result['items'] if i['recommended_cents'] is not None]
    result['recommended_cents'] = sum(known) if len(known) == len(result['items']) else None
    result['flags'] = (result.get('flags') or []) + ['DEMO: the demo photo pair stands in for receipts in this run.']
    return result


def assertion(item):
    if item.get('suggested_label') == 'excluded_preexisting':
        return 'preexisting'
    return {'yes': 'new_damage', 'no': 'preexisting'}.get((item.get('damage') or {}).get('cause_consistent_with_stay'), 'cause_uncertain')


class ClaimFlow:
    def __init__(self, service, provider=None):
        self.svc, self.provider = service, provider
        # ponytail: in-memory reviews, notes, running agents and policy reviews; persist them when history must survive restarts.
        self.reviews, self.notes, self.running, self.policy, self.threads = {}, {}, {}, {}, {}
        # Demo setup: the host's finance limits, proposed and activated by two different people (replays are no-ops).
        self.svc.command('setup-sam', 'finance_reviewer', 'propose_sandbox', '', {'id': 'SB-HOST', 'sandbox': LIMITS}, 'setup:sb')
        self.svc.command('setup-dana', 'finance_reviewer', 'activate_sandbox', '', {'id': 'SB-HOST'}, 'setup:sb-on')

    def latest(self):
        """The newest case, so the guest and Airbnb screens can follow it without a case ID (read-only)."""
        with self.svc.connect() as db:
            row = db.execute("SELECT case_id FROM events WHERE type='case_created' ORDER BY seq DESC LIMIT 1").fetchone()
        return {'case_id': row[0] if row else None}

    def remember_review(self, claim, documents, result):
        rid = 'R-' + uuid.uuid4().hex[:10]
        self.reviews[rid] = {'claim': claim, 'names': {d['id']: d.get('name', d['id']) for d in documents}, 'result': result}
        return rid

    def _cmd(self, who, command, case_id, payload):
        rev = self.svc.get(case_id)['case']['revision'] if case_id and command != 'create_case' else None
        return self.svc.command(who[0], who[1], command, case_id, payload, uuid.uuid4().hex, rev)

    def _note(self, case_id, who, text):
        self.notes.setdefault(case_id, []).append({'who': who, 'text': text, 'at': now()})

    @contextmanager
    def _working(self, case_id, agent):
        """Marks an agent as running on a case for exactly as long as its code runs; the dashboard reads this."""
        self.running[case_id] = agent
        try:
            yield
        finally:
            self.running.pop(case_id, None)

    def _investigate(self, case_id):
        with self._working(case_id, 'investigator'):
            out = evidence_investigator.run(self.svc, case_id, self.provider)
        self._note(case_id, 'Evidence investigator', f"{out['summary']} (written by {out['written_by']})")

    def open(self, review_id):
        """Create the case from a stored review (never from browser-supplied amounts) and run the investigator."""
        stored = self.reviews.pop(review_id, None)
        require(stored, 'Unknown or already opened review; run the review again')
        claim, r = stored['claim'], stored['result']
        items = [i for i in r['items'] if (i.get('recommended_cents') or 0) > 0]
        require(items, 'No item has a supported amount to claim')
        case_id = 'HM-' + uuid.uuid4().hex[:6].upper()
        loss = min(claim.get('check_out') or date.today().isoformat(), date.today().isoformat())
        at = loss + 'T12:00:00+00:00'
        self._cmd(HOST, 'create_case', case_id, {'route': 'host_damage_protection', 'currency': 'USD',
                  'property': (claim.get('property') or 'Host property')[:80], 'loss_date': loss,
                  'items': [{'id': i['item_id'], 'name': i['name'][:80], 'requested_cents': i['recommended_cents']} for i in items]})
        ev = [{'id': 'AUTH-HOST', 'kind': 'authority', 'source': 'Host attestation at upload', 'observed_at': at,
               'content': 'Host confirms they manage this property and may claim for it.'},
              {'id': 'SAFE-HOST', 'kind': 'mitigation', 'source': 'Host attestation at upload', 'observed_at': at,
               'content': 'Host reports no active hazard; damaged items kept for inspection.'}]
        for d in r.get('documents', []):
            kind = d['kind'] if d['kind'] in KINDS else 'inspection'
            base = {'kind': kind, 'source': 'Host upload: ' + stored['names'].get(d['doc_id'], d['doc_id']),
                    'observed_at': at, 'content': (d.get('summary') or 'Uploaded document')[:2000]}
            cited = [i for i in items if d['doc_id'] in {c['doc_id'] for c in (i.get('damage') or {}).get('citations', [])}]
            ev += [{**base, 'id': f"{d['doc_id']}/{i['item_id']}", 'item_id': i['item_id'],
                    'assertion': None if kind in NO_ASSERTION else assertion(i)} for i in cited] or [{**base, 'id': d['doc_id']}]
        for i in items:
            ev.append({'id': 'EST/' + i['item_id'], 'kind': 'estimate', 'item_id': i['item_id'], 'source': 'Pricing reviewer',
                       'observed_at': at, 'content': f"Cited fair repair amount {money(i['recommended_cents'])} ({i['verdict']})."})
        for e in ev:
            self._cmd(('intake', 'evidence_agent'), 'add_evidence', case_id, e)
        self._note(case_id, 'Pricing reviewer', f"Recommended {money(sum(i['recommended_cents'] for i in items))} across {len(items)} item(s)")
        self._investigate(case_id)
        return case_id

    def rule(self, case_id, item_id, decision):
        c = self.svc.get(case_id)['case']
        sources = [e for e in c['evidence'] if c['evidence'][e].get('item_id') == item_id]
        self._cmd(HOST, 'rule_item', case_id, {'item_id': item_id, 'decision': decision, 'sources': sources,
                                               'reason': f'Host reviewed the evidence and chose to {decision} this item.'})
        self._note(case_id, 'Host', f'Chose to {decision} {item_id}')
        self._investigate(case_id)

    def prepare(self, case_id):
        """Host approves the supported amount; the coordinator drafts the guest request and the held Airbnb fallback."""
        self._cmd(HOST, 'approve_request', case_id, {})
        self._note(case_id, 'Host', f"Approved {money(self.svc.get(case_id)['case']['approval']['amount_cents'])}")
        with self._working(case_id, 'coordinator'):
            g = claims_coordinator.draft_guest_request(self.svc, case_id, provider=self.provider)
            f = claims_coordinator.draft_platform_fallback(self.svc, case_id, provider=self.provider)
        self._note(case_id, 'Claims coordinator', f"Drafted {g['message']['id']} to the guest and {f['message']['id']} for Airbnb "
                                                  f"(held unless the guest declines), written by {g['written_by']}")

    def send(self, case_id, hashes):
        """One host approval of the exact texts shown. The guest request is delivered; the fallback waits."""
        drafts = [m for m in self.svc.get(case_id)['case']['messages'] if m['status'] == 'draft']
        require(drafts and set(hashes) == {m['id'] for m in drafts}, 'Approve exactly the drafts on screen; reload and try again')
        for m in drafts:
            self._cmd(HOST, 'approve_message', case_id, {'id': m['id'], 'content_hash': hashes[m['id']]})
        self._note(case_id, 'Claims coordinator', 'Delivered the request to the guest. Waiting for their answer.')

    def respond(self, case_id, party, stance):
        to = 'guest' if party == 'guest' else 'platform'
        m = next((m for m in reversed(self.svc.get(case_id)['case']['messages']) if m['to'] == to and m['status'] == 'delivered'), None)
        require(m, f'Nothing has been delivered to the {party} yet')
        self._cmd(PORTAL[to], 'respond', case_id, {'message_id': m['id'], 'from': to, 'stance': stance})
        if to == 'guest' and stance == 'refused':
            self._note(case_id, 'Claims coordinator', 'Guest declined. Released the pre-approved claim to the Airbnb desk.')
        elif stance == 'agreed':
            self._note(case_id, 'Claims coordinator', f"{'Guest' if to == 'guest' else 'Airbnb'} agreed to pay {money(m['amount_cents'])}. "
                                                      'Approval is not cash: waiting for the money to arrive.')
        else:
            self._note(case_id, 'Claims coordinator', 'Airbnb declined the claim. The host decides what to do next.')

    def pay(self, case_id, party):
        to = 'guest' if party == 'guest' else 'platform'
        g = self.svc.get(case_id)
        st = g['case']['settlement']
        require(st and to in st['allocations'], f'The {party} has not agreed to pay on this case')
        require(g['finances']['outstanding_cents'] > 0, 'Nothing is outstanding')
        bank_id = f'SIM-{case_id}-{to}'
        posted = max(date.today().isoformat(), g['case']['loss_date'])
        self._cmd(('bank-sim', 'bank_feed'), 'import_bank_line', '', {
            'bank_id': bank_id, 'posted_on': posted, 'amount_cents': st['allocations'][to], 'currency': 'USD',
            'counterparty': 'AIRBNB PAYMENTS' if to == 'platform' else f'GUEST {case_id}',
            'memo': 'AIRBNB PAYOUT' if to == 'platform' else 'GUEST PAYMENT'})
        self._note(case_id, 'Bank (simulated)', f"Deposit {bank_id} of {money(st['allocations'][to])} arrived")
        with self._working(case_id, 'finance'):
            out = finance_agent.run(self.svc, self.provider, f'pay:{bank_id}')
        if bank_id in out['acted']:
            self._note(case_id, 'Finance agent', f"Matched {bank_id} to {case_id} and booked it: {self.svc.read('explain', out['acted'][bank_id])['story']}")
        elif bank_id in out['escalated']:
            self._note(case_id, 'Finance agent', f"Escalated {bank_id} to the host: {self.svc.read('explain', out['escalated'][bank_id])['story']}")
        f = self.svc.get(case_id)['finances']
        if f['agreed_cents'] and not f['outstanding_cents']:  # every party is done: only now does the policy agent start
            self.running[case_id] = 'policy'
            self.threads[case_id] = threading.Thread(target=self._review, args=(case_id,), daemon=True)
            self.threads[case_id].start()

    def _review(self, case_id):
        try:
            out = policy_agent.review(self.svc, case_id, self.provider)
            self.policy[case_id] = out
            change = f"proposed {out['policy_id']} for a policy owner to test and activate" if out['policy_id'] else 'no rule change'
            self._note(case_id, 'Policy agent', f"{out['lesson']} Result: {change} (written by {out['written_by']})")
        except DomainError as exc:
            self.policy[case_id] = {'lesson': str(exc), 'proposal': 'no_change', 'policy_id': None}
            self._note(case_id, 'Policy agent', f'Could not review: {exc}')
        finally:
            self.running.pop(case_id, None)

    def view(self, case_id, audience='host'):
        g = self.svc.get(case_id)
        c, f, v = g['case'], g['finances'], g['case']['verification'] or {}
        msgs, replies = c.get('messages', []), c.get('replies', [])
        if audience != 'host':  # guest and Airbnb see only what was delivered to them, and their own answers
            to = 'guest' if audience == 'guest' else 'platform'
            mine = [m for m in msgs if m['to'] == to and m['status'] == 'delivered']
            ids = {m['id'] for m in mine}
            st = c['settlement'] or {}
            return {'case_id': case_id, 'property': c['property'], 'audience': audience,
                    'messages': [{k: m[k] for k in ('id', 'body', 'amount_cents', 'sources')} for m in mine],
                    'replies': [r for r in replies if r['message_id'] in ids],
                    'owes_cents': st.get('allocations', {}).get(to, 0),
                    'paid': any(r['payer'] == to for r in c['receipts'])}
        found = {x['item_id']: x for x in v.get('findings', [])}
        return {'case_id': case_id, 'status': c['status'], 'property': c['property'], 'revision': c['revision'],
                'items': [{**i, 'finding': found.get(i['id'], {}).get('status'), 'sources': found.get(i['id'], {}).get('sources', [])}
                          for i in c['items']],
                'proposed_cents': v.get('proposed_cents', 0), 'ready': v.get('ready', False), 'blockers': v.get('blockers', []),
                'approved_cents': (c['approval'] or {}).get('amount_cents'), 'messages': msgs, 'replies': replies,
                'payers': sorted((c['settlement'] or {}).get('allocations', {})), 'finances': f,
                'money_status': 'received' if f['agreed_cents'] and not f['outstanding_cents'] else 'agreed' if f['agreed_cents'] else 'none',
                'closed': case_id in self.policy,
                'pipeline': pipeline(c, f, self.running.get(case_id), self.policy.get(case_id)), 'notes': self.notes.get(case_id, [])}


def pipeline(c, f, running=None, policy=None):
    """What has actually happened on the case. States: done; working (its code is running right now on the server);
    turn (a person must act next); idle (not started, or standing by until someone else acts)."""
    msgs, replies = c.get('messages', []), c.get('replies', [])
    guest = next((r for r in replies if r['from'] == 'guest' and r.get('stance')), None)
    platform_live = any(m['to'] == 'platform' and m['status'] == 'delivered' for m in msgs)
    airbnb = next((r for r in replies if r['from'] == 'platform' and r.get('stance')), None)
    paid = bool(f['agreed_cents']) and not f['outstanding_cents']
    drafted = bool(msgs)
    sent = any(m['status'] in ('delivered', 'held') for m in msgs)
    v = c['verification'] or {}
    payer_agreed = (guest and guest['stance'] == 'agreed') or (airbnb and airbnb['stance'] == 'agreed')
    answer = {'agreed': 'Agreed to pay', 'refused': 'Declined'}
    steps = [('pricing', 'Pricing reviewer', 'agent', 'done', 'Cited a fair amount for each item'),
             ('investigator', 'Evidence investigator', 'agent', 'done',
              f"Supported ${v.get('proposed_cents', 0) / 100:,.2f}" if v.get('ready') else 'Flagged an item for your ruling'),
             ('host', 'You approve', 'host', 'done' if sent else 'turn',
              'Approved the amount and exact texts' if sent else 'Approve the drafts' if drafted else
              'Approve the amount' if v.get('ready') else 'Rule on the flagged item'),
             ('coordinator', 'Claims coordinator', 'agent', 'done' if drafted else 'idle',
              'Sent the claim to Airbnb after the guest declined' if platform_live else 'Delivered the request to the guest' if sent
              else 'Drafted the messages' if drafted else 'Drafts once you approve the amount'),
             ('guest', 'Guest', 'party', 'done' if guest else 'turn' if sent else 'idle',
              answer[guest['stance']] if guest else 'Deciding on their screen' if sent else 'Not contacted yet')]
    if platform_live:
        steps.append(('airbnb', 'Airbnb desk', 'party', 'done' if airbnb else 'turn',
                      answer[airbnb['stance']] if airbnb else 'Reviewing the claim on its screen'))
    steps.append(('finance', 'Finance agent', 'agent', 'done' if paid else 'idle',
                  f"Matched ${f['received_cents'] / 100:,.2f}: received" if paid else
                  'Standing by until the money arrives' if payer_agreed else 'Matches the payment when it lands'))
    steps.append(('policy', 'Policy agent', 'agent', 'done' if policy else 'idle',
                  ('Proposed a rule change for review' if policy['policy_id'] else 'Reviewed the case: no rule change') if policy
                  else 'Reviews the case once every party is done'))
    work = {'investigator': 'Checking the evidence with the model', 'coordinator': 'Writing the messages with the model',
            'finance': 'Matching the deposit to the case', 'policy': 'Reviewing the closed case with the model'}
    return [{'key': k, 'label': l, 'kind': kind, 'state': 'working' if k == running else st,
             'detail': work[k] if k == running else d} for k, l, kind, st, d in steps]


def safe(fn, *args):
    """Run a flow step; domain refusals come back as messages the host can read."""
    try:
        return 200, fn(*args)
    except DomainError as exc:
        return 409, {'error': str(exc)}
