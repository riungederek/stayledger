"""Model providers. Default is a local Ollama server; set STAYLEDGER_MODEL_PROVIDER=claude for Claude.

Every provider has complete(system, prompt, schema) -> dict: one JSON object matching `schema`.
Model output is untrusted: the agent turns it into a Proposal, which AgentRun and Service validate.
"""
import json
import os
import urllib.request
from ..domain import DomainError, require


def parse_json(text, schema):
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise DomainError('Model did not return JSON') from exc
    require(isinstance(data, dict), 'Model must return a JSON object')
    missing = [k for k in schema.get('required', []) if k not in data]
    require(not missing, f'Model output missing fields: {missing}')
    return data


class OllamaProvider:
    def __init__(self, model=None, url=None):
        self.model = model or os.environ.get('STAYLEDGER_OLLAMA_MODEL', 'qwen3:14b')
        self.url = (url or os.environ.get('STAYLEDGER_OLLAMA_URL', 'http://127.0.0.1:11434')).rstrip('/')

    def complete(self, system, prompt, schema):
        body = {'model': self.model, 'stream': False, 'format': schema, 'options': {'temperature': 0},
                'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': prompt}]}
        request = urllib.request.Request(self.url + '/api/chat', data=json.dumps(body).encode(),
                                         headers={'Content-Type': 'application/json'}, method='POST')
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                data = json.loads(response.read())
        except OSError as exc:
            raise DomainError(f'Ollama unreachable at {self.url}; run `ollama serve` and `ollama pull {self.model}`') from exc
        return parse_json(data['message']['content'], schema)


class ClaudeProvider:
    def __init__(self, model=None, client=None):
        self.model = model or os.environ.get('STAYLEDGER_CLAUDE_MODEL', 'claude-opus-5-5')
        if client is None:
            try:
                import anthropic  # optional; the default Ollama path stays stdlib-only
            except ImportError as exc:
                raise DomainError('Claude provider needs `pip install anthropic`') from exc
            client = anthropic.Anthropic()
        self.client = client

    def complete(self, system, prompt, schema):
        response = self.client.beta.messages.create(
            model=self.model, max_tokens=16000, system=system,
            messages=[{'role': 'user', 'content': prompt}],
            output_config={'effort': 'high', 'format': {'type': 'json_schema', 'schema': schema}},
            # On a safety decline, the API re-runs the request on Anthropic's recommended fallback model.
            betas=['server-side-fallback-2026-07-01'], fallbacks='default')
        require(response.stop_reason != 'refusal', 'Model declined the request; escalate to a human')
        require(response.stop_reason != 'max_tokens', 'Model output was cut off; retry or escalate')
        return parse_json(''.join(b.text for b in response.content if b.type == 'text'), schema)


PROVIDERS = {'ollama': OllamaProvider, 'claude': ClaudeProvider}


def get_provider(name=None):
    name = name or os.environ.get('STAYLEDGER_MODEL_PROVIDER', 'ollama')
    require(name in PROVIDERS, f'Unknown model provider {name!r}; use one of {sorted(PROVIDERS)}')
    return PROVIDERS[name]()
