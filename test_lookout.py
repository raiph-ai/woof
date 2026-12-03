"""Watch/Scent tests: disposable profiles, real authenticated HTTP and tool-free workers."""
import concurrent.futures
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from backend import ClosingConnection, Companion, Server
from lookout import Lookout


class DeferredPool:
    def __init__(self):
        self.jobs = []
    def submit(self, *args):
        self.jobs.append(args)
    def shutdown(self, **kwargs):
        pass


class LookoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.c = Companion(home=self.root, profile='test', hermes=sys.executable)
        self.l = self.c.lookout
        with sqlite3.connect(self.c.home / 'state.db', factory=ClosingConnection) as db:
            db.executescript('''CREATE TABLE sessions (id TEXT PRIMARY KEY,title TEXT,source TEXT,updated_at REAL,hidden INTEGER DEFAULT 0);
                CREATE TABLE messages (id INTEGER PRIMARY KEY,session_id TEXT,role TEXT,content TEXT,timestamp REAL,
                    active INTEGER DEFAULT 1,display_kind TEXT,display_metadata TEXT,tool_calls TEXT,tool_call_id TEXT,
                    finish_reason TEXT,_compressed_summary INTEGER DEFAULT 0);''')
            db.executemany('INSERT INTO sessions VALUES (?,?,?,?,?)', [('old', 'Older selected project', 'cli', 1, 0), ('other', 'Other project', 'cli', 500, 0), ('hidden', 'Private', 'cli', 999, 1), ('internal', 'Internal', 'subagent', 999, 0)])
            db.execute("INSERT INTO messages (id,session_id,role,content,timestamp) VALUES (1,'old','user','Alice needs to hand off the draft to Bob. Bob has not received it.',1)")
            db.execute("INSERT INTO messages (id,session_id,role,content,timestamp) VALUES (2,'old','assistant','Draft ready; handoff is still awaiting user confirmation.',2)")
            for i in range(3, 203):
                db.execute("INSERT INTO messages (id,session_id,role,content,timestamp) VALUES (?,'other','user','OTHER PRIVATE',?)", (i, i))
        self.server = Server(self.c, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.c.close()
        self.tmp.cleanup()

    def api(self, path='/api/lookout', data=None, auth=True, origin=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=8)
        headers = {'Content-Type': 'application/json'}
        if auth:
            headers['Authorization'] = 'Bearer ' + self.c.token
        if origin:
            headers['Origin'] = origin
        conn.request('POST' if data is not None else 'GET', path, json.dumps(data) if data is not None else None, headers)
        reply = conn.getresponse()
        result = (reply.status, json.loads(reply.read()))
        conn.close()
        return result

    def project(self, **changes):
        body = dict(name='Example', summary='User notes', decisions='', next_action='', session_ids=['old'])
        body.update(changes)
        code, state = self.api('/api/project-save', body)
        self.assertEqual(code, 200, state)
        return state['projects'][-1]

    def watch(self, project=None, **changes):
        project = project or self.project()
        body = dict(project_id=project['id'], title='Confirm handoff', outcome='Bob receives draft', stop_condition='Pause if cancelled', enabled=False, interval_minutes=30)
        body.update(changes)
        code, state = self.api('/api/watch-save', body)
        self.assertEqual(code, 200, state)
        return state['watches'][-1]

    def defer(self):
        self.c.pool.shutdown(wait=True)
        self.c.pool = DeferredPool()

    def wait(self):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            code, state = self.api()
            self.assertEqual(code, 200, state)
            w = state['watches'][-1]
            if w['review_status'] == 'idle':
                return w
            time.sleep(.02)
        self.fail('Review did not finish')

    def draft(self, ref='conversation:old:1'):
        return {'findings': [dict(title='Candidate missing handoff', body='Bob may still need the draft; no receipt is recorded.', next_action='Ask Bob to confirm receipt.', source_ids=[ref])]}

    def run_review(self, w):
        code, state = self.api('/api/watch-review', {'id': w['id']})
        self.assertEqual(code, 202, state)
        return self.wait()

    def test_project_notes_and_watch_goal_edits_invalidate_old_findings(self):
        p = self.project()
        w = self.watch(p)
        self.l.generate = lambda watch, project, changes: self.draft()
        self.assertTrue(self.run_review(w)['findings'])
        self.project(id=p['id'], decisions='Do not hand off until legal approval')
        self.assertEqual(self.api()[1]['watches'][0]['findings'], [])
        self.assertTrue(self.run_review(w)['findings'])
        self.watch(p, id=w['id'], outcome='Legal approves the draft before handoff')
        self.assertEqual(self.api()[1]['watches'][0]['findings'], [])

    def test_scoped_old_sources_not_starved_by_global_recent_history(self):
        p = self.project()
        self.assertEqual([r['id'] for r in p['scent']['changes']], ['conversation:old:1', 'conversation:old:2'])
        self.assertNotIn('OTHER PRIVATE', json.dumps(p))
        self.assertEqual(self.api('/api/lookout-sources')[0], 200)
        self.assertEqual({r['id'] for r in self.api('/api/lookout-sources')[1]['sessions']}, {'old', 'other'})

    def test_explicit_sources_validation_and_strict_fields(self):
        for ids in [['missing'], ['hidden'], ['internal'], ['old', 'old'], 'old', [3]]:
            body = dict(name='Bad', summary='', decisions='', next_action='', session_ids=ids)
            self.assertEqual(self.api('/api/project-save', body)[0], 400)
        p = self.project()
        base = dict(project_id=p['id'], title='x', outcome='y', stop_condition='', enabled=False, interval_minutes=30)
        for key, value in [('enabled', 1), ('interval_minutes', True), ('interval_minutes', 29), ('interval_minutes', 1441), ('title', ''), ('extra', True)]:
            self.assertEqual(self.api('/api/watch-save', dict(base, **{key: value}))[0], 400)

    def test_hidden_analysis_tool_and_internal_rows_never_visible(self):
        with sqlite3.connect(self.c.home / 'state.db', factory=ClosingConnection) as db:
            for i, values in enumerate([('assistant', 'analysis', None, None), ('user', 'hidden', None, None), ('assistant', None, '{"channel":"analysis"}', None), ('assistant', None, None, '[{"function":{}}]'), ('tool', None, None, None)], 300):
                db.execute('INSERT INTO messages (id,session_id,role,content,timestamp,display_kind,display_metadata,tool_calls) VALUES (?,\'old\',?,\'SECRET\',?,?,?,?)', (i, values[0], i, *values[1:]))
            db.execute("INSERT INTO messages (id,session_id,role,content,timestamp) VALUES (400,'old','user','[SYSTEM MESSAGE hidden',400)")
        self.assertNotIn('SECRET', json.dumps(self.project()))

    def test_get_checkpoint_nonmutation_and_explicit_open(self):
        p = self.project()
        self.assertIsNone(p['last_opened_at'])
        self.assertIsNone(self.api()[1]['projects'][0]['last_opened_at'])
        code, state = self.api('/api/scent-open', {'id': p['id']})
        self.assertEqual(code, 200)
        checkpoint = state['projects'][0]['last_opened_at']
        self.assertTrue(checkpoint)
        self.assertEqual(state['projects'][0]['scent']['changes'], [])
        self.assertEqual(self.api()[1]['projects'][0]['last_opened_at'], checkpoint)
        with sqlite3.connect(self.c.home / 'state.db', factory=ClosingConnection) as db:
            db.execute("INSERT INTO messages (id,session_id,role,content,timestamp) VALUES (500,'old','user','New change',?)", (time.time() + 1,))
        self.assertEqual(len(self.api()[1]['projects'][0]['scent']['changes']), 1)

    def test_unknown_read_error_is_not_healthy_or_empty_success(self):
        self.project()
        (self.c.home / 'state.db').unlink()
        scent = self.api()[1]['projects'][0]['scent']
        self.assertTrue(scent['error'])
        self.assertIn('Unknown', scent['coverage'])
        self.assertEqual(self.api('/api/lookout-sources')[0], 502)

    def test_new_watch_explicit_enable_due_cadence_not_immediate(self):
        self.defer()
        w = self.watch()
        self.l.schedule()
        self.assertFalse(self.c.pool.jobs)
        w = self.watch(self.api()[1]['projects'][0], id=w['id'], enabled=True)
        self.assertEqual(w['status'], 'active')
        self.l.schedule()
        self.assertFalse(self.c.pool.jobs)
        with self.c.lock, self.c.connect() as db:
            row = self.l.get(db, 'watches', w['id'])
            row['next_review_at'] = '2000-01-01T00:00:00+00:00'
            self.l.put(db, 'watches', row)
        self.l.schedule()
        self.l.schedule()
        self.assertEqual(len(self.c.pool.jobs), 1)

    def test_atomic_manual_review_claim_threads_and_second_instance(self):
        self.defer()
        w = self.watch()
        other = Lookout(self.c)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            replies = list(pool.map(lambda i: (self.l if i % 2 else other).review({'id': w['id']}), range(12)))
        self.assertEqual(len(self.c.pool.jobs), 1)
        self.assertTrue(all(s['watches'][0]['review_status'] == 'queued' for s in replies))
        self.assertEqual(self.api('/api/watch-review', {'id': w['id']})[0], 202)
        self.assertEqual(len(self.c.pool.jobs), 1)

    def test_restart_abandons_dead_claim_without_retry_or_stealing_live(self):
        self.defer()
        w = self.watch(enabled=True)
        self.l.review({'id': w['id']})
        Lookout(self.c)
        self.assertEqual(self.api()[1]['watches'][0]['review_status'], 'queued')
        with self.c.connect() as db:
            item = self.l.get(db, 'watches', w['id'])
            item['_pid'] = 99999999
            self.l.put(db, 'watches', item)
        Lookout(self.c)
        item = self.api()[1]['watches'][0]
        self.assertEqual(item['review_status'], 'idle')
        self.assertIsNone(item['next_review_at'])
        self.assertIn('not retried', item['last_error'])
        self.l.schedule()
        self.assertEqual(len(self.c.pool.jobs), 1)

    def test_findings_notifications_dedupe_never_auto_complete(self):
        w = self.watch()
        self.l.generate = lambda *args: self.draft()
        first = self.run_review(w)
        self.assertEqual(first['status'], 'paused')
        self.assertEqual(len(first['findings']), 1)
        self.assertIsNone(first['last_error'])
        self.run_review(w)
        with self.c.connect() as db:
            count = db.execute("SELECT count(*) FROM notifications WHERE id LIKE 'watch-%'").fetchone()[0]
        self.assertEqual(count, 1)
        self.assertEqual(self.api()[1]['watches'][0]['findings'][0]['source_ids'], ['conversation:old:1'])

    def test_error_preserves_previous_success_and_never_automatic_retry(self):
        w = self.watch(enabled=True)
        self.l.generate = lambda *args: self.draft()
        good = self.run_review(w)
        self.l.generate = lambda *args: self.draft('conversation:other:3')
        failed = self.run_review(w)
        self.assertEqual(failed['findings'], good['findings'])
        self.assertEqual(failed['reviewed_at'], good['reviewed_at'])
        self.assertTrue(failed['last_error'])
        self.assertIsNone(failed['next_review_at'])
        self.assertNotIn('OTHER PRIVATE', json.dumps(failed))

    def test_source_removal_clears_results_and_pending_scope_race(self):
        p = self.project()
        w = self.watch(p)
        self.l.generate = lambda *args: self.draft()
        self.assertTrue(self.run_review(w)['findings'])
        self.project(id=p['id'], session_ids=[])
        self.assertEqual(self.api()[1]['watches'][0]['findings'], [])
        self.project(id=p['id'], session_ids=['old'])
        self.defer()
        self.l.review({'id': w['id']})
        self.project(id=p['id'], session_ids=[])
        fn, *args = self.c.pool.jobs[0]
        fn(*args)
        row = self.api()[1]['watches'][0]
        self.assertEqual(row['findings'], [])
        self.assertTrue(row['last_error'])

    def test_source_message_deleted_hidden_or_changed_invalidates_evidence(self):
        w = self.watch()
        self.l.generate = lambda *args: self.draft()
        self.run_review(w)
        with sqlite3.connect(self.c.home / 'state.db', factory=ClosingConnection) as db:
            db.execute("UPDATE messages SET content='Changed' WHERE id=1")
        self.assertEqual(self.api()[1]['watches'][0]['findings'], [])
        self.run_review(w)
        with sqlite3.connect(self.c.home / 'state.db', factory=ClosingConnection) as db:
            db.execute('UPDATE sessions SET hidden=1 WHERE id=\'old\'')
        state = self.api()[1]
        self.assertEqual(state['watches'][0]['findings'], [])
        self.assertTrue(state['projects'][0]['scent']['error'])

    def test_pause_resume_complete_reopen_delete_and_archive_boundaries(self):
        p = self.project()
        w = self.watch(p, enabled=True)
        def action(a):
            return self.api('/api/watch-action', {'id': w['id'], 'action': a})
        self.assertEqual(action('pause')[1]['watches'][0]['status'], 'paused')
        resumed = action('resume')[1]['watches'][0]
        self.assertTrue(resumed['enabled'])
        self.assertGreater(resumed['next_review_at'], resumed.get('last_review_at') or '')
        self.assertEqual(action('complete')[1]['watches'][0]['status'], 'completed')
        self.assertEqual(self.api('/api/watch-review', {'id': w['id']})[0], 400)
        self.assertEqual(action('resume')[0], 400)
        self.assertFalse(action('reopen')[1]['watches'][0]['enabled'])
        self.api('/api/project-action', {'id': p['id'], 'action': 'archive'})
        self.assertEqual(action('resume')[0], 400)
        self.assertEqual(self.api('/api/watch-review', {'id': w['id']})[0], 400)
        self.api('/api/project-action', {'id': p['id'], 'action': 'restore'})
        self.assertFalse(self.api()[1]['watches'][0]['enabled'])
        self.assertEqual(action('delete')[1]['watches'], [])
        self.assertEqual(self.api('/api/watch-review', {'id': w['id']})[0], 400)

    def test_pause_does_not_cancel_inflight_manual_but_archive_discards(self):
        w = self.watch()
        entered, release = threading.Event(), threading.Event()
        def generate(*args):
            entered.set()
            release.wait(5)
            return self.draft()
        self.l.generate = generate
        self.api('/api/watch-review', {'id': w['id']})
        self.assertTrue(entered.wait(2))
        self.api('/api/watch-action', {'id': w['id'], 'action': 'pause'})
        release.set()
        self.assertTrue(self.wait()['findings'])
        release.clear()
        entered.clear()
        self.api('/api/watch-review', {'id': w['id']})
        self.assertTrue(entered.wait(2))
        self.api('/api/project-action', {'id': w['project_id'], 'action': 'archive'})
        release.set()
        self.assertTrue(self.wait()['last_error'])

    def test_no_evidence_no_model_call_or_manufactured_findings(self):
        w = self.watch(self.project(session_ids=[]))
        with patch.object(self.l, 'generate', side_effect=AssertionError('must not call')) as generate:
            result = self.run_review(w)
        generate.assert_not_called()
        self.assertEqual(result['findings'], [])
        self.assertIsNone(result['last_error'])

    def test_model_sources_and_shape_strict_validation(self):
        changes = self.l.changes(self.project(), checkpoint=False)
        for ref in ['priorities', 'conversation:other:3', 'conversation:old:999', '', 1]:
            with self.assertRaises(ValueError):
                self.l.findings(self.draft(ref), changes)
        with self.assertRaises(ValueError):
            self.l.findings({'findings': self.draft()['findings'] * 4}, changes)
        bad = self.draft()
        bad['findings'][0]['completed'] = True
        with self.assertRaises(ValueError):
            self.l.findings(bad, changes)

    def test_authenticated_apis_host_origin_and_csrf(self):
        for path in ['/api/lookout', '/api/lookout-sources']:
            self.assertEqual(self.api(path, auth=False)[0], 401)
            self.assertEqual(self.api(path, origin='https://evil.invalid')[0], 403)
        for path in ['/api/project-save', '/api/project-action', '/api/scent-open', '/api/watch-save', '/api/watch-action', '/api/watch-review']:
            self.assertEqual(self.api(path, {}, auth=False)[0], 401)
            self.assertEqual(self.api(path, {}, origin='https://evil.invalid')[0], 403)

    def test_profile_name_rejects_imported_cross_profile_sessions(self):
        with sqlite3.connect(self.c.home / 'state.db', factory=ClosingConnection) as db:
            db.execute('ALTER TABLE sessions ADD COLUMN profile_name TEXT')
            db.execute("UPDATE sessions SET profile_name='another-profile' WHERE id='other'")
        self.assertNotIn('other', {s['id'] for s in self.api('/api/lookout-sources')[1]['sessions']})
        body = dict(name='Bad', summary='', decisions='', next_action='', session_ids=['other'])
        self.assertEqual(self.api('/api/project-save', body)[0], 400)
        self.project()

    def test_atomic_claim_independent_companion_connections(self):
        self.defer()
        w = self.watch()
        other = Companion(home=self.root, profile='test', hermes=sys.executable)
        other.pool.shutdown(wait=True)
        other.pool = DeferredPool()
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                replies = list(pool.map(lambda i: (self.l if i % 2 else other.lookout).review({'id': w['id']}), range(12)))
            self.assertEqual(len(self.c.pool.jobs) + len(other.pool.jobs), 1)
            self.assertTrue(all(r['watches'][0]['review_status'] == 'queued' for r in replies))
        finally:
            other.close()

    def test_changed_goal_and_message_during_review_discards_new_result(self):
        p = self.project()
        w = self.watch(p)
        entered, release = threading.Event(), threading.Event()
        def generate(*args):
            entered.set()
            release.wait(5)
            return self.draft()
        self.l.generate = generate
        self.api('/api/watch-review', {'id': w['id']})
        self.assertTrue(entered.wait(2))
        with sqlite3.connect(self.c.home / 'state.db', factory=ClosingConnection) as db:
            db.execute("UPDATE messages SET content='Changed while reviewing' WHERE id=1")
        release.set()
        result = self.wait()
        self.assertEqual(result['findings'], [])
        self.assertTrue(result['last_error'])
        self.defer()
        self.l.review({'id': w['id']})
        self.watch(p, id=w['id'], outcome='Different outcome')
        fn, *args = self.c.pool.jobs[0]
        fn(*args)
        self.assertTrue(self.api()[1]['watches'][0]['last_error'])

    def test_review_actual_worker_local_provider_zero_schemas(self):
        captured = []
        result = self.draft()
        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_POST(self):
                captured.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                body = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(result)}}]}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)
        provider = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
        thread = threading.Thread(target=provider.serve_forever, daemon=True)
        thread.start()
        try:
            package = self.root / 'hermes_cli'
            package.mkdir()
            (package / '__init__.py').write_text('')
            (package / 'config.py').write_text('def load_config(): return {"model":{"default":"fixture"}}')
            (package / 'runtime_provider.py').write_text('def resolve_runtime_provider(**kwargs): return ' + repr(dict(provider='custom', api_mode='chat_completions', api_key='fixture-only', base_url=f'http://127.0.0.1:{provider.server_port}/v1')))
            (self.root / 'dotenv.py').write_text('def dotenv_values(*args, **kwargs): return {}')
            worker = str(Path(__file__).with_name('night_shift.py'))
            self.c.night_shift.command = lambda: [sys.executable, '-I', '-c', 'import sys,runpy;sys.path.insert(0,' + repr(str(Path(__file__).parent)) + ');sys.path.insert(0,' + repr(str(self.root)) + ');runpy.run_path(' + repr(worker) + ',run_name="__main__")']
            report = self.run_review(self.watch())
            self.assertIsNone(report['last_error'], report)
            self.assertEqual(len(report['findings']), 1)
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0]['tools'], [])
            self.assertEqual(captured[0]['tool_choice'], 'none')
            prompt = captured[0]['messages'][0]['content']
            self.assertIn('missing handoffs', prompt)
            self.assertNotIn('OTHER PRIVATE', prompt)
            self.assertEqual(captured[0]['max_tokens'], 2000)
        finally:
            provider.shutdown()
            provider.server_close()
            thread.join()

    def test_installed_runtime_local_provider_disposable_profile(self):
        executable = shutil.which('hermes')
        if not executable:
            self.skipTest('Hermes runtime not installed')
        captured = []
        result = self.draft()
        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_POST(self):
                captured.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(result)}}]}).encode())
        provider = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
        thread = threading.Thread(target=provider.serve_forever, daemon=True)
        thread.start()
        original = self.c.hermes
        try:
            self.c.hermes = executable
            (self.c.home / 'config.yaml').write_text(json.dumps({'model': {'default': 'fixture', 'provider': 'custom', 'base_url': f'http://127.0.0.1:{provider.server_port}/v1', 'api_key': 'fixture-only'}}))
            report = self.run_review(self.watch())
            self.assertIsNone(report['last_error'], report)
            self.assertEqual(len(report['findings']), 1)
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0]['tools'], [])
        finally:
            self.c.hermes = original
            provider.shutdown()
            provider.server_close()
            thread.join()


if __name__ == '__main__':
    unittest.main()
