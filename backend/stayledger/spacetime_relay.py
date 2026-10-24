"""At-least-once snapshot delivery. SQLite remains authoritative; receivers deduplicate."""
import argparse
import json
import os
import time
import uuid
from urllib.parse import quote, urlparse
from urllib.request import Request, build_opener, HTTPRedirectHandler
from .service import Service


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise RuntimeError('Redirect refused; credentials must stay on the configured endpoint')


def send_http(row,endpoint,database,token,organization='northstar'):
    parsed=urlparse(endpoint)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Use a plain SpacetimeDB origin without credentials/query/fragment')
    if parsed.scheme!='https' and not (parsed.scheme=='http' and parsed.hostname in ('127.0.0.1','localhost','::1')):
        raise ValueError('TLS required except for a loopback development server')
    if not token or not database:raise ValueError('SpacetimeDB database and publisher token required')
    url=endpoint.rstrip('/')+'/v1/database/'+quote(database,safe='')+'/call/publish_snapshot?confirmed=true'
    body=json.dumps([organization,row['case_id'],row['revision'],row['body']]).encode()
    request=Request(url,data=body,headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'},method='POST')
    with build_opener(NoRedirect).open(request,timeout=15) as response:
        if response.status!=200:raise RuntimeError('SpacetimeDB did not acknowledge reducer commit')
        response.read()


def relay_once(service,send,clock=time.time):
    """Lease before sending; never hold the SQLite transaction across a network call."""
    lease=uuid.uuid4().hex
    with service.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute("SELECT * FROM sync_queue WHERE status!='delivered' AND available_at<=? ORDER BY id LIMIT 1",(clock(),)).fetchone()
        if not row:return {'status':'idle'}
        row=dict(row)
        db.execute("UPDATE sync_queue SET status='sending',lease=?,available_at=?,attempts=attempts+1 WHERE id=?",(lease,clock()+60,row['id']))
    try:
        send(row)
    except Exception as exc:
        # Log exception type only: transport errors can contain URLs/credential-bearing data.
        with service.connect() as db:
            db.execute("UPDATE sync_queue SET status='pending',last_error=?,lease=NULL,available_at=? WHERE id=? AND lease=?",
                       (type(exc).__name__,clock()+min(300,2**min(row['attempts']+1,8)),row['id'],lease))
        return {'status':'retry','id':row['id'],'error_type':type(exc).__name__}
    with service.connect() as db:
        result=db.execute("UPDATE sync_queue SET status='delivered',last_error=NULL,lease=NULL WHERE id=? AND lease=?",(row['id'],lease))
    return {'status':'delivered' if result.rowcount else 'lease_lost','id':row['id']}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--db',required=True);parser.add_argument('--limit',type=int,default=100)
    args=parser.parse_args()
    endpoint=os.environ.get('SPACETIME_URL','http://127.0.0.1:3000')
    database=os.environ.get('SPACETIME_DATABASE','');token=os.environ.get('SPACETIME_PUBLISHER_TOKEN','')
    if not database or not token:raise SystemExit('Set SPACETIME_DATABASE and SPACETIME_PUBLISHER_TOKEN; no default credentials.')
    service=Service(args.db)
    for _ in range(args.limit):
        result=relay_once(service,lambda row:send_http(row,endpoint,database,token))
        print(json.dumps(result))
        if result['status']!='delivered':break
