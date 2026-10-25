"""Offline provider tests: a fake Ollama HTTP server. No network, no keys."""
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from stayledger.agents import OllamaProvider, get_provider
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


class ProviderSelectionTests(unittest.TestCase):
    def test_default_is_ollama_and_env_switches(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsInstance(get_provider(), OllamaProvider)
        with mock.patch.dict(os.environ, {'STAYLEDGER_MODEL_PROVIDER': 'claude'}):
            with self.assertRaisesRegex(DomainError, 'Unknown model provider'): get_provider()


if __name__ == '__main__':
    unittest.main()
