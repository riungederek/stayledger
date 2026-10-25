"""Local HTTP adapter. Identity comes from configured bearer tokens, not request fields."""
import argparse
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse
from .domain import DomainError, valuation
from .service import Service, ROLES


def make_handler(service, credentials):
    class Handler(BaseHTTPRequestHandler):
        server_version='Stayledger/0.2'

        def reply(self,status,body):
            raw=json.dumps(body,ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Length',str(len(raw)))
            self.end_headers();self.wfile.write(raw)

        def identity(self):
            authorization=self.headers.get('Authorization','')
            if not authorization.startswith('Bearer '):return None
            token=authorization[7:]
            for expected,identity in credentials.items():
                if hmac.compare_digest(token.encode(),expected.encode()):return identity
            return None

        def do_GET(self):
            path=urlparse(self.path).path
            if path=='/health':return self.reply(200,{'status':'ok','mode':'local simulation'})
            if not self.identity():return self.reply(401,{'error':'Bearer token required'})
            try:
                if path=='/cases':result=service.list_cases()
                elif path.startswith('/cases/'):result=service.get(path[len('/cases/'):])
                elif path=='/audit':result=service.audit()
                elif path=='/integrity':result=service.integrity()
                elif path.startswith('/decisions/'):result=service.read('explain',path[len('/decisions/'):])
                elif path.startswith('/close/'):result=service.read('close_summary',path[len('/close/'):])
                elif path=='/finance':result=service.read('finance_overview')
                elif path.startswith('/lessons/') and path.endswith('/evaluation'):result=service.read('evaluate_lesson',path[len('/lessons/'):-len('/evaluation')])
                else:return self.reply(404,{'error':'Unknown endpoint'})
                self.reply(200,result)
            except DomainError as e:self.reply(404,{'error':str(e)})

        def do_POST(self):
            who=self.identity()
            if not who:return self.reply(401,{'error':'Bearer token required'})
            # No CORS and reject cross-origin browser writes even with a token.
            if self.headers.get('Origin'):return self.reply(403,{'error':'Browser-origin writes are disabled; use an authenticated server client'})
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=1024*1024:return self.reply(413,{'error':'Body must be between 1 byte and 1 MiB'})
                if self.headers.get('Content-Type','').split(';')[0]!='application/json':return self.reply(415,{'error':'Use application/json'})
                p=json.loads(self.rfile.read(n))
                if not isinstance(p,dict):raise DomainError('JSON object required')
                if self.path=='/commands':
                    if not isinstance(p.get('payload'),dict):raise DomainError('payload must be an object')
                    if not all(isinstance(p.get(k),str) for k in ('command','case_id')):raise DomainError('command and case_id must be strings')
                    result=service.command(who['actor'],who['role'],p['command'],p['case_id'],p['payload'],self.headers.get('Idempotency-Key'),p.get('expected_revision'))
                elif self.path=='/valuation-scenario':
                    result=valuation(**p)
                else:return self.reply(404,{'error':'Unknown endpoint'})
                self.reply(200,result)
            except (DomainError,ValueError,TypeError,KeyError) as e:self.reply(409,{'error':str(e)})

        def log_message(self,fmt,*args):
            # Never print headers or request bodies / tokens.
            pass
    return Handler


def load_credentials():
    credentials=json.loads(os.environ.get('STAYLEDGER_TOKENS','{}'))
    if not credentials:raise SystemExit('Set STAYLEDGER_TOKENS to a JSON token-to-identity map. See README; no default credentials.')
    actors={}
    for token,identity in credentials.items():
        if len(token)<32 or identity.get('role') not in ROLES or not identity.get('actor'):
            raise SystemExit('Each token must be at least 32 characters and map to an actor and supported role.')
        if identity['actor'] in actors and actors[identity['actor']]!=identity['role']:
            raise SystemExit('An actor may have only one role in this prototype.')
        actors[identity['actor']]=identity['role']
    return credentials


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--db',default='stayledger.sqlite');parser.add_argument('--port',type=int,default=4181)
    args=parser.parse_args()
    http=ThreadingHTTPServer(('127.0.0.1',args.port),make_handler(Service(args.db),load_credentials()))
    print(f'Stayledger backend: http://127.0.0.1:{args.port} (loopback only; authenticated; no external integrations)',flush=True)
    try:http.serve_forever()
    except KeyboardInterrupt:pass
    finally:http.server_close()
