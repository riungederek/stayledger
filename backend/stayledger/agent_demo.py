"""Narrated agent demo: photos in, investigator, coordinator, guest, platform, finance. Synthetic data, nothing sent.

python -m stayledger.agent_demo --db /tmp/agents.sqlite [--live] [--json]
--live lets the agents use the configured model (Ollama by default); without it they use templates and keyword rules.
"""
import argparse
import json
from .agents import claims_coordinator, evidence_investigator, finance_agent, get_provider
from .fixtures import CASE, EVIDENCE
from .service import Service

SANDBOX = {'auto_match_ceiling_cents': 100000, 'max_fee_bps': 500, 'agent_payers': ['guest', 'platform'],
           'always_escalate': ['insurer', 'outgoing']}


def money(c): return f'${c / 100:,.2f}'


def run(db, provider=None, say=print):
    svc, n = Service(db), [0]
    if svc.list_cases():
        raise SystemExit('Use a new database path; existing records are never reset by this script.')
    case_id = 'CL-2001'

    def cmd(actor, role, command, payload, cid=case_id):
        n[0] += 1
        return svc.command(actor, role, command, cid, payload, f'demo:{n[0]}', svc.get(cid)['case']['revision'] if cid else None)

    def latest(to): return next(m for m in reversed(svc.get(case_id)['case']['messages']) if m['to'] == to)

    say('HOST      uploads checkout photos and records for the Pacific Loft (sofa + coffee table, $1,200 asked)')
    svc.command('host-maya', 'claims_manager', 'create_case', case_id, CASE, 'demo:create')
    for e in EVIDENCE:
        if e['kind'] != 'provider_decision':
            cmd('intake', 'evidence_agent', 'add_evidence', e)

    first = evidence_investigator.run(svc, case_id, provider, 'inv-1')
    say(f"AGENT     Evidence investigator checked {len(first['trace'][1]['citations'])} records: {first['summary']}")
    for f in first['flags']:
        say(f"HOST      agrees with the investigator and excludes the {f['item_id']} (source {f['source']})")
        cmd('host-maya', 'claims_manager', 'rule_item', {'item_id': f['item_id'], 'decision': 'exclude', 'sources': [f['source']],
                                                          'reason': 'Investigator found this damage predates the stay.'})
    second = evidence_investigator.run(svc, case_id, provider, 'inv-2')
    say(f"AGENT     Evidence investigator re-checked: {second['summary']}")
    cmd('host-maya', 'claims_manager', 'approve_request', {})
    say(f"HOST      approves the supported request of {money(second['proposed_cents'])}")

    draft = claims_coordinator.draft_guest_request(svc, case_id, 'coord-1')['message']
    say(f"AGENT     Claims coordinator drafted {draft['id']} to the guest:\n          \"{draft['body']}\"")
    cmd('host-maya', 'claims_manager', 'approve_message', {'id': draft['id'], 'content_hash': draft['content_hash']})
    say(f"HOST      approves the exact text. {draft['id']} is delivered to the guest's inbox (in-app only)")

    text = "That's not on me. I'm not paying for a sofa."
    cmd('guest-portal', 'participant_portal', 'record_reply', {'message_id': draft['id'], 'from': 'guest', 'text': text})
    say(f'GUEST     replies: "{text}"')
    handled = claims_coordinator.handle_reply(svc, case_id, provider, 'coord-2')
    say(f"AGENT     Claims coordinator reads the reply as '{handled['stance']}'. {handled['next']}")
    claim = latest('platform')
    say(f"          \"{claim['body']}\"")
    cmd('host-maya', 'claims_manager', 'approve_message', {'id': claim['id'], 'content_hash': claim['content_hash']})
    say(f"HOST      approves. {claim['id']} is delivered to the Airbnb desk (simulated, in-app only)")

    decision = 'SIMULATED: reimbursement of USD 900.00 approved; payout follows minus a 3% processing fee.'
    cmd('airbnb-portal', 'participant_portal', 'record_reply', {'message_id': claim['id'], 'from': 'platform', 'text': decision})
    say(f'AIRBNB    replies: "{decision}"')
    cmd('intake', 'evidence_agent', 'add_evidence', {'id': 'DECISION-2001', 'kind': 'provider_decision', 'source': 'Airbnb desk reply',
                                                      'content': decision, 'observed_at': '2026-10-28T09:00:00+00:00'})
    cmd('finance-sam', 'finance_reviewer', 'record_settlement', {'source_id': 'DECISION-2001', 'allocations': {'platform': 90000},
                                                                  'counterparties': {'platform': 'Airbnb'}})
    say('FINANCE   records the agreed $900.00 from the platform. Received so far: $0.00 (approval is not cash)')

    cmd('finance-sam', 'finance_reviewer', 'propose_sandbox', {'id': 'SB-1', 'sandbox': SANDBOX}, '')
    cmd('finance-dana', 'finance_reviewer', 'activate_sandbox', {'id': 'SB-1'}, '')
    cmd('bank-feed', 'bank_feed', 'import_bank_line', {'bank_id': 'BL-2001', 'posted_on': '2026-11-02', 'amount_cents': 87300,
                                                       'currency': 'USD', 'counterparty': 'AIRBNB PAYMENTS', 'memo': 'AIRBNB PAYOUT'}, '')
    say('BANK      a line arrives: AIRBNB PAYOUT +$873.00')
    out = finance_agent.run(svc, provider, 'fin-1')
    for b, d in {**out['acted'], **out['escalated']}.items():
        story = svc.read('explain', d)['story']
        say(f"AGENT     Finance agent {'booked' if b in out['acted'] else 'escalated'} {b}: {story}")
    if 'BL-2001' in out['escalated']:
        cmd('finance-dana', 'finance_reviewer', 'resolve_escalation',
            {'escalation': out['escalated']['BL-2001'], 'classify_as': 'platform_fee', 'payer': 'platform'})
        say("HOST      answers the finance agent: the $27.00 gap is Airbnb's processing fee. Booked with the fee recorded")
        if provider is not None:  # a lesson needs the model to generalize the resolution; code re-validates it
            lessons = finance_agent.run(svc, provider, 'fin-2')['lessons']
            say(f"AGENT     Finance agent proposed lesson(s) {lessons or 'none'} for a human to accept once")
    f = svc.get(case_id)['finances']
    say(f"RESULT    agreed {money(f['agreed_cents'])}, received {money(f['received_cents'])}, fees {money(f['fees_cents'])}, "
        f"outstanding {money(f['outstanding_cents'])}. Event chain: {svc.integrity()['event_chain']}")
    return {'case': svc.get(case_id), 'investigation': second, 'reply': handled, 'finance': out}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', required=True); parser.add_argument('--live', action='store_true'); parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    result = run(args.db, get_provider() if args.live else None, (lambda *_: None) if args.json else print)
    if args.json:
        print(json.dumps(result, indent=2, default=str))
