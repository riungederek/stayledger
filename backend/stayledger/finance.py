"""Pure finance rules: candidate search, sandbox checks, lessons and stories. No SQLite, no I/O.

Money is integer USD cents. bps are integer ceilings used only for limit checks; money never comes from bps.
The service (ledger) builds these plain dicts and calls the same functions the agent previews:

  line      {bank_id, posted_on, amount_cents (signed), currency, counterparty, memo}   memo: untrusted, never decides
  snapshot  [allocation] from allocations(case, open_escalations) over every case:
            {case_id, payer, outstanding_cents, counterparty|None, loss_date, items:[name], letter,
             photos:[evidence id], open_escalation:'D-n'|None}
  sandbox   {id, sandbox:{auto_match_ceiling_cents, max_fee_bps, agent_payers, always_escalate}, proposed_by} | None
  lesson    {id:'L-n', status, action, pattern:{payer, counterparty, min_bps, max_bps},
             sources:[{decision, case_id, bank_id, shortfall_bps}], accepted_by, ...}   any status; only active ones apply
  record    {decision:'D-n', case_id, payer, counterparty, bps, classify_as}            a real resolved bank-line decision
  trail     trail() below (§9.1); story() reads nothing else.
"""
import re
from datetime import date, datetime
from .domain import cents, digest, require

MATCH_WINDOW_BPS, MATCH_WINDOW_DAYS = 2000, 120
SANDBOX_KEYS = {'auto_match_ceiling_cents', 'max_fee_bps', 'agent_payers', 'always_escalate'}
PATTERN_KEYS = {'payer', 'counterparty', 'min_bps', 'max_bps'}
PRIORITY = ('outgoing', 'no_sandbox', 'no_candidate', 'ambiguous', 'payer_not_allowed', 'over_ceiling', 'no_lesson',
            'fee_over_limit', 'fee_always_escalates')
CHECK_FAILS = {'payer_allowed': 'payer_not_allowed', 'auto_match_ceiling': 'over_ceiling',
               'max_fee': 'fee_over_limit', 'fee_always_escalates': 'fee_always_escalates'}


def _ascii(s):
    return re.sub(r'[^\x00-\x7f]', ' ', s).upper()  # look-alike Unicode never matches ASCII


def tokens(s):
    return set(re.findall(r'[A-Z0-9]+', _ascii(s)))


def bps(part, whole):
    return -(-part * 10000 // whole)  # ceiling: rounding only makes limit checks stricter


def money(c):
    require(type(c) is int, 'Money is integer cents')
    d, r = divmod(abs(c), 100)
    return ('-' if c < 0 else '') + f'${d:,}' + (f'.{r:02d}' if r else '')


def pct(b):
    require(type(b) is int, 'Percentages are integer bps')
    w, r = divmod(abs(b), 100)
    return ('-' if b < 0 else '') + str(w) + (f'.{r:02d}'.rstrip('0') if r else '') + '%'


def rng(lo, hi):
    return f'{pct(lo)}–{pct(hi)}'


def _day(s):
    return datetime.fromisoformat(s).date()


def _is_date(s):
    try:
        return isinstance(s, str) and bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}', s)) and bool(date.fromisoformat(s))
    except ValueError:
        return False


def outstanding(case):
    """{payer: allocation − Σ(amount + fee)} over that payer's receipts."""
    alloc = (case.get('settlement') or {}).get('allocations', {})
    return {p: a - sum(r['amount_cents'] + r.get('fee_cents', 0) for r in case['receipts'] if r['payer'] == p)
            for p, a in alloc.items()}


def allocations(case, open_escalations=None):
    """Snapshot rows for one settled, unheld, current case, every payer (decide skips outstanding 0)."""
    st = case.get('settlement')
    if not st or case['hold'] or case['needs_reassessment']:
        return []
    names = {i['id']: i['name'] for i in case['items']}
    items = [names[x['item_id']] for x in (case.get('verification') or {}).get('findings', [])
             if x['status'] == 'supported_for_request']
    photos = sorted(k for k, e in case['evidence'].items() if e.get('assertion') == 'new_damage')
    owed = outstanding(case)
    return [{'case_id': case['id'], 'payer': payer, 'outstanding_cents': owed[payer],
             'counterparty': (st.get('counterparties') or {}).get(payer), 'loss_date': case['loss_date'], 'items': items,
             'letter': st['source_id'], 'photos': photos, 'open_escalation': (open_escalations or {}).get((case['id'], payer))}
            for payer in sorted(st['allocations'])]


def validate_sandbox(sb):
    require(isinstance(sb, dict) and set(sb) == SANDBOX_KEYS, 'Sandbox needs exactly: ' + ', '.join(sorted(SANDBOX_KEYS)))
    require(cents(sb['auto_match_ceiling_cents']) > 0, 'Auto-match ceiling must be positive cents')
    require(type(sb['max_fee_bps']) is int and 0 <= sb['max_fee_bps'] <= MATCH_WINDOW_BPS,
            f'max_fee_bps must be an integer from 0 to {MATCH_WINDOW_BPS}')
    for k in ('agent_payers', 'always_escalate'):
        v = sb[k]
        require(isinstance(v, list) and all(isinstance(x, str) for x in v) and len(set(v)) == len(v), f'{k} must list distinct names')
    require(set(sb['agent_payers']) <= {'guest', 'platform'}, 'Agent payers are guest or platform; insurer always escalates')
    require({'insurer', 'outgoing'} <= set(sb['always_escalate']) <= {'insurer', 'outgoing', 'fee'},
            'always_escalate must include insurer and outgoing, and may add only fee')
    return sb


def validate_pattern(p, counterparties=()):
    """A lesson pattern; for agent proposals pass every source line's counterparty."""
    require(isinstance(p, dict) and set(p) == PATTERN_KEYS, 'Lesson pattern needs exactly: ' + ', '.join(sorted(PATTERN_KEYS)))
    require(p['payer'] == 'platform', 'Lessons cover platform shortfalls only; guest shortfalls go to a human')
    cp = p['counterparty']
    require(isinstance(cp, str) and 2 <= len(cp) <= 40 and tokens(cp), 'Lesson counterparty must be 2–40 characters with letters or digits')
    require(all(type(p[k]) is int for k in ('min_bps', 'max_bps')) and 0 <= p['min_bps'] <= p['max_bps'] <= 10000,
            'Lesson range must be integer bps with 0 ≤ min ≤ max ≤ 10000')
    require(all(tokens(cp) <= tokens(c) for c in counterparties), 'Lesson counterparty must appear in every source line')
    return p


def covers(p, payer, counterparty, s, x):
    t = tokens(p['counterparty'])
    return (type(s) is int and s > 0 and payer == p['payer'] and bool(t) and t <= tokens(counterparty)
            and p['min_bps'] <= x <= p['max_bps'])


def best_lesson(lessons, payer, counterparty, s, x):
    """The active covering lesson with the narrowest range, then the lowest number."""
    hits = [l for l in lessons if l['status'] == 'active' and covers(l['pattern'], payer, counterparty, s, x)]
    return min(hits, key=lambda l: (l['pattern']['max_bps'] - l['pattern']['min_bps'], int(l['id'].split('-')[1])), default=None)


def lesson_view(l):
    p = l['pattern']
    return {'id': l['id'], 'range': [p['min_bps'], p['max_bps']], 'counterparty': p['counterparty'],
            'accepted_by': l.get('accepted_by'), 'sources': l['sources']}


def case_view(a):
    return {'case_id': a['case_id'], 'payer': a['payer'], 'payer_name': a['counterparty'], 'items': a['items'],
            'letter': a['letter'], 'photos': a['photos'], 'outstanding_cents': a['outstanding_cents']}


def line_view(line):
    return {k: line[k] for k in ('bank_id', 'posted_on', 'amount_cents', 'currency', 'counterparty')}  # never the memo


def trail(outcome, reason, **fields):
    """The v1 bank-line decision trail (§9.1), every key present. No timestamps, so stories are byte-identical across runs."""
    t = {'v': 1, 'outcome': outcome, 'reason': reason, 'line': None, 'case': None, 'candidates': [], 'considered': [],
         'shortfall': None, 'lesson': None, 'sandbox': None, 'steps': [], 'action': None, 'resolution': None,
         'lesson_changes': [], 'agent': None}
    require(set(fields) <= set(t), 'Unknown trail field')
    return {**t, **fields}


def _chk(check, value, limit, passed):
    return {'check': check, 'value': value, 'limit': limit, 'passed': passed}


def _why_not(a, line):
    amt, o, t = line['amount_cents'], a['outstanding_cents'], tokens(a.get('counterparty') or '')
    if not t: return 'no_counterparty'
    if not t <= tokens(line['counterparty']): return 'counterparty'
    if not 0 <= (_day(line['posted_on']) - _day(a['loss_date'])).days <= MATCH_WINDOW_DAYS: return 'date_window'
    if amt > o: return 'overpayment'
    if bps(o - amt, o) > MATCH_WINDOW_BPS: return 'shortfall_window'
    if a.get('open_escalation'): return 'open_escalation'  # a human is still deciding about this allocation
    return None


def decide(line, snapshot, lessons, sandbox):
    """§7.2–7.3 and §0: {outcome: act|escalate, reason, action, trail}. The memo never takes part; 2+ candidates escalate."""
    amt, cp = line['amount_cents'], line['counterparty']
    fails, steps, cands, considered = set(), [_chk('direction', amt, 0, amt > 0)], [], []
    chosen = shortfall = lesson = action = None
    if amt <= 0:
        fails.add('outgoing')
    else:
        for a in snapshot:
            if a['outstanding_cents'] > 0:
                why = _why_not(a, line)
                if why:
                    considered.append({'case_id': a['case_id'], 'payer': a['payer'], 'why_not': why})
                else:
                    cands.append(a)
        steps.append(_chk('candidates', len(cands), 1, len(cands) == 1))
        if len(cands) == 1:
            chosen = cands[0]
        else:
            fails.add('ambiguous' if cands else 'no_candidate')
    if sandbox is None:
        fails.add('no_sandbox')
    sb, checks = (sandbox or {}).get('sandbox'), [_chk('sandbox_active', sandbox['id'], None, True)] if sandbox else None
    if chosen:
        o, payer = chosen['outstanding_cents'], chosen['payer']
        s = o - amt
        x = bps(s, o)
        shortfall = {'cents': s, 'bps': x}
        if s > 0:
            best = best_lesson(lessons, payer, cp, s, x)
            lesson = best and lesson_view(best)
            steps.append(_chk('lesson', x, lesson and lesson['range'], bool(best)))
            if not best:
                fails.add('no_lesson')
        if sb:
            checks += [_chk('payer_allowed', payer, sorted(sb['agent_payers']), payer in sb['agent_payers']),
                       _chk('auto_match_ceiling', amt, sb['auto_match_ceiling_cents'], amt <= sb['auto_match_ceiling_cents'])]
            if s > 0:
                checks += [_chk('max_fee', x, sb['max_fee_bps'], x <= sb['max_fee_bps']),
                           _chk('fee_always_escalates', 'fee', sorted(sb['always_escalate']), 'fee' not in sb['always_escalate'])]
            fails |= {CHECK_FAILS[c['check']] for c in checks if not c['passed']}
        if s == 0 or lesson:
            action = {'command': 'record_receipt', 'case_id': chosen['case_id'],
                      'payload': {'bank_id': line['bank_id'], 'payer': payer, 'amount_cents': amt, 'currency': 'USD',
                                  'fee_cents': s if lesson else 0, 'lesson_id': lesson and lesson['id']}}
    reason = next((r for r in PRIORITY if r in fails), 'lesson_fee' if shortfall and shortfall['cents'] else 'exact_match')
    outcome = 'act' if reason in ('exact_match', 'lesson_fee') else 'escalate'
    t = trail('acted' if outcome == 'act' else 'escalated', reason, line=line_view(line),
              case=chosen and case_view(chosen), considered=considered,
              candidates=[{'case_id': a['case_id'], 'payer': a['payer'], 'outstanding_cents': a['outstanding_cents'],
                           'shortfall_cents': a['outstanding_cents'] - amt,
                           'shortfall_bps': bps(a['outstanding_cents'] - amt, a['outstanding_cents'])} for a in cands],
              shortfall=shortfall, lesson=lesson, sandbox=sandbox and {'id': sandbox['id'], 'checks': checks},
              steps=steps, action=action)
    return {'outcome': outcome, 'reason': reason, 'action': action, 'trail': t}


def evaluate(pattern, action, records, sources):
    """§8.3 replay over real past resolutions only. Passes iff every covered record agrees, one is covered, and every source is."""
    results = []
    for r in records:
        cov = covers(pattern, r['payer'], r['counterparty'], r['bps'], r['bps'])
        results.append({'record': r['decision'], 'case_id': r['case_id'], 'bps': r['bps'],
                        'human': r['classify_as'], 'covered': cov, 'agrees': r['classify_as'] == action if cov else None})
    by_id = {x['record']: x for x in results}
    passed = (all(x['agrees'] for x in results if x['covered']) and any(x['covered'] for x in results)
              and all(by_id.get(s['decision'], {}).get('agrees') is True for s in sources))
    return {'lesson_hash': digest([pattern, action]), 'suite': 'lesson-regression-v1', 'passed': passed, 'results': results}


def supports(pattern, records):
    """Human platform_fee resolutions inside the lesson's current range. Agent applications are never records."""
    return [{'decision': r['decision'], 'case_id': r['case_id'], 'bps': r['bps']} for r in records
            if r['classify_as'] == 'platform_fee'
            and covers(pattern, r['payer'], r['counterparty'], r['bps'], r['bps'])]


def narrow(lo, hi, x, sup):
    if sup and all(s < x for s in sup): return lo, max(sup)
    if sup and all(s > x for s in sup): return min(sup), hi
    return None  # suspend: no support, support on both sides, or a support equal to x


def narrow_lesson(lesson, x, records, contradicted_by):
    """§8.5 contradiction at x bps -> (lesson', change). Only ever shrinks the range or suspends."""
    p = lesson['pattern']
    sup = supports(p, records)
    to = narrow(p['min_bps'], p['max_bps'], x, [s['bps'] for s in sup])
    new = ({**lesson, 'status': 'active', 'pattern': {**p, 'min_bps': to[0], 'max_bps': to[1]}} if to
           else {**lesson, 'status': 'suspended'})
    return new, {'id': lesson['id'], 'from': [p['min_bps'], p['max_bps']], 'to': list(to) if to else None,
                 'status': new['status'], 'contradicted_by': contradicted_by, 'supported_by': sup}


P = "This {AMT} is {WHO}'s payment for the {ITEMS} on case {CASE} (bank line {BL}, decision letter {LETTER}, photos {PHOTOS})."
E = ("I didn't book this {AMT} from {WHO} (bank line {BL}). It looks like {WHO}'s payment for the {ITEMS} on case {CASE} "
     "(decision letter {LETTER}, photos {PHOTOS}).")
S = "It's {SHORT} short ({PCT})."
LINE_STORIES = {
    'exact_match': P + " It matches what {WHO} still owed exactly, and it's within your {CEIL} auto-match limit, so I didn't ask you.",
    'lesson_fee': P + ' ' + S + " On case {SRC} you told me a shortfall like this is {WHO}'s fee, so I booked it as a fee "
                  "(lesson {L}, accepted by {ACC}). It's within your {CEIL} auto-match limit and your {FEELIM} fee limit, so I didn't ask you.",
    'no_lesson': E + ' ' + S + " You haven't told me yet whether a shortfall like this from {WHO} is a fee or a partial payment. Which is it?",
    'fee_over_limit': E + ' ' + S + " Lesson {L} (from case {SRC}) says {WHO} shortfalls of {RANGE} are fees, but {PCT} is over "
                      "your {FEELIM} fee limit, so I asked you.",
    'over_ceiling': E + " {AMT} is over your {CEIL} auto-match limit, so I asked you.",
    'over_ceiling+lesson': E + ' ' + S + " Lesson {L} (from case {SRC}) says that's {WHO}'s fee, but {AMT} is over your {CEIL} "
                           "auto-match limit, so I asked you.",
    'payer_not_allowed': E + " Your limits don't let me handle {payer} payments alone, so I asked you.",
    'fee_always_escalates': E + ' ' + S + " You asked me to check every fee with you.",
    'memo_flag': E + " The memo looks like {A} {KIND}, not a payout, so I asked you.",
    'agent_escalated': E + " I wasn't confident, so I asked you.",
    'no_sandbox': "I didn't book this {AMT} from “{CP}” (bank line {BL}): you haven't set my limits yet, so I won't touch money.",
    'no_candidate': "I couldn't match this {AMT} from “{CP}” (bank line {BL}) to any settled case that is expecting it, so I left "
                    "it unmatched and asked you. No cash was recorded.",
    'ambiguous': "This {AMT} from “{CP}” (bank line {BL}) could belong to {N} cases ({CASES}), so I asked you to pick.",
    'outgoing': "This {AMT} is going out to “{CP}” (bank line {BL}). Money going out always comes to you.",
}
RESOLVED_STORIES = {
    'platform_fee': "{WHO}'s fee: {AMT} from {WHO} (bank line {BL}) is recorded on case {CASE} and {SHORT} ({PCT}) is booked as {WHO}'s fee.",
    'partial_payment': "a partial payment: {AMT} from {WHO} (bank line {BL}) is recorded on case {CASE} and {SHORT} is still outstanding.",
    'full_payment': "a full payment: {AMT} from {WHO} (bank line {BL}) is recorded on case {CASE}.",
    'not_a_recovery': "not a recovery: bank line {BL} ({AMT}) stays unmatched and no cash was recorded.",
}
NARROWED = ("That contradicts lesson {L}, so I narrowed it from {OLD} to {NEW}, the range its supporting cases cover ({SUP}). "
            "It stays active.")
SUSPENDED = ("That contradicts lesson {L} and none of its supporting cases fit what's left, so I stopped using it. "
             "A new lesson needs your approval.")


def _free(s):
    return s[:40] if isinstance(s, str) and s else 'unreadable'  # human-entered free text, cut


def _m(v):
    return money(v) if type(v) is int else 'unreadable'


def _p(v):
    return pct(v) if type(v) is int else 'unreadable'


def _values(t):
    line, case, les, res, sh = t['line'] or {}, t['case'] or {}, t['lesson'] or {}, t['resolution'] or {}, t['shortfall'] or {}
    limits = {c['check']: c['limit'] for c in (t['sandbox'] or {}).get('checks') or []}
    short = (res.get('shortfall_cents'), res.get('shortfall_bps')) if t['outcome'] == 'resolved' else (sh.get('cents'), sh.get('bps'))
    kind, amount = (t['agent'] or {}).get('memo_kind') or 'unknown', line.get('amount_cents')
    return {'AMT': _m(abs(amount) if type(amount) is int else amount), 'WHO': _free(case.get('payer_name') or case.get('payer')),
            'BL': line.get('bank_id'), 'CP': _free(line.get('counterparty')), 'payer': case.get('payer'),
            'CASE': case.get('case_id') or res.get('case_id'),
            'ITEMS': ' and '.join(_free(i).lower() for i in case.get('items') or []),
            'LETTER': case.get('letter'), 'PHOTOS': ' and '.join(case.get('photos') or []) or 'none',
            'SHORT': _m(short[0]), 'PCT': _p(short[1]), 'CEIL': _m(limits.get('auto_match_ceiling')),
            'FEELIM': _p(limits.get('max_fee')), 'L': les.get('id'), 'ACC': les.get('accepted_by'),
            'SRC': ' and '.join(dict.fromkeys(s['case_id'] for s in les.get('sources') or [])),
            'RANGE': rng(*les['range']) if les else '',
            'N': len(t['candidates']), 'CASES': ', '.join(c['case_id'] for c in t['candidates']),
            'KIND': kind, 'A': 'an' if kind[0] in 'aeiou' else 'a', 'BY': res.get('by'), 'E': res.get('escalation')}


def story(t):
    """Plain-language story from stored trail values only (§9.3): fixed phrases, money(), pct(), literal IDs."""
    v, r = _values(t), t['reason']
    if t['outcome'] == 'resolved':
        text = ('{BY} resolved {E} as ' + RESOLVED_STORIES[r]).format_map(v)
        for c in t['lesson_changes']:
            text += ' ' + (NARROWED if c['to'] else SUSPENDED).format(
                L=c['id'], OLD=rng(*c['from']), NEW=c['to'] and rng(*c['to']),
                SUP=', '.join(f"{s['case_id']} at {pct(s['bps'])}" for s in c['supported_by']))
        return text
    return LINE_STORIES[r + '+lesson' if r == 'over_ceiling' and t['lesson'] else r].format_map(v)
