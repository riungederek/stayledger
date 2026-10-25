"""Local app server: landing page, claims dashboard, guest/Airbnb screens, and every agent, all on this machine.

    ollama serve   # leave running (the macOS app starts it for you)
    ollama pull qwen3-vl:8b && ollama pull qwen3:14b
    python -m stayledger.pricing_demo  ->  http://127.0.0.1:4183

All models run in local Ollama: the pricing reviewer reads photos with OLLAMA_MODEL (default qwen3-vl:8b); the
investigator, coordinator, finance and policy agents use STAYLEDGER_OLLAMA_MODEL (default qwen3:14b). Loopback only and
unauthenticated, so run it only on a workstation. Uploads stay in memory and go only to local Ollama.
"""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen
from .agents import OllamaProvider
from .agents.pricing_reviewer import OLLAMA_MODEL, OLLAMA_URL, review
from .claim_flow import ClaimFlow, demo_evidence, safe
from .domain import DomainError
from .service import Service

PAGES = Path(__file__).resolve().parents[2] / 'frontend' / 'src'
HTML = 'text/html; charset=utf-8'
STATIC = {'/': ('landing.html', HTML), '/landing.html': ('landing.html', HTML), '/index.html': ('index.html', HTML),
          '/app.mjs': ('app.mjs', 'text/javascript'), '/pricing.mjs': ('pricing.mjs', 'text/javascript'),
          '/style.css': ('style.css', 'text/css'), '/caseflow.mjs': ('caseflow.mjs', 'text/javascript'),
          '/party.html': ('party.html', HTML), '/party.mjs': ('party.mjs', 'text/javascript'), '/assets/checkin.jpg': ('assets/checkin.jpg', 'image/jpeg'),
          '/assets/checkout.jpg': ('assets/checkout.jpg', 'image/jpeg')}
MAX_BODY = 40 * 1024 * 1024


def make_handler(reviewer=review, flow=None):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'HostMortemPricing/0.1'

        def send(self, status, raw, content_type):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers();self.wfile.write(raw)

        def reply(self, status, body):
            self.send(status, json.dumps(body, ensure_ascii=False).encode(), 'application/json; charset=utf-8')

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == '/api/cases/latest' and flow:
                return self.reply(200, flow.latest())
            if url.path.startswith('/api/cases/') and flow:
                audience = dict(x.split('=', 1) for x in url.query.split('&') if '=' in x).get('as', 'host')
                if audience not in ('host', 'guest', 'airbnb'):return self.reply(400, {'error': 'as must be host, guest or airbnb'})
                return self.reply(*safe(flow.view, url.path[len('/api/cases/'):], audience))
            page = STATIC.get(url.path)
            if not page:return self.reply(404, {'error': 'Not found'})
            self.send(200, (PAGES / page[0]).read_bytes(), page[1])

        def do_POST(self):
            path = urlparse(self.path).path
            if path != '/api/pricing-review' and not (flow and path.startswith('/api/cases')):return self.reply(404, {'error': 'Not found'})
            # Same-origin only. A cross-site page cannot send application/json without a CORS preflight, which this server never answers.
            origin = self.headers.get('Origin')
            if origin and origin != f"http://{self.headers.get('Host')}":return self.reply(403, {'error': 'Cross-origin requests are not allowed'})
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':return self.reply(415, {'error': 'Use application/json'})
            n = int(self.headers.get('Content-Length', '0'))
            if not 0 < n <= MAX_BODY:return self.reply(413, {'error': 'Upload must be under 40 MB in total'})
            try:
                p = json.loads(self.rfile.read(n))
                if path.startswith('/api/cases'):
                    return self.reply(*self.case_action(path, p))
                if not isinstance(p, dict) or not isinstance(p.get('claim'), dict) or not isinstance(p.get('documents'), list):
                    raise DomainError('Send {"claim": {...}, "documents": [...]}')
                result = reviewer(p['claim'], p['documents'])
                if flow:
                    result = demo_evidence(p['documents'], result)
                    result['review_id'] = flow.remember_review(p['claim'], p['documents'], result)
                self.reply(200, result)
            except (DomainError, ValueError, TypeError, KeyError) as e:
                self.reply(422, {'error': str(e)})
            except Exception as e:  # unexpected model output shape; keep the page usable
                self.reply(500, {'error': f'Review failed: {type(e).__name__}'})

        def case_action(self, path, p):
            # ponytail: loopback demo; `as` names the screen and is trusted. Real guest/Airbnb logins replace it.
            if path == '/api/cases':
                status, out = safe(flow.open, p.get('review_id'))
                return (status, flow.view(out)) if status == 200 else (status, out)
            parts = path.split('/')  # /api/cases/<id>/<action>
            if len(parts) != 5:return 404, {'error': 'Not found'}
            case_id, action = parts[3], parts[4]
            party = p.get('as')
            steps = {'prepare': (flow.prepare,), 'send': (flow.send, p.get('hashes') or {}),
                     'rule': (flow.rule, p.get('item_id'), p.get('decision')),
                     'respond': (flow.respond, party, p.get('stance')), 'pay': (flow.pay, party)}
            if action not in steps:return 404, {'error': 'Unknown action'}
            if action in ('respond', 'pay') and party not in ('guest', 'airbnb'):return 400, {'error': 'as must be guest or airbnb'}
            status, out = safe(steps[action][0], case_id, *steps[action][1:])
            return (status, flow.view(case_id, party or 'host')) if status == 200 else (status, out)

        def log_message(self, fmt, *args):
            pass  # never log uploaded content
    return Handler


if __name__ == '__main__':
    parser = argparse.ArgumentParser();parser.add_argument('--port', type=int, default=4183)
    parser.add_argument('--db', default='hostmortem.sqlite', help='case database for opened claims (kept between runs)')
    args = parser.parse_args()
    agents = OllamaProvider()
    http = ThreadingHTTPServer(('127.0.0.1', args.port), make_handler(flow=ClaimFlow(Service(args.db), agents)))
    print(f'HostMortem: http://127.0.0.1:{args.port} (loopback only; every model runs in local Ollama)', flush=True)
    print(f'  pricing reviewer: {OLLAMA_MODEL} · other agents: {agents.model}', flush=True)
    try:  # say up front what is missing, instead of failing on the first click
        tags = json.loads(urlopen(OLLAMA_URL.replace('/api/chat', '/api/tags'), timeout=3).read())
        have = {m['name'] for m in tags.get('models', [])} | {m['name'].removesuffix(':latest') for m in tags.get('models', [])}
        for need in sorted({OLLAMA_MODEL, agents.model} - have):
            print(f'  missing model {need}: run `ollama pull {need}`', flush=True)
    except OSError:
        print('  Ollama is not running: start the Ollama app or run `ollama serve`', flush=True)
    try:http.serve_forever()
    except KeyboardInterrupt:pass
    finally:http.server_close()
