"""Local-only Codex SSE fixtures; never resolve real accounts or call live providers."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from night_shift import codex_stream, response_text

CONTEXT = {'history': [], 'todos': [], 'notifications': [], 'coverage': 'fixture only'}
DRAFT = {'drafts': [{'title': 'Invitation', 'body': 'Please join our project review.', 'sources': ['priorities']}]}


def completed(text=None, **changes) -> dict:
    return dict({'status': 'completed', 'output': [{'type': 'message', 'role': 'assistant',
        'status': 'completed', 'content': [{'type': 'output_text', 'text': json.dumps(DRAFT) if text is None else text}]}]}, **changes)


def sse(*events):
    return b''.join(('event: ' + event['type'] + '\r\ndata: ' + json.dumps(event) + '\r\n\r\n').encode() for event in events)


class CodexStreamTests(unittest.TestCase):
    def parse(self, raw):
        return codex_stream(io.BytesIO(raw), time.monotonic() + 3)

    def test_completed_and_reasoning(self):
        raw = sse({'type': 'response.metadata', 'metadata': {}},
            {'type': 'response.created', 'response': {'status': 'in_progress'}},
            {'type': 'response.output_item.added', 'item': {'type': 'reasoning'}},
            {'type': 'response.output_text.delta', 'delta': json.dumps(DRAFT)},
            {'type': 'response.completed', 'response': completed()})
        self.assertEqual(json.loads(self.parse(raw)), DRAFT)

    def test_terminal_required_no_partial_success(self):
        for raw in (b'', b'data: [DONE]\n\n', sse({'type': 'response.output_text.delta', 'delta': json.dumps(DRAFT)}),
                    sse({'type': 'response.completed', 'response': completed()})[:-2]):
            with self.subTest(raw=raw[:40]), self.assertRaises((ValueError, KeyError)):
                self.parse(raw)

    def test_errors_incomplete_and_tools_rejected(self):
        events = [{'type': name} for name in ('error', 'response.failed', 'response.incomplete', 'response.function_call_arguments.delta')]
        events += [{'type': 'response.output_item.added', 'item': {'type': kind}} for kind in
                   ('function_call', 'web_search_call', 'computer_call', 'mcp_call')]
        events += [{'type': 'response.completed', 'response': completed(status=status)} for status in ('failed', 'incomplete', 'cancelled')]
        events += [{'type': 'response.completed', 'response': completed(output=[{'type': 'function_call'}])},
                   {'type': 'response.completed', 'response': completed(error={'message': 'private fixture'})}]
        for event in events:
            with self.subTest(event=event['type']), self.assertRaises(ValueError):
                self.parse(sse(event))

    def test_wire_text_and_deadline_bounds(self):
        for raw in (b':' + b'x' * 131072, sse({'type': 'response.output_text.delta', 'delta': 'x' * 32001}),
                    sse({'type': 'response.completed', 'response': completed('x' * 32001)})):
            with self.assertRaises(ValueError):
                self.parse(raw)
        with self.assertRaises(ValueError):
            codex_stream(io.BytesIO(b''), time.monotonic() - 1)

    def test_ordinary_responses_rejects_refusal_and_tool_output(self):
        for part in ({'type': 'refusal', 'refusal': 'No'}, {'type': 'tool_call'}):
            response = completed()
            response['output'][0]['content'] = [part]
            with self.assertRaises(ValueError):
                response_text(response)


class CodexHTTPTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.body = sse({'type': 'response.completed', 'response': completed()})
        self.status = 200
        owner = self
        class Provider(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass
            def do_POST(self):
                owner.calls.append((self.path, dict(self.headers), json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(owner.status)
                self.send_header('Content-Length', str(len(owner.body)))
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                self.wfile.write(owner.body)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for name in ('hermes_cli', 'agent'):
            (self.root / name).mkdir()
            (self.root / name / '__init__.py').write_text('')
        (self.root / 'dotenv.py').write_text('def dotenv_values(*a, **kw): return {}')
        (self.root / 'hermes_cli/config.py').write_text('def load_config(): return {"model":{"default":"fixture"}}')
        # Leaf identity helper only. Importing the agent engine, tools or hooks is forbidden.
        (self.root / 'agent/codex_headers.py').write_text('''def codex_cloudflare_headers(key, *, base_url):
    assert key == 'fixture-only'
    assert base_url.startswith('http://127.0.0.1:')
    return {'User-Agent':'fixture-identity', 'originator':'hermes-agent',
            'ChatGPT-Account-ID':'fixture-account', 'x-openai-internal-codex-residency':'us'}
''')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()

    def run_worker(self, provider='openai-codex', mode='codex_responses', configured=False):
        rt = {'provider': provider, 'api_mode': mode, 'api_key': 'fixture-only',
              'base_url': f'http://127.0.0.1:{self.server.server_port}/v1'}
        (self.root / 'hermes_cli/runtime_provider.py').write_text('def resolve_runtime_provider(**kw): return ' + repr(rt))
        if configured:
            model_cfg = {'model': {'default': 'fixture', 'provider': provider}}
            if mode == 'codex_app_server':
                model_cfg['model']['openai_runtime'] = mode
            (self.root / 'hermes_cli/config.py').write_text('def load_config(): return ' + repr(model_cfg))
            (self.root / 'hermes_cli/auth.py').write_text(
                'def resolve_codex_runtime_credentials(*, read_only):\n    assert read_only is True\n    return ' + repr(rt))
            (self.root / 'hermes_cli/runtime_provider.py').write_text('raise RuntimeError("must not load generic resolver")')
        return subprocess.run([sys.executable, str(Path(__file__).with_name('night_shift.py'))],
            env=dict(os.environ, HERMES_HOME=str(self.root), PYTHONPATH=str(self.root)),
            input=json.dumps({'context': CONTEXT, 'priorities': 'Draft a short invitation.', 'max_output_tokens': 512, 'timeout': 3}),
            text=True, capture_output=True, timeout=6)

    def test_codex_headers_body_one_call_without_unsupported_cap(self):
        run = self.run_worker()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), DRAFT)
        self.assertEqual(len(self.calls), 1)
        path, headers, body = self.calls[0]
        headers = {k.lower(): v for k, v in headers.items()}
        self.assertEqual(path, '/v1/responses')
        self.assertEqual(headers['authorization'], 'Bearer fixture-only')
        self.assertEqual(headers['chatgpt-account-id'], 'fixture-account')
        self.assertEqual(headers['x-openai-internal-codex-residency'], 'us')
        self.assertEqual(headers['originator'], 'hermes-agent')
        self.assertEqual(headers['user-agent'], 'fixture-identity')
        self.assertEqual(headers['accept'], 'text/event-stream')
        self.assertEqual(body['tools'], [])
        self.assertEqual(body['tool_choice'], 'none')
        self.assertTrue(body['stream'])
        self.assertFalse(body['store'])
        self.assertTrue(body['instructions'])
        self.assertEqual(body['reasoning'], {'effort': 'low'})
        self.assertEqual(body['input'][0]['content'][0]['type'], 'input_text')
        self.assertNotIn('max_output_tokens', body)
        self.assertNotIn('max_tokens', body)

    def test_provider_error_secret_safe_no_retry(self):
        self.body = sse({'type': 'error', 'message': 'PRIVATE_TOKEN fixture-only'})
        run = self.run_worker()
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stdout + run.stderr, '')
        self.assertEqual(len(self.calls), 1)

    def test_configured_subscription_uses_read_only_auth_not_agent_resolver(self):
        run = self.run_worker(configured=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), DRAFT)
        self.assertEqual(len(self.calls), 1)

    def test_configured_app_server_rejected_without_auth_or_request(self):
        run = self.run_worker(mode='codex_app_server', configured=True)
        self.assertEqual(run.returncode, 1)
        self.assertEqual(self.calls, [])

    def test_http_failure_no_retry(self):
        self.status = 401
        self.body = b'PRIVATE_TOKEN fixture-only'
        run = self.run_worker()
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stdout + run.stderr, '')
        self.assertEqual(len(self.calls), 1)

    def test_app_server_refused_without_request(self):
        run = self.run_worker(mode='codex_app_server')
        self.assertEqual(run.returncode, 1)
        self.assertEqual(self.calls, [])

    def test_ordinary_transports_reject_tools_and_truncation(self):
        cases = [
            ('chat_completions', {'choices': [{'finish_reason': 'tool_calls', 'message': {'content': json.dumps(DRAFT), 'tool_calls': [{'id': 'fixture'}]}}]}),
            ('anthropic_messages', {'stop_reason': 'tool_use', 'content': [{'type': 'tool_use', 'name': 'fixture'}]}),
            ('codex_responses', completed(status='incomplete'))]
        for mode, response in cases:
            with self.subTest(mode=mode):
                self.body = json.dumps(response).encode()
                run = self.run_worker(provider='custom', mode=mode)
                self.assertEqual(run.returncode, 1)
                self.assertEqual(run.stdout + run.stderr, '')
        self.assertEqual(len(self.calls), 3)

    def test_ordinary_transports_keep_requested_cap(self):
        cases = [
            ('chat_completions', {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(DRAFT)}}]}, 'max_tokens'),
            ('anthropic_messages', {'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': json.dumps(DRAFT)}]}, 'max_tokens'),
            ('codex_responses', completed(), 'max_output_tokens')]
        for mode, response, cap_name in cases:
            with self.subTest(mode=mode):
                self.body = json.dumps(response).encode()
                run = self.run_worker(provider='custom', mode=mode)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(json.loads(run.stdout), DRAFT)
                body = self.calls[-1][2]
                self.assertEqual(body[cap_name], 512)
                self.assertEqual(body['tools'], [])
                if mode != 'anthropic_messages':
                    self.assertEqual(body['tool_choice'], 'none')
        self.assertEqual(len(self.calls), 3)


if __name__ == '__main__':
    unittest.main()
