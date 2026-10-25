"""Provider routing must be local by default and explicit about vision models."""
import os
import unittest
from unittest.mock import patch
from stayledger.agents.pricing_reviewer import (
    build_request, call_claude, call_ollama, default_client, pricing_ollama_url, to_ollama)
from stayledger.domain import DomainError
from tests.test_pricing_reviewer import FLOOR, PHOTO, REF


class PricingConfigurationTests(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_default_routes_locally_with_a_vision_model(self):
        self.assertIs(default_client(), call_ollama)
        body = to_ollama(build_request(FLOOR, [PHOTO], REF))
        self.assertEqual(body['model'], 'qwen3-vl:8b')
        self.assertEqual(pricing_ollama_url(), 'http://127.0.0.1:11434/api/chat')

    @patch.dict(os.environ, {'STAYLEDGER_MODEL_PROVIDER': 'claude',
                            'STAYLEDGER_CLAUDE_MODEL': 'configured-test-model'}, clear=True)
    def test_shared_provider_and_claude_model_are_respected(self):
        self.assertIs(default_client(), call_claude)
        self.assertEqual(build_request(FLOOR, [PHOTO], REF)['model'], 'configured-test-model')

    @patch.dict(os.environ, {'STAYLEDGER_MODEL_PROVIDER': 'claude', 'PRICING_PROVIDER': 'ollama',
                            'STAYLEDGER_OLLAMA_URL': 'http://localhost:1234/',
                            'STAYLEDGER_PRICING_OLLAMA_MODEL': 'vision-test',
                            'STAYLEDGER_OLLAMA_MODEL': 'text-only',
                            'OLLAMA_HOST': 'http://unused:9999', 'OLLAMA_MODEL': 'legacy'}, clear=True)
    def test_pricing_override_and_shared_url_win(self):
        self.assertIs(default_client(), call_ollama)
        self.assertEqual(pricing_ollama_url(), 'http://localhost:1234/api/chat')
        self.assertEqual(to_ollama(build_request(FLOOR, [PHOTO], REF))['model'], 'vision-test')

    @patch.dict(os.environ, {'PRICING_PROVIDER': 'anthropic', 'OLLAMA_MODEL': 'legacy-vision',
                            'OLLAMA_HOST': 'http://localhost:4321/'}, clear=True)
    def test_legacy_settings_remain_supported(self):
        self.assertIs(default_client(), call_claude)
        self.assertEqual(to_ollama(build_request(FLOOR, [PHOTO], REF))['model'], 'legacy-vision')
        self.assertEqual(pricing_ollama_url(), 'http://localhost:4321/api/chat')

    @patch.dict(os.environ, {'STAYLEDGER_MODEL_PROVIDER': 'typo'}, clear=True)
    def test_unknown_provider_fails_without_fallback(self):
        with self.assertRaises(DomainError):
            default_client()
