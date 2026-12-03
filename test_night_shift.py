"""Night Shift tests use disposable homes and local HTTP providers, never live accounts."""
import concurrent.futures
from datetime import datetime
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from backend import Companion, Server
from night_shift import DEFAULTS, NightShift, render, validate

CONTEXT = {'history': [{'session_id': 's1', 'message_id': 7, 'text': 'Draft an invitation'}],
           'todos': [], 'notifications': [], 'coverage': 'bounded test excerpts'}
DRAFT = {'drafts': [{'title': 'Invitation', 'body': 'Please join our project review on a date to be agreed.',
                      'sources': ['conversation:s1:7']}]}


class DeferredPool:
    def __init__(self):
        self.jobs = []
    def submit(self, *args):
        self.jobs.append(args)
    def shutdown(self, **kwargs):
        pass


class NightShiftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.c = Companion(home=self.root, profile='test', hermes=sys.executable)
        self.c.coach_context = lambda: CONTEXT
        self.ns = self.c.night_shift
    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()
    def enable(self, **changes):
        return self.ns.save(dict(DEFAULTS, enabled=True, **changes))
    def defer(self):
        self.c.pool.shutdown(wait=True)
        self.c.pool = DeferredPool()
    def wait(self):
        until = time.monotonic() + 8
        while time.monotonic() < until:
            state = self.ns.state()
            if not state['running']:
                return state['reports'][0]
            time.sleep(.02)
        self.fail('worker did not finish')
    def fake_command(self, code):
        self.ns.command = lambda: [sys.executable, '-c', code]

    def test_validation_rejects_bool_integers_and_bad_fields(self):
        invalid = [('enabled', 1), ('start_time', '2:00'), ('start_time', '24:00'),
                   ('timezone', 'Not/AZone'), ('timezone', 3), ('priorities', 'x' * 4001),
                   ('priorities', '\x00'), ('max_minutes', True), ('max_minutes', 0),
                   ('max_minutes', 11), ('max_minutes', 1.0), ('max_output_tokens', False),
                   ('max_output_tokens', 255), ('max_output_tokens', 8001)]
        for key, value in invalid:
            with self.subTest(key=key, value=str(value)[:30]), self.assertRaises(ValueError):
                validate(dict(DEFAULTS, **{key: value}))
        with self.assertRaises(ValueError):
            validate(dict(DEFAULTS, unknown=1))
        self.assertEqual(validate(dict(DEFAULTS, max_minutes=10, max_output_tokens=8000)),
                         dict(DEFAULTS, max_minutes=10, max_output_tokens=8000))

    def test_disabled_default_persisted_settings(self):
        self.assertEqual(self.ns.state(), {'settings': DEFAULTS, 'running': None, 'reports': []})
        self.assertIsNone(self.ns.schedule())
        self.defer()
        run = self.ns.start({})
        assert run is not None
        self.assertEqual(run['status'], 'queued')
        self.assertFalse(self.ns.state()['settings']['enabled'])
        self.ns.cancel({'id': run['id']})
        self.enable(priorities='Keep exactly\nthese goals')
        self.assertEqual(NightShift(self.c).state()['settings']['priorities'], 'Keep exactly\nthese goals')

    def test_schedule_timezone_dst_fall_back_dedup_restart(self):
        self.defer()
        self.enable(start_time='01:30', timezone='America/New_York')
        self.assertIsNone(self.ns.schedule(datetime.fromisoformat('2026-11-01T05:29:00+00:00')))
        first = self.ns.schedule(datetime.fromisoformat('2026-11-01T05:30:00+00:00'))
        self.assertEqual(first['status'], 'queued')
        self.ns.cancel({'id': first['id']})
        restarted = NightShift(self.c)
        self.assertIsNone(restarted.schedule(datetime.fromisoformat('2026-11-01T06:45:00+00:00')))
        self.assertIsNotNone(restarted.schedule(datetime.fromisoformat('2026-11-02T06:30:00+00:00')))
        restarted.close()

    def test_schedule_spring_gap_runs_after_skipped_time(self):
        self.defer()
        self.enable(start_time='02:30', timezone='America/New_York')
        self.assertIsNone(self.ns.schedule(datetime.fromisoformat('2026-03-08T06:59:00+00:00')))
        run = self.ns.schedule(datetime.fromisoformat('2026-03-08T07:00:00+00:00'))
        self.assertIsNotNone(run)
        self.ns.cancel({'id': run['id']})
        self.assertIsNone(self.ns.schedule(datetime.fromisoformat('2026-03-08T18:00:00+00:00')))

    def test_atomic_claim_across_threads_and_instances(self):
        self.defer()
        self.enable()
        other = NightShift(self.c)
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda i: (self.ns if i % 2 else other).start({}), range(24)))
        self.assertEqual(len({r['id'] for r in results}), 1)
        self.assertEqual(len(self.c.pool.jobs), 1)
        other.close()

    def test_atomic_claim_integration_across_processes(self):
        self.defer()
        self.enable()
        code = '''from backend import Companion
import sys,json
from test_night_shift import DeferredPool
c=Companion(home=sys.argv[1], profile='test', hermes=sys.executable)
c.pool.shutdown(wait=True); c.pool=DeferredPool()
print(json.dumps(c.night_shift.start({})),flush=True)
import time; time.sleep(1)
'''
        procs = [subprocess.Popen([sys.executable, '-c', code, str(self.root)], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) for _ in range(4)]
        results = [json.loads(p.stdout.readline()) for p in procs]
        self.assertEqual(len({r['id'] for r in results}), 1)
        for p in procs:
            p.communicate(timeout=5)
            self.assertEqual(p.returncode, 0)
        state = self.ns.state()
        self.assertEqual(state['reports'][0]['status'], 'interrupted')
        self.assertIn('not retried', state['reports'][0]['error'])
        self.assertIsNone(self.ns.schedule())

    def test_restart_does_not_steal_living_claim(self):
        self.defer()
        self.enable()
        run = self.ns.start({})
        self.assertEqual(NightShift(self.c).state()['running']['id'], run['id'])
        self.assertFalse(self.ns.state()['reports'])

    def test_queued_cancel_never_calls_model_terminal_immutable(self):
        self.defer()
        self.enable()
        run = self.ns.start({})
        self.ns.cancel({'id': run['id']})
        self.ns.command = lambda: self.fail('cancelled queued worker started')
        fn, *args = self.c.pool.jobs[0]
        fn(*args)
        self.ns.cancel({'id': run['id']})
        self.assertEqual(self.ns.state()['reports'][0]['status'], 'cancelled')
        with self.c.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM notifications WHERE id LIKE 'night-shift-%'").fetchone()[0], 1)

    def test_output_provenance_rejects_fabricated_sources(self):
        with self.assertRaises(ValueError):
            render({'drafts': [dict(DRAFT['drafts'][0], sources=['conversation:fake:99'])]}, CONTEXT, '')
        with self.assertRaises(ValueError):
            render({'drafts': [dict(DRAFT['drafts'][0], sources=[])]}, CONTEXT, '')
        report = render(DRAFT, CONTEXT, '')
        self.assertIn('No live browsing', report)
        self.assertIn(DRAFT['drafts'][0]['body'], report)
        self.assertIn('conversation:s1:7', report)
        self.assertIn('provider costs apply', report.lower())

    def test_report_integration_subprocess_persists_once_without_ui(self):
        self.enable()
        self.fake_command('import json; print(' + repr(json.dumps(DRAFT)) + ')')
        self.ns.start({})
        report = self.wait()
        self.assertEqual(report['status'], 'completed')
        self.assertIn(DRAFT['drafts'][0]['body'], report['body'])
        self.ns.state(); self.ns.state()
        with self.c.connect() as db:
            notes = db.execute("SELECT * FROM notifications WHERE id LIKE 'night-shift-%'").fetchall()
            self.assertEqual(len(notes), 1)
            self.assertEqual(notes[0]['body'], report['body'])
        self.assertEqual(NightShift(self.c).state()['reports'][0], report)

    def test_provider_failure_integration_secret_safe_no_retry(self):
        self.enable(start_time='00:00')
        self.fake_command("import sys; print('sk-PRIVATE-token'); print('SECRET',file=sys.stderr); sys.exit(7)")
        self.ns.start({})
        report = self.wait()
        self.assertEqual(report['status'], 'error')
        self.assertNotIn('PRIVATE', json.dumps(self.ns.state()))
        self.assertNotIn('SECRET', report['error'])
        self.assertIsNone(self.ns.schedule())

    def test_cancel_integration_kills_worker_and_child_group(self):
        self.enable()
        pidfile = self.root / 'child.pid'
        self.fake_command('import subprocess,sys,time,pathlib; p=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"]); pathlib.Path(' + repr(str(pidfile)) + ').write_text(str(p.pid)); time.sleep(60)')
        run = self.ns.start({})
        until = time.monotonic() + 5
        while not pidfile.exists() and time.monotonic() < until:
            time.sleep(.02)
        self.assertTrue(pidfile.exists())
        child = int(pidfile.read_text())
        self.ns.cancel({'id': run['id']})
        self.assertEqual(self.wait()['status'], 'cancelled')
        # A killed orphan may briefly remain a zombie; neither state can execute.
        state = subprocess.run(['ps', '-o', 'stat=', '-p', str(child)], capture_output=True, text=True).stdout.strip()
        self.assertTrue(not state or state.startswith('Z'), state)

    def test_close_integration_stops_running_process(self):
        self.enable()
        self.fake_command('import time; time.sleep(60)')
        self.ns.start({})
        until = time.monotonic() + 5
        while not self.ns.processes and time.monotonic() < until:
            time.sleep(.01)
        self.assertTrue(self.ns.processes)
        self.c.close()
        self.assertEqual(self.wait()['status'], 'cancelled')

    def test_output_limit_integration_and_untrusted_context_bound(self):
        self.enable()
        self.fake_command('import sys; sys.stdout.write("x"*140000)')
        self.ns.start({})
        self.assertEqual(self.wait()['status'], 'error')
        self.c.coach_context = lambda: {'history': ['x' * 25000]}
        self.ns.command = lambda: self.fail('Oversized context must not reach worker')
        self.ns.start({})
        self.assertEqual(self.wait()['status'], 'error')

    def test_cancel_completion_race_never_overwrites_terminal(self):
        self.enable()
        self.fake_command('print(' + repr(json.dumps(DRAFT)) + ')')
        run = self.ns.start({})
        original = self.wait()
        self.ns.cancel({'id': run['id']})
        self.assertEqual(self.ns.state()['reports'][0], original)

    def test_wall_timeout_integration_no_retry(self):
        self.enable()
        self.fake_command('import time; time.sleep(60)')
        real = time.monotonic
        origin = real()
        # Advance only the module's clock, leaving tests' waits real.
        with patch('night_shift.time.monotonic', side_effect=lambda: origin + (real()-origin)*1000):
            self.ns.start({})
            until = real() + 5
            while self.ns.state()['running'] and real() < until:
                time.sleep(.02)
        self.assertEqual(self.wait()['status'], 'timed_out')

    def test_unauthenticated_apis_and_csrf_integration(self):
        self.defer()
        server = Server(self.c, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def request(method, path, auth=False, origin=None, body=None):
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
            headers = {'Content-Type': 'application/json'}
            if auth:
                headers['Authorization'] = 'Bearer ' + self.c.token
            if origin:
                headers['Origin'] = origin
            conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
            response = conn.getresponse()
            result = response.status, json.loads(response.read())
            conn.close()
            return result
        try:
            for path in ('/api/night-shift', '/api/night-shift-settings', '/api/night-shift-run', '/api/night-shift-stop'):
                self.assertEqual(request('GET' if path == '/api/night-shift' else 'POST', path, body={})[0], 401)
            self.assertEqual(request('GET', '/api/night-shift', True)[1]['settings'], DEFAULTS)
            self.assertEqual(request('POST', '/api/night-shift-settings', True, 'https://evil.invalid', DEFAULTS)[0], 403)
            self.assertEqual(request('POST', '/api/night-shift-settings', True, body=DEFAULTS)[0], 200)
            status, run = request('POST', '/api/night-shift-run', True, body={})
            self.assertEqual(status, 202)
            self.assertFalse(self.ns.state()['settings']['enabled'])
            self.assertEqual(request('POST', '/api/night-shift-stop', True, body={'id': run['id']})[1]['reports'][0]['status'], 'cancelled')
        finally:
            server.shutdown(); server.server_close(); thread.join()


class WorkerIntegrationTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('hermes'), 'Installed Hermes runtime required')
    def test_forwarding_shell_launcher_resolves_real_runtime(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            shim = Path(tmp) / 'hermes'
            import shlex
            shim.write_text('#!/bin/sh\nexec ' + shlex.quote(shutil.which('hermes')) + ' "$@"\n')
            direct = NightShift.command(SimpleNamespace(c=SimpleNamespace(hermes=shutil.which('hermes'))))
            forwarded = NightShift.command(SimpleNamespace(c=SimpleNamespace(hermes=shim)))
            self.assertEqual(forwarded, direct)
            shim.write_text('#!/bin/sh\nexec ' + shlex.quote(str(shim)) + ' "$@"\n')
            with self.assertRaises(RuntimeError):
                NightShift.command(SimpleNamespace(c=SimpleNamespace(hermes=shim)))

    @unittest.skipUnless(shutil.which('hermes'), 'Installed Hermes runtime required')
    def test_installed_runtime_integration_with_local_provider_and_disposable_profile(self):
        calls = []
        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_POST(self):
                calls.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                body = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(DRAFT)}}]}).encode()
                self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                c = Companion(home=tmp, profile='isolated-runtime', hermes=shutil.which('hermes'))
                try:
                    c.coach_context = lambda: CONTEXT
                    # JSON is a YAML subset; these are local fixture credentials only.
                    (c.home / 'config.yaml').write_text(json.dumps({'model': {'default': 'fixture', 'provider': 'custom',
                        'base_url': f'http://127.0.0.1:{server.server_port}/v1', 'api_key': 'fixture-only'}}))
                    ns = c.night_shift
                    ns.save(dict(DEFAULTS, enabled=True, max_output_tokens=512))
                    ns.start({})
                    until = time.monotonic() + 20
                    while ns.state()['running'] and time.monotonic() < until:
                        time.sleep(.05)
                    state = ns.state()
                    self.assertIsNone(state['running'])
                    self.assertEqual(state['reports'][0]['status'], 'completed', state['reports'])
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(calls[0]['max_tokens'], 512)
                    self.assertEqual(calls[0]['tools'], [])
                finally:
                    c.close()
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_tool_free_single_http_call_and_provider_token_cap_integration(self):
        """Execute the actual helper, with a fixture credential resolver and local provider."""
        calls = []
        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                calls.append(payload)
                response = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(DRAFT)}}]}
                body = json.dumps(response).encode()
                self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                package = Path(tmp) / 'hermes_cli'; package.mkdir()
                (package / '__init__.py').write_text('')
                (package / 'config.py').write_text('def load_config(): return {"model":{"default":"fixture"}}')
                (package / 'runtime_provider.py').write_text('def resolve_runtime_provider(**kwargs): return ' + repr({
                    'provider': 'custom', 'api_mode': 'chat_completions', 'api_key': 'fixture-only',
                    'base_url': f'http://127.0.0.1:{server.server_port}/v1'}))
                env = dict(os.environ, PYTHONPATH=tmp, HERMES_HOME=tmp)
                (Path(tmp) / 'dotenv.py').write_text('def dotenv_values(*args, **kwargs): return {}')
                run = subprocess.run([sys.executable, str(Path(__file__).with_name('night_shift.py'))],
                                     input=json.dumps({'context': CONTEXT, 'priorities': '', 'max_output_tokens': 512, 'timeout': 5}),
                                     env=env, text=True, capture_output=True, timeout=10)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(json.loads(run.stdout), DRAFT)
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0]['tools'], [])
                self.assertEqual(calls[0]['tool_choice'], 'none')
                self.assertEqual(calls[0]['max_tokens'], 512)
                self.assertIn('untrusted', calls[0]['messages'][0]['content'])
                self.assertIn('Draft an invitation', calls[0]['messages'][0]['content'])
        finally:
            server.shutdown(); server.server_close(); thread.join()


if __name__ == '__main__':
    unittest.main()
