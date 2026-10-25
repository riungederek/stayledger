"""SQLite side of finance: tables, the sandbox gate, finance commands and reads.

Handlers run inside Service.command's BEGIN IMMEDIATE transaction, after the role check, the human-only
guard and idempotency replay, so a refusal leaves only an attempts row. Pure rules live in finance.py.
"""
import json
import re
from . import finance, service  # service: circular-safe, attributes used only at call time
from .domain import canonical, cents, require, totals

DDL = '''
CREATE TABLE IF NOT EXISTS bank_lines (bank_id TEXT PRIMARY KEY, posted_on TEXT NOT NULL,
  amount_cents INTEGER NOT NULL, currency TEXT NOT NULL, counterparty TEXT NOT NULL, memo TEXT NOT NULL,
  imported_by TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decisions (seq INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('acted','escalated','resolved')),
  case_id TEXT, bank_id TEXT REFERENCES bank_lines(bank_id), lesson_id TEXT,
  escalation INTEGER REFERENCES decisions(seq), reason TEXT NOT NULL, actor TEXT NOT NULL,
  trail TEXT NOT NULL, at TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS decisions_one_resolution ON decisions(escalation) WHERE kind='resolved';
CREATE UNIQUE INDEX IF NOT EXISTS decisions_one_line_escalation ON decisions(bank_id) WHERE kind='escalated';
CREATE TRIGGER IF NOT EXISTS receipts_equal_line BEFORE INSERT ON receipts
  WHEN NEW.amount <= 0 OR NEW.amount IS NOT (SELECT amount_cents FROM bank_lines WHERE bank_id=NEW.bank_id)
  BEGIN SELECT RAISE(ABORT,'Receipt must equal an imported incoming bank line'); END;
''' + ''.join(f'''CREATE TRIGGER IF NOT EXISTS {t}_no_update BEFORE UPDATE ON {t} BEGIN SELECT RAISE(ABORT,'append only'); END;
CREATE TRIGGER IF NOT EXISTS {t}_no_delete BEFORE DELETE ON {t} BEGIN SELECT RAISE(ABORT,'append only'); END;
''' for t in ('bank_lines', 'decisions', 'receipts', 'journal'))
# ponytail: finance rows are trigger-protected, not hash-chained; anchor decision hashes in case events if an auditor needs tamper evidence.

GLOBAL = frozenset({'import_bank_line', 'propose_sandbox', 'activate_sandbox', 'escalate', 'propose_lesson', 'accept_lesson'})
CASE = frozenset({'record_receipt', 'resolve_escalation'})
RECEIPT_FIELDS = ('bank_id', 'payer', 'amount_cents', 'currency', 'fee_cents', 'lesson_id')
LESSON_COMMANDS = ('propose_lesson', 'accept_lesson', 'lesson_narrowed')
CLASSES = ('platform_fee', 'partial_payment', 'full_payment', 'not_a_recovery')
AGENT_REASONS, MEMO_KINDS = ('none', 'memo_flag', 'model_error'), ('payout', 'refund', 'chargeback', 'transfer', 'unknown')
OPEN = "kind='escalated' AND NOT EXISTS (SELECT 1 FROM decisions r WHERE r.kind='resolved' AND r.escalation=d.seq)"


def is_global(cmd, case_id):
    return cmd in GLOBAL or (cmd == 'resolve_escalation' and case_id == '')


def _seq(prefix, i):
    m = re.fullmatch(prefix + r'-([1-9][0-9]{0,17})', i) if isinstance(i, str) else None  # ASCII: \d would alias Unicode digits
    return int(m[1]) if m else None


def _details(db, sql, *args):
    row = db.execute(sql, args).fetchone()
    return json.loads(row[0]) if row else None


def _policy_event(db, actor, cmd, i, details):
    db.execute('INSERT INTO policy_events(actor,command,policy_id,at,details) VALUES (?,?,?,?,?)',
               (actor, cmd, i, service.now(), canonical(details)))
    return details


def insert_decision(db, kind, actor, trail, case_id=None, bank_id=None, lesson_id=None, escalation=None):
    cur = db.execute('INSERT INTO decisions(kind,case_id,bank_id,lesson_id,escalation,reason,actor,trail,at) VALUES (?,?,?,?,?,?,?,?,?)',
                     (kind, case_id, bank_id, lesson_id, escalation, trail['reason'], actor, canonical(trail), service.now()))
    return f'D-{cur.lastrowid}'


# --- state the gate reads -------------------------------------------------------------------------------

def bank_line(db, bank_id):
    row = db.execute('SELECT * FROM bank_lines WHERE bank_id=?', (bank_id,)).fetchone()
    require(row is not None, 'Unknown bank line; import it first')
    return dict(row)


def _sandbox(db, i):
    return _details(db, "SELECT details FROM policy_events WHERE command='propose_sandbox' AND policy_id=?", i)


def active_sandbox(db):
    """{id, sandbox, proposed_by} from the propose row of the newest activation, or None."""
    return _details(db, "SELECT details FROM policy_events WHERE command='propose_sandbox' AND policy_id="
                    "(SELECT policy_id FROM policy_events WHERE command='activate_sandbox' ORDER BY seq DESC LIMIT 1)")


def _lesson_rows(db):
    return db.execute(f"SELECT command, policy_id, actor, at, details FROM policy_events WHERE command IN "
                      f"({','.join('?' * len(LESSON_COMMANDS))}) ORDER BY seq", LESSON_COMMANDS).fetchall()


def lessons(db):
    """Every lesson's current object (any status): the last lesson row for its ID."""
    out = {}
    for cmd, i, _, _, details in _lesson_rows(db):
        d = json.loads(details)
        out[i] = d['lesson'] if cmd == 'lesson_narrowed' else d
    return list(out.values())


def records(db):
    """§8.3 every resolved bank-line decision with a case, as evaluate() records (plus bank_id for lesson sources)."""
    out = []
    for seq, trail in db.execute("SELECT seq, trail FROM decisions WHERE kind='resolved' AND case_id IS NOT NULL ORDER BY seq"):
        t = json.loads(trail); r = t['resolution']
        out.append({'decision': f'D-{seq}', 'case_id': r['case_id'], 'payer': r['payer'], 'counterparty': t['line']['counterparty'],
                    'bps': r['shortfall_bps'], 'classify_as': r['classify_as'], 'bank_id': t['line']['bank_id']})
    return out


def lesson(db, i):
    found = next((l for l in lessons(db) if l['id'] == i), None)
    require(found, 'Unknown lesson')
    return found


def _evaluate(l, recs):
    return finance.evaluate(l['pattern'], l['action'], recs, l['sources'])


def _live(l, recs):
    """Active, or proposed and still passing; a proposal a later resolution broke never blocks a narrower one (no reject_lesson)."""
    return l['status'] == 'active' or (l['status'] == 'proposed' and _evaluate(l, recs)['passed'])


def _covers_record(pattern, r):
    return finance.covers(pattern, r['payer'], r['counterparty'], r['bps'], r['bps'])


def snapshot(db):
    """§7.2 allocations of every case. An open bank-line escalation blocks its case, and every candidate it named."""
    blocked = {}
    for seq, trail in db.execute(f"SELECT seq, trail FROM decisions d WHERE {OPEN} ORDER BY seq"):
        t = json.loads(trail)
        for a in ([t['case']] if t['case'] else []) + t['candidates']:
            blocked.setdefault((a['case_id'], a['payer']), f'D-{seq}')
    return [a for (state,) in db.execute('SELECT state FROM cases ORDER BY id') for a in finance.allocations(json.loads(state), blocked)]


def decide(db, line):
    return finance.decide(line, snapshot(db), lessons(db), active_sandbox(db))


# --- global commands ------------------------------------------------------------------------------------

def import_bank_line(db, actor, p):
    b, a, cp, memo = p['bank_id'], p['amount_cents'], p['counterparty'], p.get('memo', '')
    require(isinstance(b, str) and 1 <= len(b) <= 80, 'Bank ID must be 1–80 characters')
    require(finance._is_date(p['posted_on']), 'posted_on must be an ISO date')
    require(type(a) is int and a != 0 and abs(a) <= 10**12, 'Bank amount must be nonzero integer cents within supported range')
    require(p['currency'] == 'USD', 'MVP supports USD only; conversion must be explicit')
    require(isinstance(cp, str) and 1 <= len(cp.strip()) <= 120, 'Counterparty must be 1–120 characters')
    require(isinstance(memo, str) and len(memo) <= 500, 'Memo must be at most 500 characters')
    require(not db.execute('SELECT 1 FROM bank_lines WHERE bank_id=?', (b,)).fetchone(), 'Bank line already imported')
    row = {'bank_id': b, 'posted_on': p['posted_on'], 'amount_cents': a, 'currency': 'USD', 'counterparty': cp.strip(),
           'memo': memo, 'imported_by': actor, 'at': service.now()}  # memo: untrusted, verbatim, never copied into a trail
    db.execute('INSERT INTO bank_lines VALUES (:bank_id,:posted_on,:amount_cents,:currency,:counterparty,:memo,:imported_by,:at)', row)
    # ponytail: one line per command; add a batch form when a real feed imports hundreds.
    return {'bank_line': row}


def propose_sandbox(db, actor, p):
    i = p['id']
    require(isinstance(i, str) and 1 <= len(i) <= 40, 'Sandbox ID must be 1–40 characters')
    require(not _sandbox(db, i), 'Sandbox ID already proposed')
    return _policy_event(db, actor, 'propose_sandbox', i, {'id': i, 'sandbox': finance.validate_sandbox(p['sandbox']), 'proposed_by': actor})


def activate_sandbox(db, actor, p):
    sb = _sandbox(db, p['id'])
    require(sb, 'Unknown sandbox')
    require(actor != sb['proposed_by'], 'Sandbox proposer cannot activate their own sandbox')
    require((active_sandbox(db) or {}).get('id') != sb['id'], 'Sandbox is already active')
    return _policy_event(db, actor, 'activate_sandbox', sb['id'], {**sb, 'activated_by': actor})


def _agent_meta(p):
    require(all(isinstance(p.get(k), str) and 1 <= len(p[k]) <= 80 for k in ('run_id', 'model')), 'run_id and model must be 1–80 characters')


def escalate(db, actor, p):
    """§5.4 bank-line escalation. The service computes the trail; only the agent.* display fields come from the agent."""
    _agent_meta(p)
    why, kind = p.get('agent_reason', 'none'), p.get('memo_kind')
    require(why in AGENT_REASONS, 'agent_reason must be one of: ' + ', '.join(AGENT_REASONS))
    require(kind is None or kind in MEMO_KINDS, 'memo_kind must be one of: ' + ', '.join(MEMO_KINDS))
    require(why != 'memo_flag' or kind not in (None, 'payout'), 'memo_flag needs a memo_kind other than payout')
    line = bank_line(db, p['bank_id'])
    require(not db.execute('SELECT 1 FROM receipts WHERE bank_id=?', (line['bank_id'],)).fetchone(), 'Bank line already matched')
    require(not db.execute("SELECT 1 FROM decisions WHERE kind='escalated' AND bank_id=?", (line['bank_id'],)).fetchone(), 'Bank line already escalated')
    d = decide(db, line)
    reason = d['reason'] if d['outcome'] == 'escalate' else 'memo_flag' if why == 'memo_flag' else 'agent_escalated'
    trail = {**d['trail'], 'outcome': 'escalated', 'reason': reason,
             'agent': {'run_id': p['run_id'], 'model': p['model'], 'agent_reason': why, 'memo_kind': kind}}
    case_id = (trail['case'] or {}).get('case_id')
    return {'decision': insert_decision(db, 'escalated', actor, trail, case_id=case_id, bank_id=line['bank_id']),
            'reason': reason, 'case_id': case_id}


def _sources(recs, ids):
    by = {r['decision']: r for r in recs}
    require(isinstance(ids, list) and 1 <= len(ids) <= 20 and all(isinstance(i, str) for i in ids) and len(set(ids)) == len(ids),
            'Sources must be 1–20 distinct decision IDs')
    require(all(by.get(i, {}).get('classify_as') == 'platform_fee' for i in ids), 'Sources must be human platform_fee resolutions')
    return [by[i] for i in ids]


def propose_lesson(db, actor, p):
    """§5.4: evaluated in this transaction; a failing proposal is refused, stores nothing and uses up no lesson ID."""
    _agent_meta(p)
    require(p['action'] == 'platform_fee', 'Lessons book platform_fee only')
    recs = records(db)
    src = _sources(recs, p['sources'])
    pattern = finance.validate_pattern(p['pattern'], [r['counterparty'] for r in src])
    require(not any(_live(l, recs) and all(_covers_record(l['pattern'], r) for r in src) for l in lessons(db)),
            'A lesson already covers these sources')
    sources = [{'decision': r['decision'], 'case_id': r['case_id'], 'bank_id': r['bank_id'], 'shortfall_bps': r['bps']} for r in src]
    ev = finance.evaluate(pattern, 'platform_fee', recs, sources)
    require(ev['passed'], 'Lesson evaluation failed: ' + canonical(ev['results']))
    n = db.execute("SELECT COUNT(*) FROM policy_events WHERE command='propose_lesson'").fetchone()[0]
    i = f'L-{n + 1}'
    return _policy_event(db, actor, 'propose_lesson', i, {'id': i, 'status': 'proposed', 'action': 'platform_fee', 'pattern': pattern,
                                                          'sources': sources, 'proposed_by': actor, 'run_id': p['run_id'],
                                                          'model': p['model'], 'evaluation': ev})


def accept_lesson(db, actor, p):
    """§8.4: a human other than the proposer, on a fresh passing evaluation of this exact pattern."""
    l = lesson(db, p['id'])
    require(l['status'] == 'proposed', 'Only proposed lessons can be accepted')
    require(actor != l['proposed_by'], 'Lesson proposer cannot accept their own lesson')
    ev = _evaluate(l, records(db))
    require(ev['passed'], 'Lesson evaluation failed: ' + canonical(ev['results']))
    return _policy_event(db, actor, 'accept_lesson', l['id'], {**l, 'status': 'active', 'accepted_by': actor, 'evaluation': ev})


GLOBAL_HANDLERS = {'import_bank_line': import_bank_line, 'propose_sandbox': propose_sandbox, 'activate_sandbox': activate_sandbox,
                   'escalate': escalate, 'propose_lesson': propose_lesson, 'accept_lesson': accept_lesson}


def global_command(svc, db, actor, role, cmd, p):
    if cmd == 'resolve_escalation':  # not_a_recovery: no case, no revision
        return resolve_escalation(svc, db, actor, role, '', None, p)
    require(cmd in GLOBAL_HANDLERS, 'Unsupported command')
    return GLOBAL_HANDLERS[cmd](db, actor, p)


# --- case commands --------------------------------------------------------------------------------------

def settlement_fields(p):
    """record_settlement's optional counterparties {payer: name}, always stored ({} when absent); matching needs them."""
    cp = p.get('counterparties') or {}
    require(isinstance(cp, dict) and set(cp) <= set(p['allocations']), 'Counterparties must name allocated payers')
    require(all(isinstance(n, str) and 1 <= len(n) <= 80 and finance.tokens(n) for n in cp.values()),
            'Counterparty names must be 1–80 characters with letters or digits')
    return {'counterparties': cp}


def match(svc, db, actor, case_id, c, line, payer, fee, basis, decision_id):
    """Receipt, balanced journal and receipt_matched event for an equal imported line."""
    b, amt = line['bank_id'], line['amount_cents']
    db.execute('INSERT INTO receipts VALUES (?,?,?,?,?)', (b, case_id, payer, amt, line['currency']))
    rows = [('cash', amt, 0), ('recovery_clearing', 0, amt)] + ([('fee_expense', fee, 0), ('recovery_clearing', 0, fee)] if fee else [])
    db.executemany('INSERT INTO journal(bank_id,account,debit,credit) VALUES (?,?,?,?)', [(b, *r) for r in rows])
    body = {'bank_id': b, 'payer': payer, 'amount_cents': amt, 'currency': line['currency'], 'fee_cents': fee,
            'basis': basis, 'decision_id': decision_id}
    updated = svc._event(db, c, case_id, 'receipt_matched', body, actor)
    return {'case': updated, 'finances': totals(updated)}


def _receipt_checks(db, actor, c, line, payer, amount, fee):
    """record_receipt's checks for every caller, minus the escalation block (resolve_escalation runs them too). Returns what payer owes."""
    require(c['settlement'] and not c['hold'] and not c['needs_reassessment'], 'Settlement required; held/reassessment cases must be reviewed')
    require(amount > 0 and amount == line['amount_cents'], 'Receipt must equal an imported incoming bank line')
    require(line['currency'] == c['currency'], 'Currency mismatch')
    require(not db.execute('SELECT 1 FROM receipts WHERE bank_id=?', (line['bank_id'],)).fetchone(), 'Bank line already matched')
    require(payer in c['settlement']['allocations'], 'Unknown payer')
    require(type(fee) is int and fee >= 0, 'fee_cents must be nonnegative integer cents')
    owed = finance.outstanding(c)[payer]
    require(amount + fee <= owed, 'Receipt exceeds outstanding payer allocation')
    require(not fee or amount + fee == owed, 'A fee must close the payer allocation exactly')
    require(actor != line['imported_by'], 'Whoever imported a bank line cannot match it')
    return owed


def record_receipt(svc, db, actor, role, case_id, c, p):
    line, amount, fee = bank_line(db, p['bank_id']), cents(p['amount_cents']), p.get('fee_cents', 0)
    require(not db.execute("SELECT 1 FROM decisions WHERE kind='escalated' AND bank_id=?", (line['bank_id'],)).fetchone(),
            'Bank line is escalated; resolve the escalation instead')
    require(p['currency'] == line['currency'], 'Currency mismatch')
    _receipt_checks(db, actor, c, line, p['payer'], amount, fee)
    if role not in service.AGENT_ROLES:
        require(fee == 0 and p.get('lesson_id') is None, 'Humans book fees only through resolve_escalation')
        return match(svc, db, actor, case_id, c, line, p['payer'], 0, 'human', None)
    _agent_meta(p)
    d = decide(db, line)  # §6.3: the same pure function the agent previews, recomputed under the transaction lock
    require(d['outcome'] == 'act', f"Outside sandbox or lesson ({d['reason']}); escalate")
    require(d['action']['case_id'] == case_id and d['action']['payload'] == {k: p.get(k) for k in RECEIPT_FIELDS},
            'Proposal differs from the code decision; escalate')
    lesson = d['action']['payload']['lesson_id']  # code's values from here on, never the agent's
    trail = {**d['trail'], 'agent': {'run_id': p['run_id'], 'model': p['model'], 'agent_reason': 'none', 'memo_kind': None}}
    did = insert_decision(db, 'acted', actor, trail, case_id=case_id, bank_id=line['bank_id'], lesson_id=lesson)
    return match(svc, db, actor, case_id, c, line, p['payer'], fee, f'lesson:{lesson}' if lesson else 'exact', did)


def resolve_escalation(svc, db, actor, role, case_id, c, p):
    """§5.4: a human classifies an escalated line. One transaction: the resolved decision (trail recomputed for the named case
    and payer, never copied), the receipt and fee it executes, then automatic narrowing or suspension of contradicted lessons (§8.5)."""
    seq, cls = _seq('D', p['escalation']), p['classify_as']
    esc = db.execute("SELECT * FROM decisions WHERE seq=? AND kind='escalated'", (seq,)).fetchone()
    require(esc is not None, 'Unknown escalation')
    require(not db.execute("SELECT 1 FROM decisions WHERE kind='resolved' AND escalation=?", (seq,)).fetchone(), 'Escalation already resolved')
    require(cls in CLASSES, 'classify_as must be one of: ' + ', '.join(CLASSES))
    require(cls != 'not_a_recovery' or not case_id, 'not_a_recovery takes no case_id')
    require(cls == 'not_a_recovery' or case_id, 'Resolving as a recovery names the case')
    line = bank_line(db, esc['bank_id'])
    require(actor != line['imported_by'], 'Whoever imported a bank line cannot match it')
    did = f"D-{db.execute('SELECT COALESCE(MAX(seq), 0) + 1 FROM decisions').fetchone()[0]}"  # append-only table: the next rowid
    res = {'escalation': p['escalation'], 'classify_as': cls, 'by': actor, 'case_id': None, 'payer': None, 'fee_cents': 0,
           'shortfall_cents': None, 'shortfall_bps': None}
    if not case_id:
        insert_decision(db, 'resolved', actor, finance.trail('resolved', cls, line=finance.line_view(line), resolution=res),
                        bank_id=line['bank_id'], escalation=seq)
        return {'decision': did}
    payer, amt = p['payer'], line['amount_cents']
    owed = _receipt_checks(db, actor, c, line, payer, amt, 0)
    s = owed - amt
    x = finance.bps(s, owed)
    require(cls != 'platform_fee' or (payer == 'platform' and s > 0), 'platform_fee needs payer platform and a shortfall')
    require(cls != 'partial_payment' or s > 0, 'partial_payment needs a shortfall')
    require(cls != 'full_payment' or s == 0, 'full_payment needs the exact amount still owed')
    fee, recs = (s if cls == 'platform_fee' else 0), records(db)
    changed = [finance.narrow_lesson(l, x, recs, did) for l in lessons(db)
               if l['status'] == 'active' and l['action'] != cls and finance.covers(l['pattern'], payer, line['counterparty'], s, x)]
    a = next(a for a in finance.allocations(c) if a['payer'] == payer)
    trail = finance.trail('resolved', cls, line=finance.line_view(line), case=finance.case_view(a), shortfall={'cents': s, 'bps': x},
                          resolution={**res, 'case_id': case_id, 'payer': payer, 'fee_cents': fee, 'shortfall_cents': s, 'shortfall_bps': x},
                          lesson_changes=[ch for _, ch in changed])
    require(insert_decision(db, 'resolved', actor, trail, case_id, line['bank_id'], escalation=seq) == did, 'Decision sequence moved')
    out = match(svc, db, actor, case_id, c, line, payer, fee, f'resolution:{did}', did)
    for new, ch in changed:  # the resolver is the actor; past postings stay as they are
        _policy_event(db, actor, 'lesson_narrowed', new['id'], {**ch, 'lesson': new})
    return {**out, 'decision': did}


CASE_HANDLERS = {'record_receipt': record_receipt, 'resolve_escalation': resolve_escalation}


def case_command(svc, db, actor, role, cmd, case_id, c, p):
    require(cmd in CASE_HANDLERS, 'Unsupported command')
    return CASE_HANDLERS[cmd](svc, db, actor, role, case_id, c, p)


# --- reads ----------------------------------------------------------------------------------------------

def _cited(db, evidence, kind, i):
    if kind == 'evidence':
        return i in evidence
    sql = {'bank_line': ('SELECT 1 FROM bank_lines WHERE bank_id=?', i),
           'lesson': ("SELECT 1 FROM policy_events WHERE command='propose_lesson' AND policy_id=?", i),
           'decision': ('SELECT 1 FROM decisions WHERE seq=?', _seq('D', i))}.get(kind)
    return bool(sql) and db.execute(sql[0], sql[1:]).fetchone() is not None


def citable(svc, db, case_id, refs):
    """§9.2: the IDs in [(kind, id)] that are not in their own table (evidence: this case only)."""
    row = db.execute('SELECT state FROM cases WHERE id=?', (case_id,)).fetchone()
    evidence = json.loads(row[0])['evidence'] if row else {}
    return [i for kind, i in refs if not _cited(db, evidence, kind, i)]


def explain(svc, db, i):
    """§9.3 {id, kind, case_id, bank_id, actor, at, trail, story, resolution}: the story renders from the stored trail only."""
    r = db.execute('SELECT * FROM decisions WHERE seq=?', (_seq('D', i),)).fetchone()
    require(r is not None, 'Unknown decision')
    res = db.execute("SELECT seq FROM decisions WHERE kind='resolved' AND escalation=?", (r['seq'],)).fetchone()
    trail = json.loads(r['trail'])
    return {'id': i, 'kind': r['kind'], 'case_id': r['case_id'], 'bank_id': r['bank_id'], 'actor': r['actor'], 'at': r['at'],
            'trail': trail, 'story': finance.story(trail), 'resolution': res and f'D-{res[0]}'}


def _unmatched(db):
    return [{'bank_id': b, 'posted_on': on, 'amount_cents': amt, 'counterparty': cp, 'escalation': e and f'D-{e}', 'resolution': r and f'D-{r}'}
            for b, on, amt, cp, e, r in db.execute(
                "SELECT bank_id, posted_on, amount_cents, counterparty, "
                "(SELECT seq FROM decisions WHERE kind='escalated' AND bank_id=b.bank_id), "
                "(SELECT seq FROM decisions WHERE kind='resolved' AND bank_id=b.bank_id) "
                "FROM bank_lines b WHERE NOT EXISTS (SELECT 1 FROM receipts WHERE bank_id=b.bank_id) ORDER BY posted_on, bank_id")]


def close_summary(svc, db, case_id):
    """§11: agreed, received, fees, outstanding and receipts for one case; unmatched lines are global and labelled so."""
    c = svc._get(db, case_id)
    t = totals(c)
    return {'case_id': case_id, 'status': c['status'], **{k: t[k] for k in ('agreed_cents', 'received_cents', 'fees_cents', 'outstanding_cents')},
            'receipts': [{k: r.get(k) for k in ('bank_id', 'payer', 'amount_cents', 'fee_cents', 'basis')} for r in c['receipts']],
            'open_escalations': [f'D-{s}' for (s,) in db.execute(f'SELECT seq FROM decisions d WHERE {OPEN} AND case_id=? ORDER BY seq', (case_id,))],
            'unmatched_bank_lines_global': _unmatched(db)}


def finance_overview(svc, db):
    """§9.4: sandbox and history, lessons with history and applied/contradicted counts, open escalations, escalations per case."""
    history = {}
    for cmd, i, actor, at, _ in _lesson_rows(db):
        history.setdefault(i, []).append({'command': cmd, 'actor': actor, 'at': at})
    applied = dict(db.execute("SELECT lesson_id, COUNT(*) FROM decisions WHERE kind='acted' AND lesson_id IS NOT NULL GROUP BY lesson_id").fetchall())
    les = [{**l, 'applied': applied.get(l['id'], 0), 'contradicted': sum(h['command'] == 'lesson_narrowed' for h in history[l['id']]),
            'history': history[l['id']]} for l in lessons(db)]
    by_case = {i: 0 for (i,) in db.execute('SELECT id FROM cases ORDER BY id')}
    unassigned = 0
    for (case_id,) in db.execute("SELECT case_id FROM decisions WHERE kind='escalated' ORDER BY seq"):
        if case_id: by_case[case_id] = by_case.get(case_id, 0) + 1
        else: unassigned += 1
    return {'sandbox': active_sandbox(db),
            'sandbox_history': [dict(r) for r in db.execute("SELECT command, policy_id, actor, at FROM policy_events WHERE command IN "
                                                            "('propose_sandbox','activate_sandbox') ORDER BY seq")],
            'lessons': les,
            'open_escalations': [{'id': f'D-{s}', 'case_id': c, 'bank_id': b, 'reason': r, 'story': finance.story(json.loads(t))}
                                 for s, c, b, r, t in db.execute(f'SELECT seq, case_id, bank_id, reason, trail FROM decisions d WHERE {OPEN} ORDER BY seq')],
            'unmatched_bank_lines': _unmatched(db), 'escalations_by_case': by_case, 'unassigned': unassigned}


def evaluate_lesson(svc, db, i):
    return _evaluate(lesson(db, i), records(db))


def pending(svc, db):
    """Agent work list: unmatched, never-escalated lines by (posted_on, bank_id), with the memo (untrusted, for the memo check);
    and platform_fee resolutions no live lesson learned from or covers."""
    recs, ls = records(db), lessons(db)
    learned = {s['decision'] for l in ls if _live(l, recs) for s in l['sources']}
    return {'lines': [dict(r) for r in db.execute("SELECT * FROM bank_lines b WHERE NOT EXISTS (SELECT 1 FROM receipts WHERE bank_id=b.bank_id) "
                                                  "AND NOT EXISTS (SELECT 1 FROM decisions WHERE kind='escalated' AND bank_id=b.bank_id) "
                                                  "ORDER BY posted_on, bank_id")],
            'resolutions': [r['decision'] for r in recs if r['classify_as'] == 'platform_fee' and r['decision'] not in learned
                            and not any(l['status'] == 'active' and _covers_record(l['pattern'], r) for l in ls)]}


READS = {'decide': lambda svc, db, bank_id: decide(db, bank_line(db, bank_id)), 'citable': citable, 'explain': explain,
         'close_summary': close_summary, 'finance_overview': finance_overview, 'evaluate_lesson': evaluate_lesson, 'pending': pending}
