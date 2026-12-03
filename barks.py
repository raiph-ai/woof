"""Read-only provider usage for Barks; no runtime imports, inference or auth repair.

Wire references (reviewed alongside installed agent/account_usage.py):
https://openrouter.ai/docs/api/reference/limits
https://github.com/openai/codex/tree/main/codex-rs/backend-client
Codex's first-party client uses GET /backend-api/wham/usage; this is not
an OpenAI platform/admin usage API. Only configured primary routes are read.
GET is an in-memory snapshot. POST starts a coalesced refresh (60s floor).
"""
import base64
import copy
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
from pathlib import Path
import queue
import re
import secrets
import threading
import time
import urllib.error
import urllib.request

URLS = {'openai-codex': 'https://chatgpt.com/backend-api/wham/usage',
        'openrouter': 'https://openrouter.ai/api/v1/key'}
BASES = {'openai-codex': {'https://chatgpt.com/backend-api/codex', 'https://chatgpt.com/backend-api'},
         'openrouter': {'https://openrouter.ai/api/v1'}}
SOURCES = {'openai-codex': 'Provider account quota · Codex usage API',
           'openrouter': 'Provider API key usage · OpenRouter key API'}
MAX_FILE = 2 * 1024 * 1024
MAX_RESPONSE = 256 * 1024
STALE_SECONDS = 300
REFRESH_SECONDS = 60
ROUND_SECONDS = 25


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def iso(value=None):
    try:
        if value is None:
            dt = datetime.now(timezone.utc)
        elif number(value):
            dt = datetime.fromtimestamp(value, timezone.utc)
        elif isinstance(value, str):
            dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                return None
        else:
            return None
        return dt.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    except (ValueError, OverflowError, OSError):
        return None


def window(label, duration, used, reset, source):
    used = float(used) if number(used) and 0 <= used <= 100 else None
    return {'label': label, 'duration_seconds': duration, 'used_percent': used,
            'remaining_percent': None if used is None else 100 - used,
            'resets_at': reset, 'source': source}


def metric(label, value, unit, period, source):
    return {'label': label, 'value': value, 'unit': unit, 'period': period, 'source': source}


def parse_codex(payload, checked_at):
    if not isinstance(payload, dict):
        raise ValueError('Malformed provider response')
    source = SOURCES['openai-codex']
    windows = []
    # Position is not duration: a weekly-only response can use primary_window.
    limits = [('Account', payload.get('rate_limit')),
              ('Code review', payload.get('code_review_rate_limit'))]
    extras = payload.get('additional_rate_limits')
    if isinstance(extras, list):
        for index, extra in enumerate(extras[:16]):
            if isinstance(extra, dict):
                # Do not reflect arbitrary upstream names/account identifiers.
                limits.append(('Additional model quota ' + str(index + 1), extra.get('rate_limit')))
    for scope, limits_data in limits:
        if not isinstance(limits_data, dict):
            continue
        for key in ('primary_window', 'secondary_window'):
            data = limits_data.get(key)
            if not isinstance(data, dict):
                continue
            seconds = data.get('limit_window_seconds')
            seconds = seconds if number(seconds) and seconds > 0 else None
            label = key.replace('_', ' ').capitalize()
            if seconds is not None:
                if seconds % 86400 == 0:
                    label = f'{seconds / 86400:g}-day window'
                elif seconds % 3600 == 0:
                    label = f'{seconds / 3600:g}-hour window'
                else:
                    label = f'{seconds:g}-second window'
            reset = iso(data['reset_at']) if data.get('reset_at') is not None else None
            if reset is None and number(data.get('reset_after_seconds')) and data['reset_after_seconds'] >= 0:
                reset = iso(datetime.fromisoformat(checked_at.replace('Z', '+00:00')).timestamp()
                            + data['reset_after_seconds'])
            windows.append(window(scope + ' · ' + label, seconds, data.get('used_percent'), reset, source))
    metrics = []
    credits = payload.get('credits')
    if isinstance(credits, dict) and credits.get('has_credits') is True and number(credits.get('balance')):
        # Codex credits are provider credits, not assumed USD.
        metrics.append(metric('Additional credits balance', credits['balance'], 'credits', 'current', source))
    if not any(w['used_percent'] is not None for w in windows) and not metrics:
        raise ValueError('No usable usage metrics in provider response')
    return windows, metrics


def parse_openrouter(payload, checked_at):
    data = payload.get('data') if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise ValueError('Malformed provider response')
    source = SOURCES['openrouter']
    windows, metrics = [], []
    for key, period in [('usage', 'all time'), ('usage_daily', 'current UTC day'),
                        ('usage_weekly', 'current UTC week'), ('usage_monthly', 'current UTC month'),
                        ('byok_usage', 'BYOK all time'), ('byok_usage_daily', 'BYOK current UTC day'),
                        ('byok_usage_weekly', 'BYOK current UTC week'), ('byok_usage_monthly', 'BYOK current UTC month')]:
        value = data.get(key)
        if number(value) and value >= 0:
            metrics.append(metric('API key spend' if not key.startswith('byok') else 'External BYOK spend',
                                  value, 'USD', period, source))
    limit, remaining = data.get('limit'), data.get('limit_remaining')
    period = data.get('limit_reset')
    period = period if period in ('daily', 'weekly', 'monthly') else 'non-resetting / unspecified'
    if number(limit) and limit >= 0:
        metrics.append(metric('API key spending limit', limit, 'USD', period, source))
    if number(remaining):
        metrics.append(metric('API key limit remaining (not account balance)', remaining, 'USD', period, source))
    if number(limit) and limit > 0 and number(remaining) and 0 <= remaining <= limit:
        windows.append(window('API key spending cap · ' + period, None,
                              (limit - remaining) / limit * 100, None, source))
    budget = data.get('effective_budget')
    if isinstance(budget, dict):
        limit, remaining = budget.get('limit_usd'), budget.get('remaining_usd')
        interval = budget.get('reset_interval')
        interval = interval if interval in ('daily', 'weekly', 'monthly') else 'non-resetting / unspecified'
        if number(limit) and limit > 0 and number(remaining) and 0 <= remaining <= limit:
            windows.append(window('Effective spending budget · ' + interval, None,
                                  (limit - remaining) / limit * 100,
                                  iso(budget['resets_at']) if budget.get('resets_at') else None, source))
    free = data.get('free_model_daily_requests')
    if isinstance(free, dict):
        used, limit = free.get('used'), free.get('limit')
        if number(used) and used >= 0:
            metrics.append(metric('Free-model requests', used, 'requests', 'current UTC day', source))
        if number(limit) and limit > 0 and number(used) and 0 <= used <= limit:
            windows.append(window('Free-model requests · daily', 86400, used / limit * 100, None, source))
    # Deprecated rate_limit, spend without a limit, and missing remaining never become a donut.
    if not windows and not metrics:
        raise ValueError('No usable usage metrics in provider response')
    return windows, metrics


def read_text(path):
    with Path(path).open('rb') as handle:
        raw = handle.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise ValueError('Local settings file too large')
    return raw.decode('utf-8')


def read_auth(home):
    try:
        data = json.loads(read_text(Path(home) / 'auth.json'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def scalar(text):
    text = text.strip()
    if text.startswith('"'):
        value = json.loads(text)
        if not isinstance(value, str):
            raise ValueError('Unsupported model setting')
        return value
    if text.startswith("'"):
        if not text.endswith("'"):
            raise ValueError('Unsupported model setting')
        return text[1:-1].replace("''", "'")
    text = re.split(r'\s+#', text, maxsplit=1)[0].strip()
    if text in ('null', '~', ''):
        return ''
    if text.startswith(('{', '[', '&', '*', '|', '>')) or '${' in text:
        raise ValueError('Unsupported model setting')
    return text


def model_settings(home):
    """Read only the scalar model mapping, without loading plugins or YAML constructors.

    shortcut: complex YAML/aliases are reported unsupported; use a reviewed standalone
    YAML reader if Hermes starts emitting non-scalar model settings.
    """
    text = read_text(Path(home) / 'config.yaml')
    active, result = False, {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        if not line.startswith(' '):
            if active:
                break
            if line.rstrip() == 'model:':
                active = True
            elif line.startswith('model:'):
                raise ValueError('Unsupported model mapping')
            continue
        if active:
            match = re.fullmatch(r'  (provider|default|base_url|api_key):\s*(.*)', line)
            if match:
                result[match[1]] = scalar(match[2])
    return result


def read_env(home):
    result = {}
    try:
        for line in read_text(Path(home) / '.env').splitlines():
            match = re.fullmatch(r'(?:export\s+)?(OPENROUTER_API_KEY|HERMES_CODEX_BASE_URL)\s*=\s*(.*)', line.strip())
            if match:
                result[match[1]] = scalar(match[2])
    except (OSError, ValueError, UnicodeError):
        pass
    return result


def claims(token):
    try:
        part = token.split('.')[1]
        data = json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))
        return data if isinstance(data, dict) else {}
    except (ValueError, IndexError, UnicodeError):
        return {}


def codex_headers(token):
    auth = claims(token).get('https://api.openai.com/auth')
    if not isinstance(auth, dict):
        return {}
    result = {}
    for header, value in [('ChatGPT-Account-ID', auth.get('chatgpt_account_id')),
                          ('x-openai-internal-codex-residency', auth.get('chatgpt_data_residency')
                           or auth.get('chatgpt_compute_residency'))]:
        if isinstance(value, str) and value and len(value) < 512 and all(32 <= ord(c) < 127 for c in value):
            result[header] = value
    return result


def credential(provider, home, root, settings):
    """Select the primary configured route, never enumerate unrelated/unused pool keys."""
    env = read_env(home)
    base = env.get('HERMES_CODEX_BASE_URL') if provider == 'openai-codex' else None
    base = base or settings.get('base_url')
    if base and base.rstrip('/') not in BASES.get(provider, set()):
        return '', 'Custom provider route: account usage is not queried at another origin.'
    if provider not in URLS:
        return '', 'No supported read-only account usage API for this configured provider; admin metrics are not requested.'
    stores = [read_auth(home)]
    if Path(home) != Path(root):
        stores.append(read_auth(root))
    for store in stores:
        pool = store.get('credential_pool', {})
        entries = pool.get(provider, []) if isinstance(pool, dict) else []
        entries = [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
        entries.sort(key=lambda e: e.get('priority') if number(e.get('priority')) else 999)
        for entry in entries:
            if entry.get('last_status') in ('dead', 'invalid', 'disabled'):
                continue
            entry_base = entry.get('base_url')
            if entry_base and (not isinstance(entry_base, str) or entry_base.rstrip('/') not in BASES[provider]):
                continue
            token = entry.get('access_token')
            if entry.get('source') == 'env:OPENROUTER_API_KEY':
                # The owning profile's .env only, not launch-profile ambient secrets.
                token = env.get('OPENROUTER_API_KEY')
            if isinstance(token, str) and token.strip():
                return token.strip(), None
        providers = store.get('providers', {})
        state = providers.get(provider, {}) if isinstance(providers, dict) else {}
        tokens = state.get('tokens', {}) if isinstance(state, dict) else {}
        token = tokens.get('access_token') if isinstance(tokens, dict) else None
        if isinstance(token, str) and token.strip():
            return token.strip(), None
        if provider == 'openrouter':
            token = settings.get('api_key') or env.get('OPENROUTER_API_KEY')
            if isinstance(token, str) and token.strip():
                return token.strip(), None
            # API keys are profile-scoped; only Codex OAuth has native root grant fallback.
            break
    return '', 'No readable credential for the configured provider. Barks never refreshes or repairs authentication.'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_usage(provider, token):
    # Exact fixed HTTPS URLs, no config URL forwarding, redirects, environment proxy or retries.
    url = URLS[provider]
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/json',
               'User-Agent': 'Woof-Barks/1.0', 'Accept-Encoding': 'identity'}
    if provider == 'openai-codex':
        headers.update(codex_headers(token))
        headers['originator'] = 'hermes-agent'
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request(url, headers=headers, method='GET')
    deadline = time.monotonic() + 10
    with opener.open(request, timeout=5) as response:
        raw = bytearray()
        while len(raw) <= MAX_RESPONSE:
            if time.monotonic() > deadline:
                raise TimeoutError('Provider request timed out')
            chunk = response.read1(min(16384, MAX_RESPONSE + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
        if len(raw) > MAX_RESPONSE:
            raise ValueError('Provider response too large')
        payload = json.loads(raw)
    checked = iso()
    windows, metrics = (parse_codex if provider == 'openai-codex' else parse_openrouter)(payload, checked)
    return {'windows': windows, 'metrics': metrics, 'checked_at': checked}


def failure_reason(exc):
    if isinstance(exc, urllib.error.HTTPError):
        exc.close()
        return f'Provider usage request failed (HTTP {exc.code}); credentials were not refreshed.'
    if isinstance(exc, ValueError):
        return 'Provider returned malformed, oversized or unsupported usage data.'
    return 'Provider usage request timed out or could not be reached.'


class Barks:
    def __init__(self, homes, root, fetcher=None):
        self.homes = dict(homes)
        self.root = Path(root)
        self.fetcher = fetcher or fetch_usage
        self.lock = threading.RLock()
        self.slots = threading.BoundedSemaphore(3)
        self.salt = secrets.token_bytes(32)
        self.ids = {}
        self.closed = False
        self.last_refresh = float('-inf')
        self.next_refresh_at = None
        self.success_times = {}
        self.snapshot = {'refreshing': False, 'revision': 0, 'checked_at': None, 'accounts': []}

    def _key(self, provider, token, fallback):
        identity = token or fallback
        if provider == 'openai-codex' and token:
            data = claims(token)
            auth = data.get('https://api.openai.com/auth')
            if isinstance(auth, dict) and auth.get('chatgpt_account_id') and data.get('sub'):
                identity = str(auth['chatgpt_account_id']) + ':' + str(data['sub'])
        # Private salted identity is not an outward ID; outward IDs are unrelated random values.
        return hmac.new(self.salt, (provider + ':' + identity).encode(), hashlib.sha256).digest()

    def _discover(self):
        groups = {}
        for profile, home in sorted(self.homes.items())[:64]:
            try:
                home = Path(home)
                if home != self.root and (home.is_symlink() or home.parent.is_symlink()
                        or not home.is_dir() or home.resolve().parent != (self.root / 'profiles').resolve()):
                    raise ValueError('Profile is no longer available')
                settings = model_settings(home)
                provider = settings.get('provider', '')
                model = settings.get('default', '')
                if not provider:
                    provider = 'not_configured'
                token, reason = credential(provider, home, self.root, settings)
            except (OSError, ValueError, UnicodeError):
                provider, model, token = 'not_configured', '', ''
                reason = 'Model configuration is missing or uses an unsupported settings format.'
            # Only canonical provider identifiers and model names leave the reader.
            if not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,100}', provider):
                provider, token, reason = 'custom', '', 'Unsupported configured provider.'
            model = model if re.fullmatch(r'[a-zA-Z0-9_./:@+-]{1,200}', model) else ''
            key = self._key(provider, token, provider if not token else profile)
            if key not in groups:
                ident = self.ids.setdefault(key, secrets.token_hex(12))
                groups[key] = ({'id': ident, 'label': {'openai-codex': 'ChatGPT / Codex',
                                                    'openrouter': 'OpenRouter'}.get(provider, provider),
                                'provider': provider, 'profiles': [], 'models': [],
                                'status': 'not_configured' if provider == 'not_configured' else 'unavailable',
                                'source': SOURCES.get(provider, 'Provider account usage unavailable'),
                                'checked_at': None, 'reason': reason or 'Not checked yet.', 'windows': [], 'metrics': []}, token)
            account = groups[key][0]
            account['profiles'].append(profile)
            if model and model not in account['models']:
                account['models'].append(model)
        # Bound cache/opaque identity lifetime to this inventory.
        self.ids = {key: self.ids[key] for key in groups}
        return list(groups.values())

    def state(self):
        with self.lock:
            result = copy.deepcopy(self.snapshot)
            if self.next_refresh_at is not None:
                result['next_refresh_at'] = self.next_refresh_at
            now = time.monotonic()
            for account in result['accounts']:
                if account['status'] == 'available' and now - self.success_times.get(account['id'], 0) > STALE_SECONDS:
                    account['status'] = 'stale'
                    account['reason'] = 'Cached provider usage is over five minutes old; refresh to check current usage.'
            return result

    def refresh(self, data=None):
        with self.lock:
            if self.closed or self.snapshot['refreshing'] or time.monotonic() - self.last_refresh < REFRESH_SECONDS:
                return self.state()
            self.snapshot['refreshing'] = True
            self.last_refresh = time.monotonic()
            self.next_refresh_at = iso(time.time() + REFRESH_SECONDS)
            threading.Thread(target=self._refresh, name='woof-barks', daemon=True).start()
            return self.state()

    def _refresh(self):
        accounts = []
        try:
            pending = self._discover()
            inventory = list(pending)
            results = queue.Queue()
            active = 0
            deadline = time.monotonic() + ROUND_SECONDS
            with self.lock:
                previous = {a['id']: a for a in self.snapshot['accounts']}
            def run(account, token):
                try:
                    value = self.fetcher(account['provider'], token)
                    results.put((account, value, None))
                except Exception as exc:
                    results.put((account, None, failure_reason(exc)))
                finally:
                    self.slots.release()
            while (pending or active) and time.monotonic() < deadline and not self.closed:
                while pending and self.slots.acquire(blocking=False):
                    account, token = pending.pop(0)
                    if not token:
                        self.slots.release()
                        accounts.append(account)
                        continue
                    active += 1
                    threading.Thread(target=run, args=(account, token), name='woof-barks-provider', daemon=True).start()
                try:
                    account, value, reason = results.get(timeout=min(.1, max(.001, deadline - time.monotonic())))
                except queue.Empty:
                    continue
                active -= 1
                if value is not None:
                    account.update(value, status='available', reason=None)
                    with self.lock:
                        self.success_times[account['id']] = time.monotonic()
                else:
                    self._failed(account, previous, reason)
                accounts.append(account)
            completed = {a['id'] for a in accounts}
            for account, token in inventory:
                if account['id'] in completed:
                    continue
                self._failed(account, previous, 'Usage refresh deadline exceeded; current usage is unknown.')
                accounts.append(account)
        except Exception:
            # Do not reflect local config contents or exception text into UI/logs.
            with self.lock:
                accounts = copy.deepcopy(self.snapshot['accounts'])
            for account in accounts:
                account['status'] = 'stale' if account['checked_at'] else 'unavailable'
                account['reason'] = 'Could not read the configured provider inventory.'
        finally:
            with self.lock:
                if not self.closed:
                    self.snapshot = {'refreshing': False, 'revision': self.snapshot['revision'] + 1,
                                     'checked_at': iso(), 'accounts': sorted(accounts, key=lambda a: (a['provider'], a['profiles']))}
                    ids = {a['id'] for a in accounts}
                    self.success_times = {k: v for k, v in self.success_times.items() if k in ids}

    def _failed(self, account, previous, reason):
        old = previous.get(account['id'])
        if old and old['checked_at'] and (old['windows'] or old['metrics']):
            account.update(windows=copy.deepcopy(old['windows']), metrics=copy.deepcopy(old['metrics']),
                           checked_at=old['checked_at'], status='stale')
        account['reason'] = reason

    def close(self):
        with self.lock:
            self.closed = True
            self.snapshot['refreshing'] = False
