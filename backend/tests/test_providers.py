"""Offline provider tests: a fake Ollama HTTP server and a fake `claude` CLI. No network, no keys, no real Claude usage."""
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
import stat
import sys
import tempfile
from stayledger.agents import ClaudeCodeProvider, OllamaProvider, get_provider
from stayledger.domain import DomainError

SCHEMA = {'type': 'object', 'properties': {'amount_cents': {'type': 'integer'}, 'sources': {'type': 'array', 'items': {'type': 'string'}}},
          'required': ['amount_cents', 'sources'], 'additionalProperties': False}


class FakeOllama(BaseHTTPRequestHandler):
    reply = '{"amount_cents": 90000, "sources": ["MAINT-088"]}'
    seen = []

    def do_POST(self):
        FakeOllama.seen.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
        raw = json.dumps({'message': {'role': 'assistant', 'content': FakeOllama.reply}}).encode()
        self.send_response(200); self.send_header('Content-Length', str(len(raw))); self.end_headers(); self.wfile.write(raw)

    def log_message(self, *args): pass


class OllamaProviderTests(unittest.TestCase):
    def setUp(self):
        FakeOllama.seen.clear(); FakeOllama.reply = '{"amount_cents": 90000, "sources": ["MAINT-088"]}'
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), FakeOllama)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.provider = OllamaProvider(model='test-model', url=f'http://127.0.0.1:{self.http.server_port}')

    def tearDown(self): self.http.shutdown(); self.http.server_close()

    def test_sends_schema_and_returns_parsed_object(self):
        self.assertEqual(self.provider.complete('sys', 'case text', SCHEMA), {'amount_cents': 90000, 'sources': ['MAINT-088']})
        path, body = FakeOllama.seen[0]
        self.assertEqual(path, '/api/chat')
        self.assertEqual((body['model'], body['format'], body['stream']), ('test-model', SCHEMA, False))
        self.assertEqual([m['role'] for m in body['messages']], ['system', 'user'])

    def test_rejects_non_json_and_missing_fields(self):
        FakeOllama.reply = 'Sure! The amount is $900.'
        with self.assertRaisesRegex(DomainError, 'did not return JSON'): self.provider.complete('s', 'p', SCHEMA)
        FakeOllama.reply = '{"amount_cents": 90000}'
        with self.assertRaisesRegex(DomainError, 'missing fields'): self.provider.complete('s', 'p', SCHEMA)

    def test_unreachable_server_explains_setup(self):
        provider = OllamaProvider(model='m', url='http://127.0.0.1:9')
        with self.assertRaisesRegex(DomainError, 'ollama serve'): provider.complete('s', 'p', SCHEMA)


FAKE_CLAUDE = '''#!{python}
import json, sys
msg = json.loads(sys.stdin.readline())
args = sys.argv
json.dump({{'argv': args, 'cwd': __import__('os').getcwd(), 'content': msg['message']['content']}}, open({log!r}, 'w'))
print(json.dumps({{'type': 'system', 'subtype': 'init'}}))
print(json.dumps({{'type': 'result', 'subtype': {subtype!r}, 'is_error': {is_error}, 'result': 'done',
                   'structured_output': {out}, 'modelUsage': {{'claude-small': {{'outputTokens': 5}}, 'claude-test': {{'outputTokens': 300}}}}}}))
'''


class ClaudeCodeProviderTests(unittest.TestCase):
    def fake(self, out='{"amount_cents": 90000, "sources": ["MAINT-088"]}', subtype='success', is_error=False):
        self.dir = tempfile.mkdtemp()
        self.log = os.path.join(self.dir, 'call.json')
        path = os.path.join(self.dir, 'claude')
        with open(path, 'w') as f:
            f.write(FAKE_CLAUDE.format(python=sys.executable, log=self.log, subtype=subtype, is_error=is_error, out=out))
        os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
        return ClaudeCodeProvider(binary=path)

    def test_runs_headless_without_tools_hooks_or_project_files(self):
        provider = self.fake()
        self.assertEqual(provider.complete('sys', 'case text', SCHEMA), {'amount_cents': 90000, 'sources': ['MAINT-088']})
        call = json.load(open(self.log))
        argv = call['argv']
        self.assertIn('-p', argv)
        self.assertEqual(json.loads(argv[argv.index('--json-schema') + 1]), SCHEMA)
        self.assertEqual(json.loads(argv[argv.index('--settings') + 1]), {'disableAllHooks': True})
        self.assertIn('--strict-mcp-config', argv)
        self.assertIn('Bash', argv[argv.index('--disallowedTools') + 1:])
        self.assertNotIn('CalHack', call['cwd'])  # runs in an empty folder, away from CLAUDE.md and the repo
        self.assertEqual(call['content'], [{'type': 'text', 'text': 'case text'}])
        self.assertEqual(provider.last_model, 'claude-test')

    def test_failures_and_bad_output_raise_domain_errors(self):
        with self.assertRaisesRegex(DomainError, 'Claude Code failed'):
            self.fake(subtype='error_max_turns', is_error=True).complete('s', 'p', SCHEMA)
        with self.assertRaisesRegex(DomainError, 'missing fields'):
            self.fake(out='{"amount_cents": 1}').complete('s', 'p', SCHEMA)
        missing = ClaudeCodeProvider()
        missing.binary = None  # as if `claude` were not installed
        with self.assertRaisesRegex(DomainError, 'Claude Code CLI not found'):
            missing.complete('s', 'p', SCHEMA)


class ProviderSelectionTests(unittest.TestCase):
    def test_default_is_claude_code_and_env_switches(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsInstance(get_provider(), ClaudeCodeProvider)
        with mock.patch.dict(os.environ, {'STAYLEDGER_MODEL_PROVIDER': 'ollama'}):
            self.assertIsInstance(get_provider(), OllamaProvider)
        with mock.patch.dict(os.environ, {'STAYLEDGER_MODEL_PROVIDER': 'gpt'}):
            with self.assertRaisesRegex(DomainError, 'Unknown model provider'): get_provider()


if __name__ == '__main__':
    unittest.main()
