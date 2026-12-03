"""Isolated desktop conversation tests; never contact a model or installed bridge."""
import base64
import http.client
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from backend import Companion, Server
from desktop_chat import DesktopChat, FAILURE

SCRATCH = Path(os.environ.get('HERMES_HOME') or Path.home() / '.cache' / 'woof-tests') / 'cache' / 'scratch'


class DesktopChatTests(unittest.TestCase):
    def setUp(self):
        SCRATCH.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.root = Path(self.tmp.name)
        (self.root / 'profiles' / 'other').mkdir(parents=True)
        self.c = Companion(home=self.root, profile='test', hermes=sys.executable)
        self.chat = self.c.desktop_chat

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    def send(self, profile='test', message='Hello', request='r1', conversation=None):
        state = self.chat.state({'profile': profile})
        return self.chat.send({'profile': profile, 'message': message, 'request_id': request,
                               'conversation_id': conversation or state['conversation_id']})

    def wait(self, profile='test', conversation=None):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            state = self.chat.state(dict(profile=profile, **({'conversation_id': conversation} if conversation else {})))
            if not state['busy']:
                return state
            time.sleep(.01)
        self.fail('chat worker did not finish')

    def test_profiles_allowlist_and_read_only_state(self):
        self.assertEqual(self.chat.profiles(), {'profiles': [
            {'id': 'default', 'label': 'default', 'avatar': {'kind': 'initials', 'value': 'DE'}},
            {'id': 'other', 'label': 'other', 'avatar': {'kind': 'initials', 'value': 'OT'}},
            {'id': 'test', 'label': 'test', 'avatar': {'kind': 'initials', 'value': 'TE'}}], 'default_profile': 'test'})
        statements = []
        original_connect = self.c.connect
        def traced_connect():
            db = original_connect()
            db.set_trace_callback(statements.append)
            return db
        with patch.object(self.c, 'connect', traced_connect), patch.object(self.chat, 'execute', side_effect=AssertionError('must not launch')):
            first = self.chat.state({'profile': 'test'})
            self.assertEqual(first, self.chat.state({'profile': 'test'}))
            self.assertEqual(first['messages'], [])
        for profile in ('../other', 'missing', '/tmp', '', None, [], 'Test'):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                self.chat.state({'profile': profile})
        self.assertTrue(statements)
        self.assertTrue(all(sql.startswith('SELECT') for sql in statements), statements)

    def test_resume_profile_isolation_persistence_and_reset(self):
        calls = []
        def runner(profile, message, sid):
            calls.append((profile, message, sid))
            return 'Reply to ' + message, sid or profile + '-owned-session'
        self.chat.execute = runner
        initial = self.chat.state({'profile': 'test'})
        self.send()
        first = self.wait()
        self.send(message='Again', request='r2')
        self.wait()
        self.send(profile='other')
        self.wait('other')
        self.assertEqual(calls, [('test', 'Hello', None), ('test', 'Again', 'test-owned-session'),
                                 ('other', 'Hello', None)])
        self.assertEqual(first['messages'][0]['request_id'], 'r1')
        self.assertEqual([m['role'] for m in first['messages']], ['user', 'assistant'])
        self.chat.close()
        self.chat = self.c.desktop_chat = DesktopChat(self.c)
        self.assertEqual(len(self.chat.state({'profile': 'test'})['messages']), 4)
        new = self.chat.reset({'profile': 'test', 'conversation_id': initial['conversation_id']})
        self.assertNotEqual(new['conversation_id'], initial['conversation_id'])
        self.assertEqual(new['messages'], [])
        with self.c.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM desktop_messages WHERE profile=? AND conversation_id=?',
                                        ('test', initial['conversation_id'])).fetchone()[0], 4)
        self.assertEqual(len(self.chat.state({'profile': 'other'})['messages']), 2)
        self.chat.execute = runner
        self.send(conversation=initial['conversation_id'], request='r3')
        self.wait(conversation=initial['conversation_id'])
        self.assertEqual(calls[-1], ('test', 'Hello', 'test-owned-session'))
        self.assertEqual(self.chat.state({'profile': 'test'})['conversation_id'], new['conversation_id'])

    def test_idempotency_and_busy_guards(self):
        entered, release = threading.Event(), threading.Event()
        calls = []
        def runner(*args):
            calls.append(args)
            entered.set()
            release.wait(4)
            return 'done', 'owned'
        self.chat.execute = runner
        try:
            queued = self.send()
            self.assertTrue(queued['busy'])
            self.assertEqual(queued['status'], 'queued')
            self.assertTrue(entered.wait(2))
            self.assertEqual(len(self.send()['messages']), 1)
            with self.assertRaises(ValueError):
                self.send(message='changed')
            with self.assertRaises(ValueError):
                self.send(request='another')
            with self.assertRaises(ValueError):
                self.chat.reset({'profile': 'test', 'conversation_id': queued['conversation_id']})
        finally:
            release.set()
        done = self.wait()
        self.assertEqual(self.send(), done)
        self.assertEqual(len(calls), 1)

    def test_failed_turn_safe_error_and_no_silent_context_restart(self):
        self.chat.execute = lambda *_: (_ for _ in ()).throw(RuntimeError('SECRET_PROVIDER_TOKEN'))
        self.send()
        state = self.wait()
        self.assertEqual(state['status'], 'error')
        self.assertEqual(state['last_error'], FAILURE)
        self.assertNotIn('error', state)
        self.assertNotIn('SECRET', json.dumps(state))
        self.assertEqual(state['messages'][0]['status'], 'error')
        self.assertEqual(self.send(), state)  # replay is not execution
        with self.assertRaises(ValueError):
            self.send(request='r2')
        self.chat.reset({'profile': 'test', 'conversation_id': state['conversation_id']})

    def test_restart_marks_interrupted_admission_without_retry(self):
        self.chat.close()
        with self.c.connect() as db:
            db.execute("UPDATE desktop_treats SET status='running' WHERE profile='test'")
        self.chat = self.c.desktop_chat = DesktopChat(self.c)
        state = self.chat.state({'profile': 'test'})
        self.assertFalse(state['busy'])
        self.assertEqual(state['last_error'], FAILURE)
        with self.assertRaises(ValueError):
            self.send()

    def test_input_bounds_and_stale_conversation(self):
        for value in ('', ' ', '\x00', 'x' * 16001, None, 3):
            with self.subTest(value=str(value)[:20]), self.assertRaises(ValueError):
                self.send(message=value)
        for value in ('bad/request', '', None):
            with self.assertRaises(ValueError):
                self.send(request=value)
        with self.assertRaises(ValueError):
            self.send(conversation='not-the-current-conversation')
        self.assertEqual(self.chat.state({'profile': 'test'})['messages'], [])

    def test_independent_instances_atomic_admission_and_live_claim_not_stolen(self):
        second = DesktopChat(self.c)
        entered, release = threading.Event(), threading.Event()
        calls = []
        def runner(profile, message, session_id):
            calls.append(message)
            entered.set()
            release.wait(4)
            return 'reply', 'owned'
        self.chat.execute = runner
        second.execute = runner
        state = self.chat.state({'profile': 'test'})
        barrier = threading.Barrier(2)
        results = []
        def submit(chat, rid):
            barrier.wait()
            try:
                results.append(chat.send({'profile': 'test', 'conversation_id': state['conversation_id'],
                                          'message': rid, 'request_id': rid})['status'])
            except ValueError:
                results.append('rejected')
        workers = [threading.Thread(target=submit, args=(chat, rid)) for chat, rid in
                   ((self.chat, 'one'), (second, 'two'))]
        try:
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(3)
            self.assertEqual(sorted(results), ['queued', 'rejected'])
            self.assertTrue(entered.wait(2))
            third = DesktopChat(self.c)
            try:
                self.assertTrue(third.state({'profile': 'test'})['busy'])
                self.assertIsNone(third.state({'profile': 'test'})['last_error'])
            finally:
                third.close()
        finally:
            release.set()
            second.close()
        self.wait()
        self.assertEqual(len(calls), 1)

    def test_symlink_profile_rejected(self):
        other = self.root / 'profiles' / 'other'
        other.rmdir()
        other.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.chat.state({'profile': 'other'})
        fresh = DesktopChat(self.c)
        try:
            self.assertNotIn('other', fresh.homes)
        finally:
            fresh.close()

    def fake_cli(self, body):
        executable = self.root / 'fake-hermes'
        executable.write_text('#!' + sys.executable + '\n' + body)
        executable.chmod(0o700)
        self.c.hermes = executable

    def test_real_subprocess_stdin_json_resume_and_profile_environment(self):
        self.fake_cli('''import json, os, sys
from pathlib import Path
args = sys.argv[1:]
assert args[0:2] == ['--profile', os.environ['HERMES_PROFILE']]
assert '--format' in args and 'stream-json' in args
assert '--query-file' in args and '-' in args
assert '--yolo' not in args and '--accept-hooks' not in args
assert '--no-restore-cwd' not in args and '--run-budget' not in args
assert args[args.index('--in') + 1] == os.environ['HERMES_HOME']
assert args[args.index('--source') + 1] == 'cli'
assert 'HERMES_SESSION_ID' not in os.environ
assert 'OPENAI_API_KEY' not in os.environ
assert Path.cwd() == Path(os.environ['HERMES_HOME'])
assert os.environ['TMPDIR'] == str(Path.cwd() / 'cache' / 'scratch')
prompt = sys.stdin.read()
sid = args[args.index('--resume') + 1] if '--resume' in args else 'new-owned-session'
print(json.dumps({'type': 'tool_result', 'output': 'private tool text'}))
print(json.dumps({'type': 'result', 'session_id': sid, 'exit_code': 0,
                  'text': json.dumps({'prompt': prompt, 'profile': os.environ['HERMES_PROFILE'], 'resumed': '--resume' in args})}))
''')
        with patch.dict(os.environ, {'HERMES_SESSION_ID': 'slack-session', 'OPENAI_API_KEY': 'wrong-profile'}):
            prompt = 'Quotes " and $(touch NO) and `echo nope`\nnew line'
            self.send(message=prompt)
            first = self.wait()
            self.assertEqual(first['status'], 'idle', first)
            reply = json.loads(first['messages'][-1]['content'])
            self.assertEqual(reply, {'prompt': prompt, 'profile': 'test', 'resumed': False})
            self.send(message='second', request='r2')
            second = self.wait()
            self.assertTrue(json.loads(second['messages'][-1]['content'])['resumed'])
            self.send(profile='other')
            other = self.wait('other')
            self.assertFalse(json.loads(other['messages'][-1]['content'])['resumed'])
        self.assertNotIn('private tool text', json.dumps(second))
        self.assertFalse((self.root / 'NO').exists())
        self.assertEqual(self.c.db_path.stat().st_mode & 0o777, 0o600)

    def test_malformed_or_failed_cli_output_never_appears_as_reply(self):
        for output in ({'type': 'result', 'text': 'raw-secret', 'exit_code': 1, 'error': 'raw-secret'},
                       {'type': 'result', 'text': 'raw-secret', 'exit_code': 0},
                       {'type': 'text', 'text': 'raw-secret'}):
            with self.subTest(output=output):
                self.fake_cli('print(' + repr(json.dumps(output)) + ')\n')
                self.send()
                state = self.wait()
                self.assertEqual(state['status'], 'error')
                self.assertNotIn('raw-secret', json.dumps(state))
                self.chat.reset({'profile': 'test', 'conversation_id': state['conversation_id']})

    def test_close_kills_running_cli_without_replay(self):
        self.fake_cli('import time\ntime.sleep(60)\n')
        self.send()
        deadline = time.monotonic() + 3
        while not self.chat.processes and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(self.chat.processes)
        self.chat.close()
        self.assertFalse(self.chat.processes)
        self.assertEqual(self.chat.state({'profile': 'test'})['status'], 'error')

    def test_migration_preserves_current_session_and_recovers_archives(self):
        self.chat.close()
        with self.c.connect() as db:
            db.execute('DROP TABLE desktop_treats')
            db.execute("UPDATE desktop_conversations SET session_id='legacy-session' WHERE profile='test'")
            current = db.execute("SELECT conversation_id FROM desktop_conversations WHERE profile='test'").fetchone()[0]
            for cid, mid in ((current, 'current-msg'), ('old-archive', 'archive-msg')):
                db.execute("INSERT INTO desktop_messages(id,profile,conversation_id,role,content,status) VALUES (?,'test',?,'assistant','preserved','done')", (mid, cid))
        self.chat = self.c.desktop_chat = DesktopChat(self.c)
        state = self.chat.state({'profile': 'test'})
        self.assertEqual(state['messages'][0]['id'], 'current-msg')
        self.assertTrue(state['resumable'])
        recovered = self.chat.treat_open({'profile': 'test', 'conversation_id': 'old-archive'})
        self.assertFalse(recovered['resumable'])
        self.assertEqual(recovered['messages'][0]['id'], 'archive-msg')
        self.assertIn('cannot be resumed', recovered['last_error'])
        with self.assertRaises(ValueError):
            self.send()
        calls = []
        self.chat.execute = lambda p, m, sid: (calls.append(sid) or 'reply', sid or 'new')
        self.send(conversation=current)
        self.wait(conversation=current)
        self.assertEqual(calls, ['legacy-session'])
        self.chat.close()
        self.chat = self.c.desktop_chat = DesktopChat(self.c)
        self.assertEqual(len(self.chat.treats({'profile': 'test'})['treats']), 2)
        self.assertEqual(self.chat.state({'profile': 'test'})['conversation_id'], 'old-archive')

    def test_named_treats_fake_process_resume_restart_and_idempotency(self):
        self.fake_cli('''import json, sys, secrets
args = sys.argv
sid = args[args.index('--resume')+1] if '--resume' in args else secrets.token_hex(10)
print(json.dumps({'type':'result','exit_code':0,'session_id':sid,'text':sid+':'+sys.stdin.read()}))
''')
        create = {'profile': 'test', 'title': 'First Treat', 'request_id': 'create-1'}
        first = self.chat.treat_create(create)
        one = first['conversation_id']
        self.assertEqual(self.chat.state({'profile': 'test'}), first)
        self.send(request='same', conversation=one)
        first = self.wait(conversation=one)
        session = first['messages'][-1]['content'].split(':')[0]
        second = self.chat.treat_create(dict(create, title='Second Treat', request_id='create-2'))
        two = second['conversation_id']
        self.send(request='same', conversation=two)  # request IDs are scoped to Treat
        second = self.wait(conversation=two)
        self.assertNotEqual(second['messages'][-1]['content'].split(':')[0], session)
        self.assertEqual(self.chat.treat_create(create), first)
        self.assertEqual(self.chat.state({'profile': 'test'})['conversation_id'], two)  # replay does not switch
        with self.assertRaises(ValueError):
            self.chat.treat_create(dict(create, title='Different'))
        with self.assertRaises(ValueError):
            self.send(conversation=one, message='different', request='same')
        self.chat.close()
        self.chat = self.c.desktop_chat = DesktopChat(self.c)
        self.assertEqual(self.chat.state({'profile': 'test'})['conversation_id'], two)
        self.chat.treat_open({'profile': 'test', 'conversation_id': one})
        self.assertEqual(self.chat.state({'profile': 'test'}), first)
        self.send(conversation=one, message='Continued', request='next')
        continued = self.wait(conversation=one)
        self.assertEqual(continued['messages'][-1]['content'], session + ':Continued')
        self.assertEqual(self.chat.state({'profile': 'test', 'conversation_id': two}), second)
        for method in (self.chat.state, self.chat.treat_open):
            with self.assertRaises(ValueError):
                method({'profile': 'other', 'conversation_id': one})
        with self.assertRaises(ValueError):
            self.send(profile='other', conversation=one)
        for title in ('', ' ', 'x'*121, 'bad\nname', None, 7):
            with self.assertRaises(ValueError):
                self.chat.treat_create(dict(create, title=title, request_id='invalid'))
        statements = []
        original = self.c.connect
        def traced():
            db = original()
            db.set_trace_callback(statements.append)
            return db
        with patch.object(self.c, 'connect', traced):
            listed = self.chat.treats({'profile': 'test'})
        self.assertEqual(len(listed['treats']), 3)
        self.assertEqual(listed['current_conversation_id'], one)
        self.assertTrue(all(sql.startswith('SELECT') for sql in statements))

    def test_busy_treat_switch_and_completion_are_isolated(self):
        entered, release = threading.Event(), threading.Event()
        def runner(*args):
            entered.set()
            release.wait(4)
            return 'original reply', 'original-session'
        self.chat.execute = runner
        original = self.send()
        one = original['conversation_id']
        try:
            self.assertTrue(entered.wait(2))
            second = self.chat.treat_create({'profile': 'test', 'title': 'While busy', 'request_id': 'create-busy'})
            two = second['conversation_id']
            self.assertFalse(second['busy'])
            self.assertTrue(self.chat.state({'profile': 'test', 'conversation_id': one})['busy'])
            self.chat.treat_open({'profile': 'test', 'conversation_id': one})
            self.chat.treat_open({'profile': 'test', 'conversation_id': two})
            with self.assertRaises(ValueError):
                self.send(conversation=two)
        finally:
            release.set()
        done = self.wait(conversation=one)
        self.assertEqual(done['messages'][-1]['content'], 'original reply')
        self.assertEqual(self.chat.state({'profile': 'test'}), second)
        self.send(conversation=two)
        self.assertEqual(len(self.wait(conversation=two)['messages']), 2)
        self.assertEqual(self.chat.state({'profile': 'test', 'conversation_id': one}), done)

    def test_avatar_validation_persistence_and_no_profile_config_writes(self):
        photo = 'data:image/jpeg;base64,' + base64.b64encode(b'\xff\xd8\xff\xe0payload\xff\xd9').decode()
        (self.root / 'profiles' / 'other' / 'config.yaml').write_text('fixture: unchanged\n')
        snapshots = {str(p): p.read_bytes() for p in self.root.rglob('config.yaml')}
        for avatar in ({'kind': 'builtin', 'value': 'wolf'}, {'kind': 'photo', 'value': photo}):
            result = self.chat.profile_save({'profile': 'other', 'avatar': avatar})
            self.assertEqual(result, {'profile': 'other', 'avatar': avatar})
            self.assertEqual(next(p['avatar'] for p in self.chat.profiles()['profiles'] if p['id']=='other'), avatar)
        boundary = 'data:image/jpeg;base64,' + base64.b64encode(b'\xff\xd8\xff' + b'x' * 35995 + b'\xff\xd9').decode()
        self.chat.profile_save({'profile': 'test', 'avatar': {'kind': 'photo', 'value': boundary}})
        self.assertEqual(next(p['avatar']['value'] for p in self.chat.profiles()['profiles'] if p['id']=='test'), boundary)
        second = DesktopChat(self.c)
        try:
            self.assertEqual(next(p['avatar'] for p in second.profiles()['profiles'] if p['id']=='other')['value'], photo)
        finally:
            second.close()
        bad = [None, {}, {'kind': 'builtin', 'value': 'future'}, {'kind': 'photo', 'value': '/file.jpg'},
               {'kind': 'photo', 'value': 'https://example.com/x.jpg'}, {'kind': 'photo', 'value': 'data:image/svg+xml;base64,AAA='},
               {'kind': 'photo', 'value': 'data:image/jpeg;base64,@@@@'}, {'kind': 'photo', 'value': photo+'\n'},
               {'kind': 'photo', 'value': 'data:image/jpeg;base64,'+base64.b64encode(b'not jpeg').decode()},
               {'kind': 'photo', 'value': 'data:image/jpeg;base64,'+base64.b64encode(b'\xff\xd8\xff'+b'x'*36000+b'\xff\xd9').decode()},
               {'kind': 'photo', 'value': 'x'*50001}, {'kind': 'photo', 'value': 3}, {'kind': 'photo', 'value': photo, 'path':'/x'}]
        for avatar in bad:
            with self.subTest(avatar=str(avatar)[:80]), self.assertRaises(ValueError):
                self.chat.profile_save({'profile': 'other', 'avatar': avatar})
        self.chat.profile_save({'profile': 'other', 'avatar': {'kind': 'initials', 'value': ''}})
        self.assertEqual(next(p['avatar'] for p in self.chat.profiles()['profiles'] if p['id']=='other'), {'kind':'initials','value':'OT'})
        self.assertEqual({str(p): p.read_bytes() for p in self.root.rglob('config.yaml')}, snapshots)

    def test_authenticated_http_roundtrip_and_polling(self):
        entered, release = threading.Event(), threading.Event()
        def runner(profile, message, sid):
            entered.set()
            release.wait(4)
            return 'HTTP reply', 'http-owned'
        self.chat.execute = runner
        server = Server(self.c, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def request(path, data=None, auth=True, origin=None, host=None):
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
            headers = {'Content-Type': 'application/json'}
            if auth:
                headers['Authorization'] = 'Bearer ' + self.c.token
            if origin:
                headers['Origin'] = origin
            if host:
                headers['Host'] = host
            connection.request('GET' if data is None else 'POST', '/api/' + path,
                               body=None if data is None else json.dumps(data), headers=headers)
            response = connection.getresponse()
            result = response.status, json.loads(response.read())
            connection.close()
            return result
        try:
            self.assertEqual(request('chat-profiles', auth=False)[0], 401)
            self.assertEqual(request('chat-state', {'profile': 'test'}, auth=False)[0], 401)
            self.assertEqual(request('chat-profiles', origin='http://evil.invalid')[0], 403)
            new_routes = {
                'chat-treats': {'profile': 'test'},
                'chat-treat-create': {'profile': 'test', 'title': 'HTTP Treat', 'request_id': 'http-create'},
                'chat-treat-open': {'profile': 'test', 'conversation_id': 'unknown'},
                'chat-profile-save': {'profile': 'test', 'avatar': {'kind': 'builtin', 'value': 'wolf'}}}
            for route, payload in new_routes.items():
                self.assertEqual(request(route, payload, auth=False)[0], 401)
                self.assertEqual(request(route, payload, origin='http://evil.invalid')[0], 403)
                self.assertEqual(request(route, payload, host='evil.invalid')[0], 403)
            code, saved = request('chat-profile-save', new_routes['chat-profile-save'])
            self.assertEqual(code, 200)
            self.assertEqual(next(p['avatar'] for p in request('chat-profiles')[1]['profiles'] if p['id']=='test'), saved['avatar'])
            photo_avatar = {'kind': 'photo', 'value': 'data:image/jpeg;base64,' + base64.b64encode(b'\xff\xd8\xff' + b'x' * 35995 + b'\xff\xd9').decode()}
            self.assertEqual(request('chat-profile-save', {'profile': 'test', 'avatar': photo_avatar})[0], 200)
            self.assertEqual(next(p['avatar'] for p in request('chat-profiles')[1]['profiles'] if p['id']=='test'), photo_avatar)
            self.assertEqual(request('chat-profile-save', {'profile': 'test', 'avatar': {'kind':'photo', 'value':'file:///unsafe'}})[0], 400)
            self.assertEqual(next(p['avatar'] for p in request('chat-profiles')[1]['profiles'] if p['id']=='test'), photo_avatar)
            code, created = request('chat-treat-create', new_routes['chat-treat-create'])
            self.assertEqual(code, 200)
            self.assertEqual(request('chat-state', {'profile': 'test'})[1], created)
            self.assertEqual(request('chat-treat-create', new_routes['chat-treat-create'])[1], created)
            code, listed = request('chat-treats', {'profile': 'test'})
            self.assertEqual(code, 200)
            self.assertEqual(listed['current_conversation_id'], created['conversation_id'])
            self.assertIn(created['conversation_id'], [r['id'] for r in listed['treats']])
            opened = {'profile': 'test', 'conversation_id': created['conversation_id']}
            self.assertEqual(request('chat-treat-open', opened), (200, created))
            self.assertEqual(request('chat-state', opened)[1], created)
            self.assertIn('desktop-chat-v1', request('info')[1]['capabilities'])
            self.assertEqual(request('chat-profiles')[1]['default_profile'], 'test')
            code, initial = request('chat-state', {'profile': 'test'})
            self.assertEqual(code, 200)
            data = {'profile': 'test', 'conversation_id': initial['conversation_id'],
                    'message': 'HTTP hello', 'request_id': 'http-request'}
            code, queued = request('chat-send', data)
            self.assertEqual(code, 202)
            self.assertEqual(queued['messages'][0]['request_id'], 'http-request')
            self.assertTrue(entered.wait(2))
            self.assertTrue(request('chat-state', {'profile': 'test'})[1]['busy'])
            self.assertEqual(request('chat-reset', {'profile': 'test', 'conversation_id': initial['conversation_id']})[0], 400)
            release.set()
            final = self.wait()
            self.assertEqual(request('chat-state', {'profile': 'test'})[1], final)
            self.assertEqual(final['messages'][-1]['content'], 'HTTP reply')
            self.assertEqual(request('chat-send', data)[1], final)
            code, reset = request('chat-reset', {'profile': 'test', 'conversation_id': initial['conversation_id']})
            self.assertEqual(code, 200)
            self.assertNotEqual(reset['conversation_id'], initial['conversation_id'])
            self.assertEqual(request('chat-state', {'profile': 'test'})[1], reset)
            self.assertEqual(request('chat-send', data)[1], final)  # replay remains scoped to the old Treat
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)


if __name__ == '__main__':
    unittest.main()
