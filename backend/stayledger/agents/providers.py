"""Model providers. Default: the Claude Code CLI on this Mac, signed in with the user's claude.ai account (no API
key; calls count against that Claude plan, and prompts and photos go to Anthropic). Alternative: a local Ollama server.

Every provider has complete(system, prompt, schema) -> dict: one JSON object matching `schema`.
Model output is untrusted: the agent turns it into a Proposal, which AgentRun and Service validate.
"""
import json
import os
import shutil
import subprocess
import tempfile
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


class ClaudeCodeProvider:
    """Runs `claude -p` headless: one turn, no tools, no hooks, no MCP servers, no saved session, schema-checked JSON."""
    BLOCKED = ['Bash', 'Edit', 'Write', 'Read', 'NotebookEdit', 'WebFetch', 'WebSearch', 'Glob', 'Grep', 'Task', 'Agent']

    def __init__(self, model=None, binary=None):
        self.binary = binary or shutil.which('claude')
        self.model = model or os.environ.get('STAYLEDGER_CLAUDE_MODEL', '')  # empty: the CLI's default model

    def run(self, system, content, schema, timeout=600):
        """content: Messages-API blocks (text, image, document). Returns the schema-valid object."""
        require(self.binary, 'Claude Code CLI not found; install it, or start the app with --provider ollama')
        args = [self.binary, '-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
                '--json-schema', json.dumps(schema), '--system-prompt', system, '--no-session-persistence',
                '--settings', json.dumps({'disableAllHooks': True}), '--strict-mcp-config',
                '--mcp-config', json.dumps({'mcpServers': {}}), '--disallowedTools', *self.BLOCKED]
        if self.model:
            args += ['--model', self.model]
        line = json.dumps({'type': 'user', 'message': {'role': 'user', 'content': content}})
        with tempfile.TemporaryDirectory() as empty:  # no project CLAUDE.md or files in reach
            try:
                done = subprocess.run(args, input=line, capture_output=True, text=True, timeout=timeout, cwd=empty)
            except subprocess.TimeoutExpired as exc:
                raise DomainError('Claude Code took too long; try again') from exc
        result = None
        for raw in done.stdout.splitlines():
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if event.get('type') == 'result':
                result = event
        require(result, f'Claude Code returned no result: {done.stderr.strip()[:200] or "is it signed in? run `claude`"}')
        require(not result.get('is_error') and result.get('subtype') == 'success',
                f"Claude Code failed: {str(result.get('result') or result.get('subtype'))[:200]}")
        out = result.get('structured_output')
        if out is None:
            out = parse_json(result.get('result'), schema)
        require(isinstance(out, dict), 'Model must return a JSON object')
        missing = [k for k in schema.get('required', []) if k not in out]
        require(not missing, f'Model output missing fields: {missing}')
        # Claude Code may also run a small model for background chores; name the one that wrote the answer.
        usage = result.get('modelUsage') or {}
        self.last_model = max(usage, key=lambda m: (usage[m] or {}).get('outputTokens', 0), default=self.model or 'claude')
        return out

    def complete(self, system, prompt, schema):
        return self.run(system, [{'type': 'text', 'text': prompt}], schema)


PROVIDERS = {'claude_code': ClaudeCodeProvider, 'ollama': OllamaProvider}


def get_provider(name=None):
    name = name or os.environ.get('STAYLEDGER_MODEL_PROVIDER', 'claude_code')
    require(name in PROVIDERS, f'Unknown model provider {name!r}; use one of {sorted(PROVIDERS)}')
    return PROVIDERS[name]()
