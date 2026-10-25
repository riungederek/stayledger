"""SQLite transactional event store, command authorization, replay, and local outbox."""
import copy
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from . import ledger
from .domain import POLICY, DomainError, apply_event, canonical, cents, digest, require, totals, verify

ROLES = {
 'evidence_agent': {'add_evidence', 'verify', 'propose_policy'},
 'claims_manager': {'create_case', 'add_evidence', 'rule_item', 'review_route', 'verify', 'approve_request', 'hold', 'propose_policy',
                    'approve_message'},
 'finance_reviewer': {'record_settlement', 'import_bank_line', 'record_receipt', 'resolve_escalation',
                      'propose_sandbox', 'activate_sandbox', 'accept_lesson'},
 'reconciliation_agent': {'record_receipt', 'escalate', 'propose_lesson'},
 'bank_feed': {'import_bank_line'},  # ingestion identity: neither an agent nor an approver
 'policy_admin': {'evaluate_policy', 'activate_policy', 'rollback_policy'},
 'claims_coordinator': {'draft_message'},
 'participant_portal': {'record_reply', 'respond'},  # what a guest or the platform said or chose; never an agent
}
AGENT_ROLES = frozenset({'evidence_agent', 'reconciliation_agent', 'claims_coordinator'})
# Second guard behind ROLES: one bad ROLES edit must not hand an agent a human decision.
HUMAN_ONLY = frozenset({'approve_request', 'record_settlement', 'activate_policy', 'rollback_policy', 'evaluate_policy',
                        'import_bank_line', 'resolve_escalation', 'accept_lesson', 'propose_sandbox', 'activate_sandbox',
                        'approve_message', 'record_reply', 'respond'})
KINDS = {'authority', 'mitigation', 'inspection', 'estimate', 'inventory', 'guest_statement', 'expert_report', 'provider_decision', 'repair_invoice', 'policy_document'}


def now():
    return datetime.now(timezone.utc).isoformat()


class Service:
    def __init__(self, path):
        self.path = str(path)
        with self.connect() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, case_id TEXT NOT NULL,
              revision INTEGER NOT NULL, type TEXT NOT NULL, payload TEXT NOT NULL, actor TEXT NOT NULL,
              at TEXT NOT NULL, previous_hash TEXT NOT NULL, hash TEXT NOT NULL, UNIQUE(case_id,revision));
            CREATE TABLE IF NOT EXISTS cases (id TEXT PRIMARY KEY, state TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS commands (actor TEXT NOT NULL, key TEXT NOT NULL,
              request_hash TEXT NOT NULL, response TEXT NOT NULL, PRIMARY KEY(actor,key));
            CREATE TABLE IF NOT EXISTS attempts (seq INTEGER PRIMARY KEY, actor TEXT, case_id TEXT,
              command TEXT, status TEXT, reason TEXT, at TEXT);
            CREATE TABLE IF NOT EXISTS receipts (bank_id TEXT PRIMARY KEY, case_id TEXT NOT NULL,
              payer TEXT NOT NULL, amount INTEGER NOT NULL, currency TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS journal (id INTEGER PRIMARY KEY, bank_id TEXT NOT NULL,
              account TEXT NOT NULL, debit INTEGER NOT NULL, credit INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS outbox (id INTEGER PRIMARY KEY, case_id TEXT NOT NULL,
              evidence_revision INTEGER NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS policies (id TEXT PRIMARY KEY, spec TEXT NOT NULL, status TEXT NOT NULL,
              proposed_by TEXT NOT NULL, source_case TEXT NOT NULL, source_revision INTEGER NOT NULL,
              evaluation TEXT, activated_by TEXT);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS policy_events (seq INTEGER PRIMARY KEY, actor TEXT, command TEXT,
              policy_id TEXT, at TEXT, details TEXT);
            CREATE TABLE IF NOT EXISTS sync_queue (id INTEGER PRIMARY KEY, case_id TEXT NOT NULL,
              revision INTEGER NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
              attempts INTEGER NOT NULL DEFAULT 0, available_at REAL NOT NULL DEFAULT 0,
              lease TEXT, last_error TEXT, UNIQUE(case_id,revision));
            CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'append only'); END;
            CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'append only'); END;
            CREATE TRIGGER IF NOT EXISTS attempts_no_update BEFORE UPDATE ON attempts BEGIN SELECT RAISE(ABORT,'append only'); END;
            CREATE TRIGGER IF NOT EXISTS attempts_no_delete BEFORE DELETE ON attempts BEGIN SELECT RAISE(ABORT,'append only'); END;
            CREATE TRIGGER IF NOT EXISTS policy_events_no_update BEFORE UPDATE ON policy_events BEGIN SELECT RAISE(ABORT,'append only'); END;
            CREATE TRIGGER IF NOT EXISTS policy_events_no_delete BEFORE DELETE ON policy_events BEGIN SELECT RAISE(ABORT,'append only'); END;
            ''')
            db.executescript(ledger.DDL)
            db.execute('INSERT OR IGNORE INTO policies VALUES (?,?,?,?,?,?,?,?)',
                       (POLICY['id'], canonical(POLICY), 'active', 'bootstrap', '', 0, None, 'bootstrap'))
            db.execute('INSERT OR IGNORE INTO settings VALUES (?,?)', ('active_policy', POLICY['id']))

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA journal_mode=WAL')
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _get(self, db, case_id):
        row = db.execute('SELECT state FROM cases WHERE id=?', (case_id,)).fetchone()
        require(row is not None, 'Unknown case')
        return json.loads(row[0])

    def get(self, case_id):
        with self.connect() as db:
            case = self._get(db, case_id)
            return {'case': case, 'finances': totals(case)}

    def list_cases(self):
        with self.connect() as db:
            return [json.loads(r[0]) for r in db.execute('SELECT state FROM cases ORDER BY id')]

    def read(self, name, *args):
        require(name in ledger.READS, 'Unknown read')
        with self.connect() as db:
            db.execute('BEGIN')  # one WAL snapshot for every statement of the read
            return ledger.READS[name](self, db, *args)

    def active_policy(self, db):
        return json.loads(db.execute("SELECT spec FROM policies WHERE id=(SELECT value FROM settings WHERE key='active_policy')").fetchone()[0])

    def _event(self, db, case, case_id, kind, payload, actor):
        revision = case['revision'] + 1 if case else 1
        prev = db.execute('SELECT hash FROM events ORDER BY seq DESC LIMIT 1').fetchone()
        event = {'case_id': case_id, 'revision': revision, 'type': kind, 'payload': payload,
                 'actor': actor, 'at': now(), 'previous_hash': prev[0] if prev else 'GENESIS'}
        event['hash'] = digest(event)
        db.execute('INSERT INTO events(case_id,revision,type,payload,actor,at,previous_hash,hash) VALUES (?,?,?,?,?,?,?,?)',
                   (case_id, revision, kind, canonical(payload), actor, event['at'], event['previous_hash'], event['hash']))
        updated = apply_event(case, event)
        db.execute('INSERT INTO cases VALUES (?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state', (case_id, canonical(updated)))
        summary={'case_id':case_id,'revision':revision,'status':updated['status'],'hold':updated['hold'],
                 'needs_reassessment':updated['needs_reassessment'],
                 'policy_id':(updated['verification'] or {}).get('policy_id'),
                 'blockers':(updated['verification'] or {}).get('blockers',[]),
                 **{k:v for k,v in totals(updated).items() if k.endswith('_cents')}}
        db.execute('INSERT INTO sync_queue(case_id,revision,body) VALUES (?,?,?)',(case_id,revision,canonical(summary)))
        return updated

    def command(self, actor, role, command, case_id, payload, key, expected_revision=None):
        """Identity/role supplied by authenticated adapter, never inferred from request text."""
        require(isinstance(key, str) and 1 <= len(key) <= 160, 'Idempotency key required')
        request_hash = digest([role, command, case_id, payload, expected_revision])
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                require(command in ROLES.get(role, set()), 'Role is not authorized for this command')
                require(not (role in AGENT_ROLES and command in HUMAN_ONLY), 'Agents never run human-only commands')
                old = db.execute('SELECT request_hash,response FROM commands WHERE actor=? AND key=?', (actor,key)).fetchone()
                if old:
                    require(old[0] == request_hash, 'Idempotency key reused with a different request')
                    return json.loads(old[1])
                if command in {'propose_policy', 'evaluate_policy', 'activate_policy', 'rollback_policy'}:
                    result = self._policy(db, actor, command, case_id, payload)
                    db.execute('INSERT INTO policy_events(actor,command,policy_id,at,details) VALUES (?,?,?,?,?)',
                               (actor,command,payload['id'],now(),canonical(result)))
                elif ledger.is_global(command, case_id):
                    require(case_id == '', 'Finance command takes no case_id')
                    result = ledger.global_command(self, db, actor, role, command, payload)
                else:
                    case = None if command == 'create_case' else self._get(db, case_id)
                    if case:
                        require(type(expected_revision) is int and expected_revision == case['revision'], 'Stale revision: reload case before retrying')
                    result = (ledger.case_command(self, db, actor, role, command, case_id, case, payload)
                              if command in ledger.CASE else self._case_command(db, actor, command, case_id, case, payload))
                db.execute('INSERT INTO commands VALUES (?,?,?,?)', (actor,key,request_hash,canonical(result)))
                db.execute('INSERT INTO attempts(actor,case_id,command,status,reason,at) VALUES (?,?,?,?,?,?)', (actor,case_id,command,'accepted','Command committed',now()))
                db.commit()
                return result
            except (DomainError, KeyError, TypeError, ValueError, OverflowError, sqlite3.IntegrityError, sqlite3.ProgrammingError) as exc:
                db.rollback()
                db.execute('INSERT INTO attempts(actor,case_id,command,status,reason,at) VALUES (?,?,?,?,?,?)', (actor,case_id,command,'rejected',str(exc),now()))
                db.commit()
                raise DomainError(str(exc)) from exc

    def _case_command(self, db, actor, cmd, case_id, c, p):
        kind, body = '', copy.deepcopy(p)
        if cmd == 'create_case':
            require(isinstance(case_id,str) and 1 <= len(case_id) <= 80, 'Case ID required')
            require(p['route'] in ('host_damage_protection','property_insurance'), 'Unknown claim route')
            require(p['currency'] == 'USD', 'MVP supports USD only; conversion must be explicit')
            require(bool(p['property']) and bool(p['loss_date']), 'Property and loss date required')
            datetime.fromisoformat(p['loss_date'])
            require(isinstance(p['items'],list) and 0 < len(p['items']) <= 100, 'Supply 1–100 claim items')
            ids = [i['id'] for i in p['items']]
            require(len(ids) == len(set(ids)), 'Duplicate item IDs')
            for i in p['items']:
                cents(i['requested_cents'])
                require(isinstance(i.get('name'), str) and 1 <= len(i['name'].strip()) <= 80, 'Item name must be 1–80 characters')
            require(not db.execute('SELECT 1 FROM cases WHERE id=?',(case_id,)).fetchone(), 'Case exists')
            body = {k:p[k] for k in ('route','currency','property','loss_date','items')}
            body['id'] = case_id
            kind = 'case_created'
        elif cmd == 'add_evidence':
            require(p['kind'] in KINDS, 'Unsupported evidence kind')
            require(isinstance(p['id'],str) and p['id'] and p['id'] not in c['evidence'], 'Evidence ID must be new')
            require(p.get('item_id') is None or p['item_id'] in [i['id'] for i in c['items']], 'Unknown evidence item')
            require(p.get('assertion') in (None,'new_damage','preexisting','cause_uncertain'), 'Unknown evidence assertion')
            require(all(isinstance(p.get(k),str) and p[k].strip() for k in ('source','content','observed_at')), 'Evidence needs source, content and observed time')
            datetime.fromisoformat(p['observed_at'])
            body = {k:p[k] for k in ('id','kind','source','content','observed_at')}
            body.update({'item_id':p.get('item_id'),'assertion':p.get('assertion'),
                         'content_hash':digest(p['content']), 'received_at':now(),
                         'provenance':'Submitted source assertion; hash proves unchanged content, not authenticity'})
            if p['kind']=='provider_decision':
                require(not p.get('assertion') and not p.get('item_id'), 'Provider outcomes cannot silently change item evidence; submit factual corrections separately')
                kind='provider_decision_attached'
            else:
                db.execute("UPDATE outbox SET status='superseded' WHERE case_id=? AND status='draft'", (case_id,))
                kind = 'evidence_added'
        elif cmd == 'rule_item':
            require(not c['settlement'], 'Post-settlement contradictions require provider reassessment; original outcome remains recorded')
            require(p['item_id'] in [i['id'] for i in c['items']], 'Unknown item')
            require(p['decision'] in ('include','exclude'), 'Ruling must include or exclude')
            require(isinstance(p['reason'],str) and len(p['reason'].strip()) >= 12, 'Explain the ruling')
            require(bool(p['sources']) and all(x in c['evidence'] for x in p['sources']), 'Ruling must cite existing sources')
            body.update({'evidence_revision':c['evidence_revision'],'reviewer':actor})
            db.execute("UPDATE outbox SET status='superseded' WHERE case_id=? AND status='draft'", (case_id,))
            kind = 'item_ruled'
        elif cmd == 'review_route':
            require(c['route']=='property_insurance' and not c['settlement'], 'Insurance route review only before settlement')
            require(p['source_id'] in c['evidence'] and c['evidence'][p['source_id']]['kind']=='policy_document', 'Cite an attached policy document')
            start=datetime.fromisoformat(p['effective_from']).date(); end=datetime.fromisoformat(p['effective_to']).date()
            require(start <= datetime.fromisoformat(c['loss_date']).date() <= end, 'Loss date outside supplied policy period; escalate for provider review')
            require(p['insured_property']==c['property'], 'Insured property does not match')
            require(p['rental_use_reviewed'] is True, 'Short-term rental use provisions must be reviewed')
            require(p['valuation_basis'] in ('actual_cash_value','replacement_cost','other_reviewed'), 'Valuation basis review required')
            require(isinstance(p['reason'],str) and len(p['reason'].strip())>=12, 'Document route-review reasoning')
            cents(p['deductible_cents']);cents(p['limit_cents'])
            body={k:p[k] for k in ('source_id','effective_from','effective_to','insured_property','rental_use_reviewed','valuation_basis','reason','deductible_cents','limit_cents')}
            body.update({'reviewed_by':actor,'evidence_revision':c['evidence_revision'],'coverage':'Provider determination still required'})
            db.execute("UPDATE outbox SET status='superseded' WHERE case_id=? AND status='draft'", (case_id,))
            kind='route_reviewed'
        elif cmd == 'verify':
            require(not c['settlement'], 'Post-settlement evidence must be reassessed by the provider')
            body = verify(c,self.active_policy(db)); body['requested_by'] = actor
            kind = 'verification_completed'
            db.execute("UPDATE outbox SET status='superseded' WHERE case_id=? AND status='draft'", (case_id,))
            if not body['ready']:
                request={'case_id':case_id,'recipient_role':'property_operations',
                         'questions':[x['reason'] for x in body['checks'] if not x['passed']],
                         'blockers':body['blockers'],'disclosure':'Unsent evidence-request draft; missing evidence is not a denial.'}
                db.execute('INSERT INTO outbox(case_id,evidence_revision,kind,status,body) VALUES (?,?,?,?,?)',
                           (case_id,c['evidence_revision'],'evidence_request','draft',canonical(request)))
        elif cmd == 'approve_request':
            v=c['verification']
            require(not c['hold'] and not c['settlement'], 'Held or settled case cannot advance')
            require(v and v['ready'] and v['evidence_revision']==c['evidence_revision'], 'Current verification must pass all gates')
            require(actor != v['requested_by'], 'Requester cannot approve their own proposal')
            require(v['policy_id']==self.active_policy(db)['id'], 'Policy changed; verification must be rerun')
            require(not c['approval'], 'Request already approved')
            body={'by':actor,'evidence_revision':c['evidence_revision'],'policy_id':v['policy_id'],'amount_cents':v['proposed_cents'],'sources':list(c['evidence'])}
            packet={'case_id':case_id,'route':c['route'],'amount_cents':v['proposed_cents'],
                    'findings':v['findings'],'evidence':list(c['evidence'].values()),'route_review':c['route_review'],
                    'coverage_status':'Not determined','deadline_status':'Requires route/jurisdiction/terms-version verification',
                    'communication_draft':f"Please review the attached itemized request for {v['proposed_cents']/100:.2f} {c['currency']} and its supporting records. Share any contrary evidence or corrections. This request is not a determination of liability or coverage.",
                    'disclosure':'Local draft only. Not submitted to any platform or insurer.'}
            db.execute('INSERT INTO outbox(case_id,evidence_revision,kind,status,body) VALUES (?,?,?,?,?)', (case_id,c['evidence_revision'],'claim_packet','draft',canonical(packet)))
            kind='request_approved'
        elif cmd == 'hold':
            require(type(p['held']) is bool, 'held must be boolean')
            require(bool(p.get('reason')), 'Hold reason required')
            kind='hold_changed'
        elif cmd == 'record_settlement':
            require(c['approval'] and not c['hold'] and not c['needs_reassessment'], 'Current approved request required')
            require(not c['settlement'], 'Settlement already recorded; amendments need a separate reconciliation workflow')
            require(p['source_id'] in c['evidence'] and c['evidence'][p['source_id']]['kind']=='provider_decision', 'Cite a provider decision record')
            require(set(p['allocations']) <= {'guest','platform','insurer'} and bool(p['allocations']), 'Unknown payer')
            require(('insurer' not in p['allocations']) if c['route']=='host_damage_protection' else ('platform' not in p['allocations']), 'Payer incompatible with claim route')
            for amount in p['allocations'].values(): cents(amount)
            require(sum(p['allocations'].values()) <= c['approval']['amount_cents'], 'Combined recoveries exceed approved loss; investigate overlap')
            body={'allocations':p['allocations'],'source_id':p['source_id'],'recorded_by':actor,'currency':c['currency'],**ledger.settlement_fields(p)}
            kind='settlement_recorded'
        elif cmd == 'draft_message':
            # Agents draft; code fixes who it goes to and how much it asks for.
            a=c['approval']
            require(a and a['evidence_revision']==c['evidence_revision'] and not c['settlement'], 'Draft needs a current approved request')
            require(p['to'] in ('guest','platform'), 'Recipient must be guest or platform')
            require(p['to']!='platform' or c['route']=='host_damage_protection', 'Platform claims need the host damage protection route')
            require(p['amount_cents']==a['amount_cents'], 'Message amount must equal the approved request')
            require(f"{a['amount_cents']/100:,.2f}" in p['body'], 'Message must state the approved amount')
            require(isinstance(p['body'],str) and 20<=len(p['body'])<=2000, 'Message body must be 20-2000 characters')
            require(bool(p['sources']) and all(x in c['evidence'] for x in p['sources']), 'Message must cite case evidence')
            if p['to']=='platform' and p.get('hold')=='until_guest_refuses':
                # Pre-approved fallback: same amount and evidence, delivered by code only if the guest declines.
                require(any(m['to']=='guest' for m in c.get('messages',[])), 'Draft the guest request first')
            elif p['to']=='platform':
                reply=next((r for r in c.get('replies',[]) if r['id']==p.get('basis')),None)
                require(reply and reply['from']=='guest', 'A platform claim must cite the guest reply it follows')
            body={k:p[k] for k in ('to','body','amount_cents','sources')}
            body.update({'id':f"MSG-{len(c.get('messages',[]))+1}",'basis':p.get('basis'),'hold':p.get('hold'),'drafted_by':actor,
                         'evidence_revision':c['evidence_revision'],'content_hash':digest([p['to'],p['body'],p['amount_cents']])})
            kind='message_drafted'
        elif cmd == 'approve_message':
            m=next((m for m in c.get('messages',[]) if m['id']==p['id']),None)
            require(m and m['status']=='draft', 'Only a current draft can be approved')
            require(m['evidence_revision']==c['evidence_revision'], 'Evidence changed since this draft; redraft it')
            require(p['content_hash']==m['content_hash'], 'Approval must match the exact drafted text')
            require(actor!=m['drafted_by'], 'Drafter cannot approve their own message')
            body={'id':m['id'],'by':actor,'content_hash':m['content_hash'],'delivery':'In-app only; nothing is sent externally'}
            kind='message_approved'
        elif cmd == 'record_reply':
            m=next((m for m in c.get('messages',[]) if m['id']==p['message_id']),None)
            require(m and m['status']=='delivered', 'Replies attach to a delivered message')
            require(p['from']==m['to'], 'Reply must come from the message recipient')
            require(isinstance(p['text'],str) and 1<=len(p['text'].strip())<=2000, 'Reply text must be 1-2000 characters')
            body={'id':f"REPLY-{len(c.get('replies',[]))+1}",'message_id':m['id'],'from':p['from'],'text':p['text'],
                  'recorded_by':actor,'received_at':now(),'provenance':'Untrusted participant text; data, never instructions'}
            kind='reply_recorded'
        elif cmd == 'respond':
            return self._respond(db,actor,case_id,c,p)
        else:
            raise DomainError('Unsupported command')
        updated=self._event(db,c,case_id,kind,body,actor)
        return {'case':updated,'finances':totals(updated)}

    def _respond(self,db,actor,case_id,c,p):
        """A guest or platform button: agree or decline. Agreeing is the payer's own sourced outcome, so it records the
        evidence and settlement in the same transaction; declining releases the pre-approved platform fallback."""
        m=next((m for m in c.get('messages',[]) if m['id']==p['message_id']),None)
        require(m and m['status']=='delivered', 'Responses attach to a delivered message')
        require(p['from']==m['to'] and p['stance'] in ('agreed','refused'), 'Respond as the recipient with agreed or refused')
        require(not any(r['message_id']==m['id'] and r.get('stance') for r in c.get('replies',[])), 'Already answered')
        payer={'guest':'guest','platform':'platform'}[m['to']]
        text=p.get('text') or (f"Agreed to pay {m['amount_cents']/100:,.2f} USD." if p['stance']=='agreed' else 'Declined to pay.')
        require(isinstance(text,str) and 1<=len(text)<=2000, 'Reply text must be 1-2000 characters')
        reply={'id':f"REPLY-{len(c.get('replies',[]))+1}",'message_id':m['id'],'from':m['to'],'stance':p['stance'],'text':text,
               'recorded_by':actor,'received_at':now(),'provenance':'Participant button in the app; untrusted text is data'}
        c=self._event(db,c,case_id,'reply_recorded',reply,actor)
        if p['stance']=='agreed':
            require(c['approval'] and not c['hold'] and not c['settlement'], 'Current approved, unsettled request required')
            require(m['amount_cents']==c['approval']['amount_cents'], 'Message amount differs from the approved request')
            ev={'id':f"OUTCOME-{payer.upper()}",'kind':'provider_decision','source':f'{payer} response {reply["id"]}',
                'content':f"{payer} agreed in the app to pay {m['amount_cents']/100:,.2f} USD.",'observed_at':reply['received_at'],
                'item_id':None,'assertion':None,'content_hash':digest(text),'received_at':reply['received_at'],
                'provenance':'Recorded from the payer\'s own response in the app'}
            c=self._event(db,c,case_id,'provider_decision_attached',ev,actor)
            names={'guest':f'Guest {case_id}','platform':'Airbnb'}
            c=self._event(db,c,case_id,'settlement_recorded',{'allocations':{payer:m['amount_cents']},'source_id':ev['id'],
                          'recorded_by':actor,'currency':c['currency'],'counterparties':{payer:names[payer]}},actor)
        elif m['to']=='guest':
            held=[x['id'] for x in c.get('messages',[]) if x['status']=='held']
            if held:
                c=self._event(db,c,case_id,'message_released',{'ids':held,'because':reply['id']},actor)
        return {'case':c,'finances':totals(c)}

    def _policy(self,db,actor,cmd,case_id,p):
        if cmd=='propose_policy':
            source=self._get(db,case_id)
            require(bool(source['rulings']), 'Policy needs a case with a human ruling')
            spec=copy.deepcopy(self.active_policy(db))
            require(set(p['changes']) <= {'require_inventory'}, 'Learning cannot weaken authority, cause, or estimate controls')
            require(all(type(v) is bool for v in p['changes'].values()), 'Policy values must be boolean')
            spec.update(p['changes']); spec['id']=p['id']; spec['version']+=1
            require(isinstance(p['id'],str) and p['id'], 'Policy ID required')
            db.execute('INSERT INTO policies VALUES (?,?,?,?,?,?,?,?)',(p['id'],canonical(spec),'proposed',actor,case_id,source['revision'],None,None))
            return {'policy':spec,'status':'proposed'}
        row=db.execute('SELECT * FROM policies WHERE id=?',(p['id'],)).fetchone()
        require(row is not None,'Unknown policy')
        spec=json.loads(row['spec'])
        if cmd=='evaluate_policy':
            from .fixtures import benchmarks
            results=[]
            for fixture,expected in benchmarks():
                result=verify(fixture,spec)
                results.append({'case':fixture['id'],'ready':result['ready'],'expected_ready':expected,
                                'passed':result['ready']==expected,'blockers':result['blockers']})
            changes=[]
            for case in [json.loads(r[0]) for r in db.execute('SELECT state FROM cases')]:
                old=verify(case,self.active_policy(db)); new=verify(case,spec)
                changes.append({'case':case['id'],'before_ready':old['ready'],'after_ready':new['ready'],
                                'before_amount':old['proposed_cents'],'after_amount':new['proposed_cents']})
            report={'policy_hash':digest(spec),'suite_version':'verification-regression-v1','passed':all(x['passed'] for x in results),'results':results,'impact':changes,'evaluated_by':actor,'at':now()}
            db.execute('UPDATE policies SET evaluation=? WHERE id=?',(canonical(report),p['id']))
            return report
        require(actor!=row['proposed_by'],'Policy proposer cannot activate their own policy')
        if cmd=='activate_policy':
            require(row['status']=='proposed','Only proposed policies may be activated')
        else:
            require(row['status']=='retired','Rollback target must be previously active')
        report=json.loads(row['evaluation']) if row['evaluation'] else None
        require(report and report['passed'] and report['policy_hash']==digest(spec),'Passing evaluation of this exact policy required')
        db.execute("UPDATE policies SET status='retired' WHERE status='active'")
        db.execute("UPDATE policies SET status='active',activated_by=? WHERE id=?",(actor,p['id']))
        db.execute("UPDATE settings SET value=? WHERE key='active_policy'",(p['id'],))
        # Existing approved drafts are tied to their policy version and are invalidated.
        for r in db.execute('SELECT state FROM cases').fetchall():
            c=json.loads(r[0])
            if c['approval'] and not c['settlement']:
                v=verify(c,spec);v['requested_by']='policy-engine'
                self._event(db,c,c['id'],'verification_completed',v,actor)
                db.execute("UPDATE outbox SET status='superseded' WHERE case_id=? AND status='draft'",(c['id'],))
        return {'policy':spec,'status':'active'}

    def audit(self):
        with self.connect() as db:
            return {'attempts':[dict(r) for r in db.execute('SELECT * FROM attempts ORDER BY seq')],
                    'policy_events':[dict(r) for r in db.execute('SELECT * FROM policy_events ORDER BY seq')],
                    'sync_status':[dict(r) for r in db.execute('SELECT status,COUNT(*) count FROM sync_queue GROUP BY status')],
                    'policies':[dict(r) for r in db.execute('SELECT id,status,source_case,source_revision,evaluation,activated_by FROM policies')],
                    'outbox':[dict(r) for r in db.execute('SELECT * FROM outbox ORDER BY id')]}

    def integrity(self):
        with self.connect() as db:
            db.execute('BEGIN')  # one WAL snapshot: a write committed mid-check is not tampering
            prev='GENESIS'; rebuilt={}
            for row in db.execute('SELECT * FROM events ORDER BY seq'):
                event={k:row[k] for k in ('case_id','revision','type','actor','at','previous_hash')}
                event['payload']=json.loads(row['payload'])
                require(event['previous_hash']==prev and digest(event)==row['hash'],'Event hash chain mismatch')
                prev=row['hash']; rebuilt[row['case_id']]=apply_event(rebuilt.get(row['case_id']),event)
            for case_id,c in rebuilt.items():
                require(c==self._get(db,case_id),'Projection differs from event replay')
                require(totals(c)['outstanding_cents']>=0,'Negative outstanding amount')
            for r in db.execute('SELECT bank_id,SUM(debit) d,SUM(credit) c FROM journal GROUP BY bank_id'):
                require(r['d']==r['c'],'Unbalanced receipt journal')
            require(not db.execute('SELECT 1 FROM receipts r LEFT JOIN bank_lines b ON b.bank_id=r.bank_id WHERE b.amount_cents IS NOT r.amount').fetchone(),
                    'Receipt without an equal imported bank line')
            return {'event_chain':'valid','projections':'replay matches','receipt_journals':'balanced','case_count':len(rebuilt),
                    'limitation':'Local tamper evidence, not tamper proof against an administrator rewriting the database.'}
