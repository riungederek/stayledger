"""Local app server: serves the landing page, the two-tab claims dashboard, and runs the pricing reviewer.

    ANTHROPIC_API_KEY=... python -m stayledger.pricing_demo  ->  http://127.0.0.1:4183
    PRICING_PROVIDER=ollama python -m stayledger.pricing_demo  (free local model; OLLAMA_MODEL to change it)

Loopback only and unauthenticated: anyone on this machine can spend the API key, so run it
only on a workstation. Uploads stay in memory and go only to the configured model (Claude API or local Ollama).
"""
import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from .agents.pricing_reviewer import OLLAMA_MODEL, review
from .domain import DomainError

PAGES = Path(__file__).resolve().parents[2] / 'frontend' / 'src'
HTML = 'text/html; charset=utf-8'
STATIC = {'/': ('landing.html', HTML), '/landing.html': ('landing.html', HTML), '/index.html': ('index.html', HTML),
          '/app.mjs': ('app.mjs', 'text/javascript'), '/pricing.mjs': ('pricing.mjs', 'text/javascript'),
          '/style.css': ('style.css', 'text/css'), '/assets/checkin.jpg': ('assets/checkin.jpg', 'image/jpeg'),
          '/assets/checkout.jpg': ('assets/checkout.jpg', 'image/jpeg')}
MAX_BODY = 40 * 1024 * 1024


def make_handler(reviewer=review):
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
            page = STATIC.get(urlparse(self.path).path)
            if not page:return self.reply(404, {'error': 'Not found'})
            self.send(200, (PAGES / page[0]).read_bytes(), page[1])

        def do_POST(self):
            if urlparse(self.path).path != '/api/pricing-review':return self.reply(404, {'error': 'Not found'})
            # Same-origin only. A cross-site page cannot send application/json without a CORS preflight, which this server never answers.
            origin = self.headers.get('Origin')
            if origin and origin != f"http://{self.headers.get('Host')}":return self.reply(403, {'error': 'Cross-origin requests are not allowed'})
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':return self.reply(415, {'error': 'Use application/json'})
            n = int(self.headers.get('Content-Length', '0'))
            if not 0 < n <= MAX_BODY:return self.reply(413, {'error': 'Upload must be under 40 MB in total'})
            try:
                p = json.loads(self.rfile.read(n))
                if not isinstance(p, dict) or not isinstance(p.get('claim'), dict) or not isinstance(p.get('documents'), list):
                    raise DomainError('Send {"claim": {...}, "documents": [...]}')
                self.reply(200, reviewer(p['claim'], p['documents']))
            except (DomainError, ValueError, TypeError, KeyError) as e:
                self.reply(422, {'error': str(e)})
            except Exception as e:  # unexpected model output shape; keep the page usable
                self.reply(500, {'error': f'Review failed: {type(e).__name__}'})

        def log_message(self, fmt, *args):
            pass  # never log uploaded content
    return Handler


if __name__ == '__main__':
    parser = argparse.ArgumentParser();parser.add_argument('--port', type=int, default=4183)
    args = parser.parse_args()
    http = ThreadingHTTPServer(('127.0.0.1', args.port), make_handler())
    target = f'local Ollama ({OLLAMA_MODEL})' if os.environ.get('PRICING_PROVIDER') == 'ollama' else 'the Claude API'
    print(f'HostMortem: http://127.0.0.1:{args.port} (loopback only; uploads go to {target})', flush=True)
    try:http.serve_forever()
    except KeyboardInterrupt:pass
    finally:http.server_close()
