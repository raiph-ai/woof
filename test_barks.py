"""Hermetic provider response and bridge tests; fixture credentials are not live."""
import base64
import http.client
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error

import barks

CHECKED = '2026-12-02T12:00:00Z'


def jwt(account='fixture-account', subject='fixture-subject', nonce='one'):
    payload = {'sub': subject, 'nonce': nonce,
               'https://api.openai.com/auth': {'chatgpt_account_id': account,
                                             'chatgpt_data_residency': 'us'}}
    return 'fixture.' + base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip('=') + '.fixture'


class ParserTests(unittest.TestCase):
    def test_codex_native_duration_not_position(self):
        windows, metrics = barks.parse_codex({'rate_limit': {
            'primary_window': {'used_percent': 31, 'limit_window_seconds': 604800, 'reset_after_seconds': 60},
            'secondary_window': {'used_percent': 7, 'limit_window_seconds': 18000, 'reset_at': 1796212860}}}, CHECKED)
        self.assertEqual(windows[0]['label'], 'Account · 7-day window')
        self.assertEqual(windows[1]['label'], 'Account · 5-hour window')
        self.assertEqual(windows[0]['remaining_percent'], 69)
        self.assertEqual(windows[0]['resets_at'], '2026-12-02T12:01:00Z')
        self.assertEqual(metrics, [])

    def test_codex_missing_duration_not_hourly(self):
        windows, _ = barks.parse_codex({'rate_limit': {'primary_window': {'used_percent': 0}}}, CHECKED)
        self.assertIsNone(windows[0]['duration_seconds'])
        self.assertEqual(windows[0]['label'], 'Account · Primary window')
        self.assertEqual(windows[0]['remaining_percent'], 100)

    def test_codex_missing_percent_never_zero(self):
        windows, _ = barks.parse_codex({'rate_limit': {'primary_window': {'used_percent': 4},
            'secondary_window': {'limit_window_seconds': 604800}}}, CHECKED)
        self.assertIsNone(windows[1]['remaining_percent'])
        self.assertIsNone(windows[1]['used_percent'])
        for value in (None, True, '42', float('nan'), -1, 101):
            with self.subTest(value=value), self.assertRaises(ValueError):
                barks.parse_codex({'rate_limit': {'primary_window': {'used_percent': value}}}, CHECKED)

    def test_codex_additional_model_scope_and_credits_not_dollars(self):
        windows, metrics = barks.parse_codex({'additional_rate_limits': [{'limit_name': 'private-account-name',
            'rate_limit': {'primary_window': {'used_percent': 80, 'limit_window_seconds': 18000}}}],
            'credits': {'has_credits': True, 'balance': 12}}, CHECKED)
        self.assertIn('Additional model quota', windows[0]['label'])
        self.assertNotIn('private-account-name', json.dumps(windows))
        self.assertEqual(metrics[0]['unit'], 'credits')

    def test_openrouter_native_key_cap_not_lifetime_usage(self):
        windows, metrics = barks.parse_openrouter({'data': {'limit': 100, 'limit_remaining': 70,
            'limit_reset': 'monthly', 'usage': 500, 'usage_daily': 0, 'usage_weekly': 12,
            'usage_monthly': 30, 'rate_limit': {'requests': 99, 'interval': '1m'}}}, CHECKED)
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0]['used_percent'], 30)
        self.assertIsNone(windows[0]['duration_seconds'])
        self.assertTrue(any(m['value'] == 0 and m['period'] == 'current UTC day' for m in metrics))
        self.assertFalse(any('balance' == m['label'] for m in metrics))

    def test_missing_remaining_does_not_manufacture_cap(self):
        for data in ({'usage': 20, 'limit': 100}, {'usage': 20, 'limit': None, 'limit_remaining': None}):
            windows, metrics = barks.parse_openrouter({'data': data}, CHECKED)
            self.assertEqual(windows, [])
            self.assertTrue(metrics)

    def test_budget_resets_and_provider_free_limit(self):
        windows, _ = barks.parse_openrouter({'data': {'effective_budget': {'limit_usd': 50,
            'remaining_usd': 25, 'reset_interval': 'monthly', 'resets_at': CHECKED},
            'free_model_daily_requests': {'used': 2, 'limit': 8}}}, CHECKED)
        self.assertEqual(windows[0]['remaining_percent'], 50)
        self.assertEqual(windows[0]['resets_at'], CHECKED)
        self.assertEqual(windows[1]['duration_seconds'], 86400)
        self.assertEqual(windows[1]['used_percent'], 25)

    def test_malformed(self):
        for parser in (barks.parse_codex, barks.parse_openrouter):
            for payload in ([], None, {}, {'error': 'fixture-private-token'}):
                with self.subTest(parser=parser, payload=payload), self.assertRaises(ValueError):
                    parser(payload, CHECKED)


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.root = Path(self.tmp.name)
        self.homes = {}
        self.instances = []

    def tearDown(self):
        for instance in self.instances:
            instance.close()
        self.tmp.cleanup()

    def profile(self, name, provider='openai-codex', token=None, pool=None, base=None):
        home = self.root / 'profiles' / name
        home.mkdir(parents=True)
        config = f'model:\n  provider: {provider}\n  default: fixture/model\n'
        if base:
            config += f'  base_url: {base}\n'
        (home / 'config.yaml').write_text(config)
        auth = {'providers': {}, 'credential_pool': pool or {}}
        if token:
            auth['providers'][provider] = {'tokens': {'access_token': token}}
        (home / 'auth.json').write_text(json.dumps(auth))
        self.homes[name] = home
        return home

    def service(self, fetcher=None):
        instance = barks.Barks(self.homes, self.root, fetcher)
        self.instances.append(instance)
        return instance

    def wait(self, instance):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            state = instance.state()
            if not state['refreshing']:
                return state
            time.sleep(.005)
        self.fail('refresh did not complete')

    def fixture_fetch(self, provider, token):
        return {'checked_at': CHECKED, 'windows': [], 'metrics': [barks.metric('Spend', 2, 'USD', 'all time', 'fixture')]}

    def test_get_no_reads_no_network_and_refresh_dedup(self):
        self.profile('a', token=jwt())
        started, release = threading.Event(), threading.Event()
        calls = []
        def fetch(provider, token):
            calls.append(provider)
            started.set()
            release.wait(2)
            return self.fixture_fetch(provider, token)
        service = self.service(fetch)
        with patch('barks.read_text', side_effect=AssertionError('GET must not read disk')):
            self.assertEqual(service.state(), {'refreshing': False, 'revision': 0, 'checked_at': None, 'accounts': []})
        self.assertTrue(service.refresh()['refreshing'])
        self.assertTrue(started.wait(1))
        for _ in range(15):
            self.assertTrue(service.refresh()['refreshing'])
        release.set()
        state = self.wait(service)
        self.assertEqual(state['revision'], 1)
        self.assertEqual(calls, ['openai-codex'])
        self.assertEqual(service.refresh()['revision'], 1)
        self.assertEqual(service.state(), state)

    def test_root_pool_fallback_shared_principal_and_no_secret_payload(self):
        first, rotated = jwt(), jwt(nonce='rotated')
        self.profile('a')
        self.profile('b', token=rotated)
        (self.root / 'auth.json').write_text(json.dumps({'credential_pool': {'openai-codex': [
            {'priority': 1, 'access_token': 'fixture-unused-token'}, {'priority': 0, 'access_token': first}]}}))
        calls = []
        service = self.service(lambda p, t: (calls.append(p), self.fixture_fetch(p, t))[1])
        service.refresh()
        state = self.wait(service)
        self.assertEqual(len(state['accounts']), 1)
        self.assertEqual(state['accounts'][0]['profiles'], ['a', 'b'])
        self.assertEqual(calls, ['openai-codex'])
        serialized = json.dumps(state)
        for secret in (first, rotated, 'fixture-account', 'fixture-subject', 'fixture-unused-token'):
            self.assertNotIn(secret, serialized)
        self.assertRegex(state['accounts'][0]['id'], r'^[0-9a-f]{24}$')

    def test_openrouter_env_profile_scoped_and_only_configured_primary(self):
        home = self.profile('a', 'openrouter', pool={'openrouter': [
            {'priority': 0, 'source': 'env:OPENROUTER_API_KEY'},
            {'priority': 1, 'access_token': 'unused-fixture-token'}],
            'openai-codex': [{'access_token': 'unused-codex-fixture'}]})
        (home / '.env').write_text('OPENROUTER_API_KEY="owning-profile-fixture"\n')
        calls = []
        def fetch(provider, token):
            calls.append((provider, token))
            return self.fixture_fetch(provider, token)
        with patch.dict(os.environ, {'OPENROUTER_API_KEY': 'wrong-launch-profile-fixture'}):
            service = self.service(fetch)
            service.refresh()
            state = self.wait(service)
        self.assertEqual(calls, [('openrouter', 'owning-profile-fixture')])
        self.assertEqual(len(state['accounts']), 1)

    def test_custom_origin_no_credential_forwarding(self):
        self.profile('a', token=jwt(), base='https://not-provider.invalid/backend-api/codex')
        service = self.service(lambda *args: self.fail('custom route must not be queried'))
        service.refresh()
        account = self.wait(service)['accounts'][0]
        self.assertEqual(account['status'], 'unavailable')
        self.assertIn('Custom provider route', account['reason'])

    def test_unsupported_admin_metrics_no_network(self):
        self.profile('a', 'openai', token='fixture-api-key')
        service = self.service(lambda *args: self.fail('API admin credentials not inferred'))
        service.refresh()
        account = self.wait(service)['accounts'][0]
        self.assertEqual(account['status'], 'unavailable')
        self.assertEqual(account['metrics'], [])
        self.assertIn('admin', account['reason'])

    def test_config_complex_yaml_honest_not_configured(self):
        home = self.profile('a')
        (home / 'config.yaml').write_text('model: {provider: openrouter}\n')
        service = self.service(lambda *args: self.fail('unsupported config must not be queried'))
        service.refresh()
        self.assertEqual(self.wait(service)['accounts'][0]['status'], 'not_configured')

    def test_401_stale_cache_revision_and_redaction(self):
        self.profile('a', token=jwt())
        service = self.service(self.fixture_fetch)
        service.refresh()
        first = self.wait(service)
        def fail(*args):
            raise urllib.error.HTTPError('https://fixture.invalid/private', 401, 'fixture-secret', {}, io.BytesIO(b'fixture-secret'))
        service.fetcher = fail
        service.last_refresh = float('-inf')
        service.refresh()
        second = self.wait(service)
        self.assertEqual(second['revision'], 2)
        account = second['accounts'][0]
        self.assertEqual(account['status'], 'stale')
        self.assertEqual(account['checked_at'], first['accounts'][0]['checked_at'])
        self.assertEqual(account['metrics'], first['accounts'][0]['metrics'])
        self.assertIn('401', account['reason'])
        self.assertNotIn('fixture-secret', json.dumps(second))
        service.success_times[account['id']] = time.monotonic() - 301
        service.snapshot['accounts'][0]['status'] = 'available'
        self.assertEqual(service.state()['accounts'][0]['status'], 'stale')

    def test_deadline_bounded_stuck_query_and_late_result_dropped(self):
        self.profile('a', token=jwt())
        release = threading.Event()
        service = self.service(lambda p, t: (release.wait(2), self.fixture_fetch(p, t))[1])
        with patch('barks.ROUND_SECONDS', .1):
            service.refresh()
            state = self.wait(service)
        self.assertEqual(state['accounts'][0]['status'], 'unavailable')
        self.assertIn('deadline', state['accounts'][0]['reason'])
        release.set()
        time.sleep(.02)
        self.assertEqual(service.state(), state)

    def test_three_network_workers_max_and_close_does_not_publish(self):
        for index in range(5):
            self.profile('p' + str(index), token=jwt(account='fixture-account-' + str(index)))
        entered, release = threading.Event(), threading.Event()
        calls = []
        lock = threading.Lock()
        def fetch(provider, token):
            with lock:
                calls.append(provider)
                if len(calls) == 3:
                    entered.set()
            release.wait(2)
            return self.fixture_fetch(provider, token)
        service = self.service(fetch)
        service.refresh()
        self.assertTrue(entered.wait(1))
        time.sleep(.02)
        self.assertEqual(len(calls), 3)
        service.close()
        release.set()
        time.sleep(.05)
        self.assertFalse(service.state()['refreshing'])
        self.assertEqual(service.state()['revision'], 0)
        self.assertEqual(len(calls), 3)

    def test_changed_profile_symlink_is_not_read(self):
        home = self.profile('a', token=jwt())
        other = self.root / 'outside'
        home.rename(other)
        home.symlink_to(other, target_is_directory=True)
        service = self.service(lambda *args: self.fail('changed symlink must not be read'))
        service.refresh()
        self.assertEqual(self.wait(service)['accounts'][0]['status'], 'not_configured')

    def test_no_auth_config_writes(self):
        self.profile('a', token=jwt())
        files = list(self.root.rglob('*'))
        before = {str(p): p.read_bytes() for p in files if p.is_file()}
        service = self.service(self.fixture_fetch)
        service.refresh()
        self.wait(service)
        after = {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.assertEqual(before, after)


class NetworkTests(unittest.TestCase):
    def test_fixed_https_url_no_proxy_redirect_and_no_extra_requests(self):
        class Response(io.BytesIO):
            def read1(self, size=-1):
                return self.read(size)
        response = Response(json.dumps({'data': {'usage': 3, 'label': 'fixture-private-key',
                                                'organization_id': 'fixture-private-org'}}).encode())
        calls = []
        class Opener:
            def open(self, request, timeout):
                calls.append((request, timeout))
                return response
        def build(*handlers):
            self.assertEqual(handlers[0].proxies, {})
            self.assertIsInstance(handlers[1], barks.NoRedirect)
            return Opener()
        with patch('barks.urllib.request.build_opener', side_effect=build):
            value = barks.fetch_usage('openrouter', 'fixture-secret')
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0].full_url, 'https://openrouter.ai/api/v1/key')
        self.assertEqual(calls[0][0].method, 'GET')
        self.assertEqual(calls[0][1], 5)
        self.assertNotIn('fixture-private', json.dumps(value))
        self.assertNotIn('fixture-secret', json.dumps(value))
        self.assertIsNone(barks.NoRedirect().redirect_request(None, None, 302, '', {}, 'https://evil.invalid'))

    def test_oversized_response_rejected(self):
        class Response(io.BytesIO):
            def read1(self, size=-1):
                return self.read(size)
        class Opener:
            def open(self, *args, **kwargs):
                return Response(b'x' * (barks.MAX_RESPONSE + 1))
        with patch('barks.urllib.request.build_opener', return_value=Opener()), self.assertRaises(ValueError):
            barks.fetch_usage('openrouter', 'fixture-token')

    def test_malformed_and_401_never_retried(self):
        for body in (b'not json', b'{"data":null}'):
            class Response(io.BytesIO):
                def read1(self, size=-1):
                    return self.read(size)
            opener = unittest.mock.Mock()
            opener.open.return_value = Response(body)
            with patch('barks.urllib.request.build_opener', return_value=opener), self.assertRaises(ValueError):
                barks.fetch_usage('openrouter', 'fixture-token')
            self.assertEqual(opener.open.call_count, 1)
        opener = unittest.mock.Mock()
        opener.open.side_effect = urllib.error.HTTPError('https://fixture.invalid', 401, 'fixture-token', {}, None)
        with patch('barks.urllib.request.build_opener', return_value=opener), self.assertRaises(urllib.error.HTTPError):
            barks.fetch_usage('openrouter', 'fixture-token')
        self.assertEqual(opener.open.call_count, 1)
        opener.open.side_effect.close()


class BridgeTests(unittest.TestCase):
    def test_authenticated_get_post_and_origin_guards(self):
        from backend import Companion, Server
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as temp:
            home = Path(temp)
            app = Companion(home, profile='default')
            server = Server(app, 0)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            def request(method='GET', auth=True, origin=None):
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                headers = {'Authorization': 'Bearer ' + app.token} if auth else {}
                if origin:
                    headers['Origin'] = origin
                path = '/api/barks-refresh' if method == 'POST' else '/api/barks'
                if method == 'POST':
                    headers['Content-Type'] = 'application/json'
                connection.request(method, path, body='{}' if method == 'POST' else None, headers=headers)
                response = connection.getresponse()
                result = response.status, json.loads(response.read())
                connection.close()
                return result
            try:
                self.assertEqual(request(auth=False)[0], 401)
                self.assertEqual(request('POST', auth=False)[0], 401)
                self.assertEqual(request('POST', origin='https://evil.invalid')[0], 403)
                self.assertEqual(request()[1]['revision'], 0)
                self.assertEqual(request('POST')[0], 200)
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    status, state = request()
                    if state['revision'] == 1:
                        break
                    time.sleep(.01)
                self.assertEqual(status, 200)
                self.assertEqual(state['revision'], 1)
                self.assertFalse(state['refreshing'])
            finally:
                server.shutdown()
                server.server_close()
                app.close()


if __name__ == '__main__':
    unittest.main()
