"""Local app server: landing page, claims dashboard, guest/Airbnb screens, and every agent.

    python -m stayledger.pricing_demo                     # Claude through the local Claude Code CLI (default)
    python -m stayledger.pricing_demo --provider ollama   # local Ollama: qwen3-vl:8b for photos, qwen3:14b for agents

With Claude Code, every agent and the photo review run through your signed-in claude.ai account: no API key, usage
counts against that plan, and prompts and photos go to Anthropic. With Ollama nothing leaves the machine. The server is
loopback only and unauthenticated, so run it only on a workstation.
"""
import argparse
import json
import os
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen
from .agents import get_provider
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
    parser.add_argument('--provider', choices=['claude_code', 'ollama'], default=os.environ.get('STAYLEDGER_MODEL_PROVIDER', 'claude_code'),
                        help='claude_code: the local Claude Code CLI and your claude.ai login (default); ollama: local models')
    args = parser.parse_args()
    os.environ['STAYLEDGER_MODEL_PROVIDER'] = args.provider  # the pricing reviewer reads the same switch
    agents = get_provider(args.provider)
    http = ThreadingHTTPServer(('127.0.0.1', args.port), make_handler(flow=ClaimFlow(Service(args.db), agents)))
    print(f'HostMortem: http://127.0.0.1:{args.port} (loopback only)', flush=True)
    if args.provider == 'claude_code':  # say up front what is missing, instead of failing on the first click
        print('  every agent uses Claude through the local Claude Code CLI (your claude.ai login; prompts and photos go to Anthropic)', flush=True)
        try:
            status = json.loads(subprocess.run([agents.binary or 'claude', 'auth', 'status'], capture_output=True, text=True, timeout=20).stdout)
            if not status.get('loggedIn'):
                print('  Claude Code is not signed in: run `claude` once and log in', flush=True)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            print('  Claude Code CLI not found or not responding: install it, or use --provider ollama', flush=True)
    else:
        print(f'  every model runs in local Ollama: pricing reviewer {OLLAMA_MODEL} · other agents {agents.model}', flush=True)
        try:
            tags = json.loads(urlopen(OLLAMA_URL.replace('/api/chat', '/api/tags'), timeout=3).read())
            have = {m['name'] for m in tags.get('models', [])} | {m['name'].removesuffix(':latest') for m in tags.get('models', [])}
            for need in sorted({OLLAMA_MODEL, agents.model} - have):
                print(f'  missing model {need}: run `ollama pull {need}`', flush=True)
        except OSError:
            print('  Ollama is not running: start the Ollama app or run `ollama serve`', flush=True)
    try:http.serve_forever()
    except KeyboardInterrupt:pass
    finally:http.server_close()
