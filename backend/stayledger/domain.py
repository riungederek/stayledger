"""Pure, replayable claim rules. Money is integer minor units; no model controls gates."""
import copy
import hashlib
import json
from datetime import datetime


class DomainError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise DomainError(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def cents(value):
    require(type(value) is int and 0 <= value <= 10**12, 'Amount must be nonnegative integer cents within supported range')
    return value


POLICY = {'id': 'verification-v1', 'version': 1,
          'require_inventory': False, 'require_estimate': True,
          'block_unresolved_cause': True, 'require_authority': True}


def verify(case, policy):
    """Workflow readiness, never a coverage or liability determination."""
    checks, findings = [], []
    def check(key, passed, reason, sources):
        checks.append({'check': key, 'passed': bool(passed), 'reason': reason, 'sources': sources})
    evidence = list(case['evidence'].values())
    def docs(kind, item=None):
        return [e for e in evidence if e['kind'] == kind and (item is None or e.get('item_id') == item)]
    authority = docs('authority')
    check('authority', bool(authority) or not policy['require_authority'],
          'Property owner or manager authority must be documented.', [e['id'] for e in authority])
    check('incident', bool(case.get('loss_date')) and bool(case.get('property')),
          'Property and reported loss date identify this incident; date is not proof of cause.', [])
    mitigation = docs('mitigation')
    check('mitigation', bool(mitigation), 'Record safety and mitigation assessment, including no action needed.', [e['id'] for e in mitigation])
    if case['route']=='property_insurance':
        context=case.get('route_review')
        current=context and context['evidence_revision']==case['evidence_revision']
        check('insurance_route_review', current,
              'A human must review the actual policy period, insured property, rental-use provisions and valuation basis. This is not a coverage decision.',
              [context['source_id']] if context else [])
    for item in case['items']:
        item_id = item['id']
        item_docs = [e for e in evidence if e.get('item_id') == item_id]
        supporting = [e for e in item_docs if e.get('assertion') == 'new_damage']
        conflicting = [e for e in item_docs if e.get('assertion') in ('preexisting', 'cause_uncertain')]
        ruling = case['rulings'].get(item_id)
        ruling_current = ruling and ruling['evidence_revision'] == case['evidence_revision']
        excluded = ruling_current and ruling['decision'] == 'exclude'
        early=[e for e in supporting if datetime.fromisoformat(e['observed_at']).date() < datetime.fromisoformat(case['loss_date']).date()]
        cause_ok = bool(supporting) and not conflicting and not early
        if ruling_current:
            cause_ok = ruling['decision'] == 'include'
        status = 'excluded' if excluded else 'supported_for_request' if cause_ok else 'needs_review'
        findings.append({'item_id': item_id, 'status': status,
                         'proposed_cents': item['requested_cents'] if status == 'supported_for_request' else 0,
                         'sources': [e['id'] for e in item_docs],
                         'reason': 'Current human ruling' if ruling_current else 'Evidence supports a request, not coverage' if cause_ok else 'Conflicting or missing cause evidence'})
        if excluded:
            continue
        check(item_id + ':cause', cause_ok or not policy['block_unresolved_cause'],
              'Unresolved cause, contradictory timing or pre-existing condition requires human review. Missing before photos alone is not automatic denial.', [e['id'] for e in supporting + conflicting])
        estimate = docs('estimate', item_id)
        check(item_id + ':estimate', bool(estimate) or not policy['require_estimate'],
              'Itemized repair scope and estimate required; a replacement price is not an entitlement.', [e['id'] for e in estimate])
        ownership = docs('inventory', item_id)
        check(item_id + ':inventory', bool(ownership) or not policy['require_inventory'],
              'Ownership/value may be supported by inventory or other reviewed records.', [e['id'] for e in ownership])
    blockers = [c['check'] for c in checks if not c['passed']]
    amount = sum(f['proposed_cents'] for f in findings)
    if not amount:
        blockers.append('no_supported_amount')
    return {'policy_id': policy['id'], 'policy_version': policy['version'],
            'evidence_revision': case['evidence_revision'], 'findings': findings,
            'checks': checks, 'blockers': blockers, 'ready': not blockers,
            'proposed_cents': amount, 'coverage': 'Not determined'}


def apply_event(state, event):
    """Rebuild the case only from recorded events, without current external state."""
    s = copy.deepcopy(state)
    t, p = event['type'], event['payload']
    if t == 'case_created':
        s = {**p, 'revision': 0, 'evidence_revision': 0, 'evidence': {}, 'rulings': {},
             'verification': None, 'approval': None, 'settlement': None, 'receipts': [],
             'status': 'reported', 'hold': False, 'needs_reassessment': False, 'route_review': None,
             'messages': [], 'replies': []}
    elif t == 'evidence_added':
        s['evidence'][p['id']] = p
        s['evidence_revision'] += 1
        s['verification'] = None
        s['approval'] = None
        s['needs_reassessment'] = bool(s['settlement'])
        s['status'] = 'reassessment_required' if s['settlement'] else 'evidence_review'
    elif t == 'provider_decision_attached':
        s['evidence'][p['id']]=p
        if s['settlement']:
            s['needs_reassessment']=True
            s['status']='reassessment_required'
    elif t == 'item_ruled':
        s['rulings'][p['item_id']] = p
        s['verification'] = None
        s['approval'] = None
        s['status'] = 'evidence_review'
    elif t == 'route_reviewed':
        s['route_review']=p
        s['verification']=None
        s['approval']=None
        s['status']='evidence_review'
    elif t == 'verification_completed':
        s['verification'] = p
        s['approval'] = None
        s['status'] = 'ready_for_approval' if p['ready'] else 'needs_evidence'
    elif t == 'request_approved':
        s['approval'] = p
        s['status'] = 'request_prepared'
    elif t == 'message_drafted':
        s.setdefault('messages', []).append({**p, 'status': 'draft'})
    elif t == 'message_approved':
        m = next(m for m in s['messages'] if m['id'] == p['id'])
        m.update(status='held' if m.get('hold') else 'delivered', approved_by=p['by'])
        if not s['settlement']:
            s['status'] = 'awaiting_response'
    elif t == 'message_released':
        for m in s['messages']:
            if m['id'] in p['ids']:
                m['status'] = 'delivered'
    elif t == 'reply_recorded':
        s.setdefault('replies', []).append(p)
    elif t == 'hold_changed':
        s['hold'] = p['held']
    elif t == 'settlement_recorded':
        s['settlement'] = p
        s['status'] = 'awaiting_receipts'
    elif t == 'receipt_matched':
        s['receipts'].append(p)
        paid = sum(r['amount_cents'] + r.get('fee_cents', 0) for r in s['receipts'])
        s['status'] = 'reconciled' if paid == sum(s['settlement']['allocations'].values()) else 'partially_received'
    if t in ('evidence_added', 'item_ruled', 'route_reviewed', 'verification_completed'):
        for m in s.get('messages', []):  # new facts invalidate unsent drafts
            if m['status'] in ('draft', 'held'):
                m['status'] = 'superseded'
    s['revision'] = event['revision']
    return s


def totals(case):
    agreed = sum(case['settlement']['allocations'].values()) if case['settlement'] else 0
    received = sum(r['amount_cents'] for r in case['receipts'])
    fees = sum(r.get('fee_cents', 0) for r in case['receipts'])
    return {'requested_cents': sum(i['requested_cents'] for i in case['items']),
            'proposed_cents': (case['verification'] or {}).get('proposed_cents', 0),
            'agreed_cents': agreed, 'received_cents': received, 'fees_cents': fees,
            'outstanding_cents': agreed - received - fees,
            'coverage': 'Provider decision only; workflow does not adjudicate coverage'}


def valuation(replacement_cents, depreciation_cents, deductible_cents, limit_cents, repair_cents):
    """Illustrative single-loss policy scenario, not statutory ACV or AirCover rules."""
    for n in (replacement_cents, depreciation_cents, deductible_cents, limit_cents, repair_cents):
        cents(n)
    require(depreciation_cents <= replacement_cents, 'Depreciation exceeds replacement estimate')
    acv = replacement_cents - depreciation_cents
    initial = min(limit_cents, max(0, min(acv, repair_cents) - deductible_cents))
    eventual = min(limit_cents, max(0, min(replacement_cents, repair_cents) - deductible_cents))
    return {'illustrative_acv_cents': acv, 'initial_scenario_cents': initial,
            'conditional_additional_cents': eventual - initial,
            'assumptions': 'Hypothetical repair/replacement policy: subtract deductible before applying limit. Additional recovery requires policy eligibility and repair proof. Not a coverage decision.'}
