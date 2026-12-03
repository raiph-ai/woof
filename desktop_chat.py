"""Persistent Woof conversations, separate from messaging-platform sessions."""
import base64
import binascii
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

PROFILE = re.compile(r'[a-z0-9][a-z0-9_-]{0,63}')
IDENT = re.compile(r'[A-Za-z0-9_.:-]{1,160}')
FAILURE = 'Hermes did not return a completed reply. Check this Treat in Hermes before retrying: the turn may still be running or waiting for approval. Do not repeat actions until its outcome is known.'


def identifier(value, name):
    if not isinstance(value, str) or not IDENT.fullmatch(value):
        raise ValueError('Invalid ' + name)
    return value


class DesktopChat:
    def __init__(self, bridge):
        self.bridge = bridge
        self.lock = threading.RLock()
        self.closed = False
        self.processes = set()
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix='woof-chat')
        home = bridge.home.absolute()
        self.root = home.parent.parent if home.parent.name == 'profiles' else home
        self.homes = {'default': self.root}
        profiles = self.root / 'profiles'
        if profiles.is_dir() and not profiles.is_symlink():
            for path in sorted(profiles.iterdir()):
                if (PROFILE.fullmatch(path.name) and path.name != 'default' and path.is_dir()
                        and not path.is_symlink() and path.resolve().parent == profiles.resolve()):
                    self.homes[path.name] = path
        # This bridge's explicitly selected home is valid even in a new installation.
        if bridge.profile not in self.homes:
            raise ValueError('Bridge profile is not an existing local Hermes profile')
        with bridge.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS desktop_conversations
                (profile TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, session_id TEXT,
                 status TEXT NOT NULL DEFAULT 'idle', last_error TEXT, owner_pid INTEGER);
                CREATE TABLE IF NOT EXISTS desktop_messages
                (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                 profile TEXT NOT NULL, conversation_id TEXT NOT NULL,
                 role TEXT NOT NULL, content TEXT NOT NULL, status TEXT NOT NULL,
                 request_id TEXT);
                CREATE UNIQUE INDEX IF NOT EXISTS desktop_request_ids
                ON desktop_messages(profile,conversation_id,request_id) WHERE role='user';''')
            for profile in self.homes:
                db.execute('INSERT OR IGNORE INTO desktop_conversations(profile,conversation_id) VALUES (?,?)',
                           (profile, secrets.token_hex(16)))
            db.executescript('''CREATE TABLE IF NOT EXISTS desktop_treats
                (id TEXT PRIMARY KEY, profile TEXT NOT NULL, title TEXT NOT NULL,
                 session_id TEXT, status TEXT NOT NULL DEFAULT 'idle', last_error TEXT,
                 owner_pid INTEGER, updated_at REAL NOT NULL, resumable INTEGER NOT NULL DEFAULT 1,
                 create_request_id TEXT, UNIQUE(profile,create_request_id));
                CREATE TABLE IF NOT EXISTS desktop_profile_metadata
                (profile TEXT PRIMARY KEY, avatar TEXT NOT NULL);''')
            # Import once. Later opens change only the legacy table's current pointer.
            for row in db.execute('SELECT * FROM desktop_conversations').fetchall():
                db.execute('INSERT OR IGNORE INTO desktop_treats '
                           '(id,profile,title,session_id,status,last_error,owner_pid,updated_at) '
                           'VALUES (?,?,?, ?,?,?,?,?)',
                           (row['conversation_id'], row['profile'], 'Treat', row['session_id'],
                            row['status'], row['last_error'], row['owner_pid'], time.time()))
            archived = db.execute('SELECT DISTINCT profile,conversation_id FROM desktop_messages').fetchall()
            for row in archived:
                db.execute('INSERT OR IGNORE INTO desktop_treats '
                           '(id,profile,title,status,last_error,updated_at,resumable) VALUES (?,?,?,?,?,?,0)',
                           (row['conversation_id'], row['profile'], 'Recovered Treat', 'error',
                            'This recovered Treat has no saved Hermes session and cannot be resumed. Its transcript is preserved; create a new Treat to continue.', time.time()))
            interrupted = db.execute("SELECT id,owner_pid FROM desktop_treats WHERE status IN ('queued','running')").fetchall()
            for row in interrupted:
                if self._alive(row['owner_pid']):
                    continue
                db.execute("UPDATE desktop_treats SET status='error',last_error=? WHERE id=?",
                           (FAILURE, row['id']))
                db.execute("UPDATE desktop_messages SET status='error' WHERE conversation_id=? AND status IN ('queued','running')",
                           (row['id'],))
            # A transcript is never silently continued in an empty Hermes session.
            db.execute("UPDATE desktop_treats SET resumable=0,status='error',last_error=? "
                       "WHERE session_id IS NULL AND status='idle' AND EXISTS "
                       '(SELECT 1 FROM desktop_messages m WHERE m.profile=desktop_treats.profile AND m.conversation_id=desktop_treats.id)',
                       ('This Treat has no saved Hermes session and cannot be resumed. Create a new Treat; its transcript is preserved.',))

    def profiles(self):
        with self.bridge.connect() as db:
            saved = {r['profile']: json.loads(r['avatar']) for r in
                     db.execute('SELECT profile,avatar FROM desktop_profile_metadata')}
        return {'profiles': [{'id': p, 'label': p, 'avatar': saved.get(p, self._initials(p))}
                             for p in self.homes], 'default_profile': self.bridge.profile}

    @staticmethod
    def _initials(profile):
        return {'kind': 'initials', 'value': profile[:2].upper()}

    def profile_save(self, data):
        profile = self._profile(data)
        avatar = data.get('avatar')
        if not isinstance(avatar, dict) or set(avatar) != {'kind', 'value'}:
            raise ValueError('Invalid avatar')
        kind, value = avatar['kind'], avatar['value']
        if not isinstance(value, str):
            raise ValueError('Invalid avatar value')
        if kind == 'initials':
            avatar = self._initials(profile)
        elif kind == 'builtin' and value == 'wolf':
            pass
        elif kind == 'photo':
            prefix = 'data:image/jpeg;base64,'
            if len(value) > 50000 or not value.isascii() or not value.startswith(prefix):
                raise ValueError('Avatar must be an inline JPEG, at most 50000 ASCII characters')
            try:
                raw = base64.b64decode(value[len(prefix):], validate=True)
            except (ValueError, binascii.Error):
                raise ValueError('Invalid avatar JPEG encoding') from None
            if len(raw) > 36000 or not raw.startswith(b'\xff\xd8\xff') or not raw.endswith(b'\xff\xd9'):
                raise ValueError('Invalid avatar JPEG')
        else:
            raise ValueError('Invalid avatar kind or builtin')
        with self.lock, self.bridge.connect() as db:
            db.execute('INSERT OR REPLACE INTO desktop_profile_metadata(profile,avatar) VALUES (?,?)',
                       (profile, json.dumps(avatar)))
        return {'profile': profile, 'avatar': avatar}

    @staticmethod
    def _alive(pid):
        if not pid:
            return False
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    def _profile(self, data):
        profile = data.get('profile')
        if not isinstance(profile, str) or not PROFILE.fullmatch(profile) or profile not in self.homes:
            raise ValueError('Unknown Hermes profile')
        path = self.homes[profile]
        if path.is_symlink() or not path.is_dir() or (profile != 'default' and
                (path.parent.is_symlink() or path.resolve().parent != (self.root / 'profiles').resolve())):
            raise ValueError('Hermes profile is no longer available')
        return profile

    def _current(self, db, profile, data):
        conversation = data.get('conversation_id')
        if 'conversation_id' not in data:
            conversation = db.execute('SELECT conversation_id FROM desktop_conversations WHERE profile=?',
                                      (profile,)).fetchone()['conversation_id']
        identifier(conversation, 'conversation_id')
        row = db.execute('SELECT *,id AS conversation_id FROM desktop_treats WHERE profile=? AND id=?',
                         (profile, conversation)).fetchone()
        if row is None:
            raise ValueError('Unknown Treat for this profile')
        return row

    def _state(self, db, profile, conversation=None):
        row = self._current(db, profile, {} if conversation is None else {'conversation_id': conversation})
        messages = db.execute('SELECT id,role,content,status,request_id FROM desktop_messages '
                              'WHERE profile=? AND conversation_id=? ORDER BY seq',
                              (profile, row['conversation_id'])).fetchall()
        return {'profile': profile, 'conversation_id': row['conversation_id'], 'title': row['title'],
                'messages': [{k: m[k] for k in m.keys() if m[k] is not None} for m in messages],
                'busy': row['status'] in ('queued', 'running'), 'status': row['status'],
                'last_error': row['last_error'], 'resumable': bool(row['resumable'])}

    def state(self, data):
        profile = self._profile(data)
        with self.lock, self.bridge.connect() as db:
            row = self._current(db, profile, data)
            return self._state(db, profile, row['id'])

    def treats(self, data):
        profile = self._profile(data)
        with self.lock, self.bridge.connect() as db:
            current = db.execute('SELECT conversation_id FROM desktop_conversations WHERE profile=?',
                                 (profile,)).fetchone()[0]
            rows = db.execute('SELECT id,title,status,updated_at FROM desktop_treats WHERE profile=? '
                              'ORDER BY updated_at DESC,id', (profile,)).fetchall()
            return {'profile': profile, 'treats': [dict(r) for r in rows], 'current_conversation_id': current}

    def _create(self, db, profile, title, request=None):
        conversation = secrets.token_hex(16)
        db.execute('INSERT INTO desktop_treats(id,profile,title,updated_at,create_request_id) VALUES (?,?,?,?,?)',
                   (conversation, profile, title, time.time(), request))
        db.execute('UPDATE desktop_conversations SET conversation_id=? WHERE profile=?', (conversation, profile))
        return self._state(db, profile, conversation)

    def treat_create(self, data):
        profile = self._profile(data)
        request = identifier(data.get('request_id'), 'request_id')
        title = data.get('title')
        if not isinstance(title, str) or not title.strip() or len(title) > 120 or any(ord(c) < 32 for c in title):
            raise ValueError('title must be nonempty text, at most 120 characters, without control characters')
        with self.lock, self.bridge.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT id,title FROM desktop_treats WHERE profile=? AND create_request_id=?',
                                  (profile, request)).fetchone()
            if previous:
                if previous['title'] != title:
                    raise ValueError('request_id was already used for another Treat')
                return self._state(db, profile, previous['id'])
            return self._create(db, profile, title, request)

    def treat_open(self, data):
        profile = self._profile(data)
        identifier(data.get('conversation_id'), 'conversation_id')
        with self.lock, self.bridge.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = self._current(db, profile, data)
            db.execute('UPDATE desktop_conversations SET conversation_id=? WHERE profile=?', (row['id'], profile))
            return self._state(db, profile, row['id'])

    def send(self, data):
        profile = self._profile(data)
        request = identifier(data.get('request_id'), 'request_id')
        message = data.get('message')
        if not isinstance(message, str) or not message.strip() or len(message) > 16000 or '\x00' in message:
            raise ValueError('message must be nonempty text, at most 16000 characters')
        with self.lock, self.bridge.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = self._current(db, profile, data)
            previous = db.execute("SELECT content FROM desktop_messages WHERE profile=? AND conversation_id=? AND request_id=? AND role='user'",
                                  (profile, row['conversation_id'], request)).fetchone()
            if previous:
                if previous['content'] != message:
                    raise ValueError('request_id was already used for another message')
                return self._state(db, profile, row['id'])
            if self.closed:
                raise ValueError('Chat is shutting down')
            if db.execute("SELECT 1 FROM desktop_treats WHERE profile=? AND status IN ('queued','running')", (profile,)).fetchone():
                raise ValueError('This profile is busy; wait for its reply')
            if row['status'] == 'error' or not row['resumable']:
                raise ValueError('Previous turn was interrupted or failed; start a new conversation')
            count, size = db.execute('SELECT count(*),coalesce(sum(length(content)),0) FROM desktop_messages WHERE profile=? AND conversation_id=?', (profile, row['conversation_id'])).fetchone()
            if count >= 400 or size + len(message) > 1000000:
                raise ValueError('Conversation is full; start a new conversation')
            mid = secrets.token_hex(16)
            db.execute("INSERT INTO desktop_messages(id,profile,conversation_id,role,content,status,request_id) VALUES (?,?,?,'user',?,'queued',?)",
                       (mid, profile, row['conversation_id'], message, request))
            db.execute("UPDATE desktop_treats SET status='queued',last_error=NULL,owner_pid=?,updated_at=? WHERE id=?", (os.getpid(), time.time(), row['id']))
            # Commit admission before a worker or a polling request can observe it.
            db.commit()
            try:
                self.pool.submit(self._run, profile, row['conversation_id'], mid, message, row['session_id'])
            except Exception:
                db.execute("UPDATE desktop_treats SET status='error',last_error=?,owner_pid=NULL,updated_at=? WHERE id=?", (FAILURE, time.time(), row['id']))
                db.execute("UPDATE desktop_messages SET status='error' WHERE id=?", (mid,))
            return self._state(db, profile, row['id'])

    def reset(self, data):
        profile = self._profile(data)
        with self.lock, self.bridge.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = self._current(db, profile, data)
            if row['status'] in ('queued', 'running'):
                raise ValueError('Wait for the reply before starting a new conversation')
            current = db.execute('SELECT conversation_id FROM desktop_conversations WHERE profile=?', (profile,)).fetchone()[0]
            if row['id'] != current:
                raise ValueError('Conversation changed; reload before resetting')
            # Legacy reset is a new Treat, not deletion of history or resume metadata.
            return self._create(db, profile, 'Treat')

    def execute(self, profile, message, session_id):
        home = self.homes[profile]
        # Do not inherit another agent's session, prompt, credentials, or approval overrides.
        allowed = {'PATH', 'HOME', 'USER', 'LOGNAME', 'SHELL', 'LANG', 'LC_ALL', 'SYSTEMROOT',
                   'WINDIR', 'COMSPEC', 'PATHEXT', 'SSL_CERT_FILE', 'SSL_CERT_DIR',
                   'REQUESTS_CA_BUNDLE', 'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY'}
        env = {k: v for k, v in os.environ.items() if k in allowed or k.startswith('LC_')}
        scratch = home / 'cache' / 'scratch'
        scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
        env.update(HERMES_HOME=str(home), HERMES_PROFILE=profile,
                   TMPDIR=str(scratch), TMP=str(scratch), TEMP=str(scratch))
        args = [str(self.bridge.hermes), '--profile', profile, 'chat', '-Q', '--oneshot',
                '--query-file', '-', '--format', 'stream-json', '--source', 'cli',
                '--in', str(home), '--max-turns', '12']
        if session_id:
            args += ['--resume', session_id]
        # A profile-local cwd prevents Woof's repository instructions leaking into the prompt.
        with tempfile.TemporaryFile(dir=scratch) as output, tempfile.TemporaryFile(dir=scratch) as errors:
            with self.lock:
                if self.closed:
                    raise RuntimeError('closed')
                process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=output, stderr=errors,
                                           cwd=home, env=env, text=True, start_new_session=os.name != 'nt')
                self.processes.add(process)
            try:
                try:
                    deadline = time.monotonic() + 180
                    pending = message
                    while True:
                        try:
                            process.communicate(pending, timeout=.25)
                            break
                        except subprocess.TimeoutExpired:
                            pending = None
                            if time.monotonic() >= deadline or any(
                                    os.fstat(stream.fileno()).st_size > 8 * 1024 * 1024
                                    for stream in (output, errors)):
                                raise
                except subprocess.TimeoutExpired:
                    # Gateway-backed CLI termination detaches; it does not cancel the owner's turn.
                    self._kill(process)
                    process.wait(timeout=5)
                    raise RuntimeError('timeout') from None
                output.seek(0)
                raw = output.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise RuntimeError('output exceeded limit')
                result = None
                for line in raw.decode('utf-8').splitlines():
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict) and event.get('type') == 'result':
                        result = event
                if process.returncode or not result or result.get('exit_code') or result.get('error'):
                    raise RuntimeError('failed')
                sid = identifier(result.get('session_id'), 'Hermes session id')
                # Compression may legitimately rotate the session ID; only trust the CLI result.
                answer = result.get('text')
                if not isinstance(answer, str) or not answer.strip() or len(answer) > 64000:
                    raise RuntimeError('invalid response')
                return answer, sid
            finally:
                with self.lock:
                    self.processes.discard(process)

    @staticmethod
    def _kill(process):
        try:
            if os.name != 'nt':
                os.killpg(process.pid, signal.SIGKILL)
            else:
                subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                process.kill()
        except (OSError, subprocess.TimeoutExpired):
            pass

    def _run(self, profile, conversation, mid, message, session_id):
        try:
            with self.lock, self.bridge.connect() as db:
                db.execute("UPDATE desktop_treats SET status='running',updated_at=? WHERE profile=? AND id=?", (time.time(), profile, conversation))
                db.execute("UPDATE desktop_messages SET status='running' WHERE id=?", (mid,))
            self._profile({'profile': profile})
            answer, sid = self.execute(profile, message, session_id)
            with self.lock, self.bridge.connect() as db:
                db.execute("UPDATE desktop_messages SET status='done' WHERE id=?", (mid,))
                db.execute("INSERT INTO desktop_messages(id,profile,conversation_id,role,content,status) VALUES (?,?,?,'assistant',?,'done')",
                           (secrets.token_hex(16), profile, conversation, answer))
                db.execute("UPDATE desktop_treats SET session_id=?,status='idle',last_error=NULL,owner_pid=NULL,updated_at=? WHERE profile=? AND id=?", (sid, time.time(), profile, conversation))
        except Exception:
            # Never expose raw stderr, tool inputs, provider errors, or environment secrets.
            with self.lock, self.bridge.connect() as db:
                db.execute("UPDATE desktop_messages SET status='error' WHERE id=?", (mid,))
                db.execute("UPDATE desktop_treats SET status='error',last_error=?,owner_pid=NULL,updated_at=? WHERE profile=? AND id=?", (FAILURE, time.time(), profile, conversation))

    def close(self):
        with self.lock:
            self.closed = True
            for process in list(self.processes):
                self._kill(process)
        self.pool.shutdown(wait=True)
