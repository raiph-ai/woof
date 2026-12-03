/* Barks never infers plan limits from a model name or local token counts. */
(() => {
  const el = id => document.getElementById(id);
  const node = (tag, text, cls) => { const n = document.createElement(tag); if (text !== undefined) n.textContent = text; if (cls) n.className = cls; return n; };
  let generation = 0, readRevision = 0, timer, snapshot = null, signature = '', refreshing = false, visible = true, active = false, pendingRevision = null, pollDeadline = 0, coalesced = false;
  const statuses = new Set(['available', 'unavailable', 'stale', 'not_configured']);
  const text = value => typeof value === 'string' ? value : '';
  function feedback(message, error = false) { el('barks-status').textContent = message; el('barks-status').dataset.error = String(error); }
  function controls() { el('barks-refresh').disabled = !window.nudgeConnected || refreshing || !!snapshot?.refreshing; el('barks-refresh').textContent = refreshing || snapshot?.refreshing ? 'Checking…' : 'Refresh ↻'; }
  function timestamp(value) { const date = new Date(value); return typeof value === 'string' && Number.isFinite(date.getTime()) ? date : null; }
  function dateLabel(value) { const date = timestamp(value); return date ? new Intl.DateTimeFormat(undefined, {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'}).format(date) : 'Not reported'; }
  function validate(data) {
    if (!data || typeof data.refreshing !== 'boolean' || !Number.isSafeInteger(data.revision) || data.revision < 0 || !Array.isArray(data.accounts) || data.accounts.length > 100) throw Error('The bridge returned invalid Barks data.');
    const ids = new Set();
    for (const account of data.accounts) {
      if (!account || typeof account.id !== 'string' || ids.has(account.id) || !statuses.has(account.status) || !Array.isArray(account.windows) || !Array.isArray(account.metrics) || !Array.isArray(account.profiles) || !Array.isArray(account.models)) throw Error('The bridge returned an invalid provider account.');
      ids.add(account.id);
    }
    return data;
  }
  function quota(window) {
    const used = window?.used_percent, left = window?.remaining_percent;
    return typeof used === 'number' && Number.isFinite(used) && used >= 0 && used <= 100 && typeof left === 'number' && Number.isFinite(left) && left >= 0 && left <= 100 && Math.abs(used + left - 100) <= .11 ? {used, left} : null;
  }
  const percent = value => new Intl.NumberFormat(undefined, {maximumFractionDigits: 1}).format(value);
  function windowCard(window, stale) {
    const card = node('div', undefined, 'barks-window');
    const label = text(window?.label) || 'Provider window', values = quota(window);
    card.append(node('h4', label));
    const ring = node('div', undefined, 'barks-donut'); ring.setAttribute('role', values ? 'img' : 'group');
    const center = node('div', undefined, 'barks-donut-center');
    if (values) {
      ring.style.setProperty('--quota-left', values.left + '%'); ring.dataset.known = 'true';
      ring.dataset.low = String(values.left <= 10);
      ring.setAttribute('aria-label', label + ': ' + percent(values.left) + ' percent remaining, ' + percent(values.used) + ' percent used' + (stale ? '. Stale snapshot.' : '. Provider-reported.'));
      center.append(node('strong', percent(values.left) + '%', 'barks-percent'), node('span', 'remaining'));
    } else {
      ring.dataset.known = 'false'; ring.setAttribute('aria-label', label + ': limit percentage not available.');
      center.append(node('strong', '—', 'barks-percent'), node('span', 'not available'));
    }
    ring.append(center); card.append(ring);
    card.append(node('p', values ? percent(values.used) + '% used' : 'No reliable quota percentage', 'barks-used'));
    const reset = node('p', window?.resets_at ? 'Resets ' + dateLabel(window.resets_at) : 'Reset time not reported', 'barks-reset');
    if (timestamp(window?.resets_at)) reset.title = window.resets_at;
    card.append(reset);
    if (window?.source) card.append(node('p', 'Source: ' + text(window.source), 'barks-window-source'));
    return card;
  }
  function metricValue(metric) {
    if (typeof metric?.value !== 'number' || !Number.isFinite(metric.value)) return null;
    if (String(metric.unit).toUpperCase() === 'USD') return new Intl.NumberFormat(undefined, {style: 'currency', currency: 'USD', currencyDisplay: 'code', minimumFractionDigits: 2, maximumFractionDigits: 4}).format(metric.value);
    return new Intl.NumberFormat(undefined, {maximumFractionDigits: 2}).format(metric.value) + (metric.unit ? ' ' + text(metric.unit) : '');
  }
  function accountCard(account) {
    const card = node('article', undefined, 'barks-account'); card.dataset.account = account.id; card.dataset.status = account.status;
    const heading = node('div', undefined, 'barks-account-heading'), words = node('div');
    words.append(node('span', text(account.provider) || 'Provider', 'barks-provider'), node('h3', text(account.label) || 'Connected account'));
    const badge = {available: 'Reported', stale: 'Stale', unavailable: 'Unavailable', not_configured: 'Not connected'}[account.status];
    heading.append(words, node('span', badge, 'barks-badge')); card.append(heading);
    const profiles = account.profiles.filter(p => typeof p === 'string');
    if (profiles.length) { const p = node('p', profiles.slice(0, 4).join(' · ') + (profiles.length > 4 ? ' · +' + (profiles.length - 4) + ' profiles' : ''), 'barks-profiles'); p.title = profiles.join(', '); card.append(p); }
    const models = account.models.filter(m => typeof m === 'string');
    if (models.length) card.append(node('p', models.join(' · '), 'barks-models'));
    if (account.status === 'stale') card.append(node('p', 'Last known data—not a current balance.', 'barks-stale-note'));
    if (account.reason) card.append(node('p', text(account.reason), 'barks-reason'));
    const windows = account.windows.slice(0, 12);
    if (windows.length) { const grid = node('div', undefined, 'barks-windows'); grid.append(...windows.map(w => windowCard(w, account.status === 'stale'))); card.append(grid); }
    else card.append(node('p', 'No account-limit percentage is available. Hourly, daily and monthly quotas are not assumed.', 'barks-no-quota'));
    if (account.windows.length > windows.length) card.append(node('p', 'Showing ' + windows.length + ' of ' + account.windows.length + ' provider windows.', 'barks-no-quota'));
    const metrics = node('div', undefined, 'barks-metrics');
    for (const metric of account.metrics.slice(0, 30)) {
      const value = metricValue(metric); if (value === null) continue;
      const row = node('div', undefined, 'barks-metric'), label = node('div');
      label.append(node('span', text(metric.label) || 'Reported usage'));
      if (metric.period) label.append(node('small', text(metric.period)));
      row.append(label, node('strong', value)); metrics.append(row);
      if (metric.source) metrics.append(node('p', 'Source: ' + text(metric.source), 'barks-metric-source'));
    }
    if (metrics.children.length) card.append(metrics);
    const source = node('p', 'Source: ' + (text(account.source) || 'Not available'), 'barks-source');
    source.append(node('span', account.checked_at ? 'Checked ' + dateLabel(account.checked_at) : 'Not checked yet')); card.append(source);
    return card;
  }
  function render(data) {
    snapshot = validate(data);
    const next = JSON.stringify([data.accounts, data.accounts.length ? null : data.refreshing]);
    if (next !== signature) {
      const list = el('barks-accounts'), oldTop = el('barks-workspace').scrollTop;
      if (data.accounts.length) list.replaceChildren(...data.accounts.map(accountCard));
      else { const empty = node('div', undefined, 'barks-empty'); empty.append(node('span', '◌', 'barks-empty-mark'), node('h3', data.refreshing ? 'Checking your providers…' : 'No provider data yet.'), node('p', data.refreshing ? 'This queries usage endpoints, not your models.' : 'Refresh to discover the model accounts configured on your Hermes host.')); list.replaceChildren(empty); }
      el('barks-workspace').scrollTop = oldTop; signature = next;
    }
    el('barks-updated').textContent = data.checked_at ? 'Checked ' + dateLabel(data.checked_at) : 'No completed check yet'; el('barks-updated').title = text(data.checked_at);
    controls();
  }
  function report() {
    if (snapshot?.refreshing || refreshing) feedback('Checking provider-reported usage…');
    else if (pendingRevision !== null) feedback('Refresh was not confirmed yet. Showing the last read snapshot.', true);
    else if (coalesced) feedback('Showing the cached check. Provider refresh is limited to once per minute; stale data remains marked.');
    else if (snapshot?.accounts.some(a => a.status === 'stale')) feedback('Some providers could not be refreshed. Stale data is marked.');
    else if (snapshot?.accounts.length) feedback('Reported data only. Unavailable limits stay unavailable.');
    else feedback('No connected-provider metrics were returned.');
  }
  function schedule() {
    clearTimeout(timer);
    if (!active || !visible || !window.nudgeConnected) return;
    if (snapshot?.refreshing || pendingRevision !== null) {
      if (Date.now() >= pollDeadline) { feedback('The provider check has not completed yet. Reopen Barks to check again.', true); return; }
      timer = setTimeout(() => read(), 1000);
    } else timer = setTimeout(refresh, 61000);
  }
  async function read() {
    if (!active || !visible || !window.nudgeConnected) return null;
    const owner = generation, request = ++readRevision;
    try {
      const result = validate(await api('barks')); if (owner !== generation || request !== readRevision || !active || !visible) return null;
      render(result);
      if (pendingRevision !== null && !result.refreshing && result.revision > pendingRevision) pendingRevision = null;
      else if (pendingRevision !== null && !result.refreshing && result.revision === pendingRevision && timestamp(result.next_refresh_at)?.getTime() > Date.now()) { pendingRevision = null; coalesced = true; }
      report(); schedule(); return result;
    } catch (error) { if (owner === generation) { feedback('Barks unavailable. Update the bridge if needed. ' + error.message, true); controls(); } return null; }
  }
  async function refresh() {
    if (!active || !visible || !window.nudgeConnected || refreshing || snapshot?.refreshing) return;
    const owner = generation; pendingRevision = snapshot?.revision ?? 0; pollDeadline = Date.now() + 90000; coalesced = false;
    refreshing = true; ++readRevision; clearTimeout(timer); controls(); feedback('Requesting a provider usage check…');
    try {
      await api('barks-refresh', {});
      if (owner !== generation || !active || !visible) return;
      // A POST acknowledgement is not proof of a completed provider refresh.
      await read();
    } catch (error) { if (owner === generation) { feedback('Usage refresh could not be confirmed. ' + error.message, true); pendingRevision = null; } }
    finally { if (owner === generation) { refreshing = false; controls(); if (!el('barks-status').dataset.error || el('barks-status').dataset.error === 'false') report(); schedule(); } }
  }
  async function activate() {
    active = !el('barks-workspace').hidden;
    if (!active || !visible) { ++generation; clearTimeout(timer); refreshing = false; return; }
    if (!window.nudgeConnected) { controls(); feedback('Connect to your Hermes bridge in Settings.'); return; }
    ++generation; clearTimeout(timer); pendingRevision = null; refreshing = false; coalesced = false; pollDeadline = Date.now() + 90000;
    feedback('Reading provider usage…'); controls();
    const result = await read();
    if (!result) return;
    const date = timestamp(result.checked_at);
    if (!result.refreshing && (!date || Date.now() - date.getTime() > 60000)) await refresh();
  }
  el('barks-refresh').addEventListener('click', refresh);
  window.addEventListener('woof-workspace-changed', activate);
  window.addEventListener('woof-connection-changed', () => {
    ++generation; ++readRevision; clearTimeout(timer); snapshot = null; signature = ''; refreshing = false; pendingRevision = null; coalesced = false;
    el('barks-accounts').replaceChildren(); el('barks-updated').textContent = ''; controls(); feedback('Connect to your Hermes bridge in Settings.'); if (window.nudgeConnected) activate();
  });
  window.nudge?.onVisibility?.(value => { visible = value; if (value) activate(); else { ++generation; clearTimeout(timer); refreshing = false; } });
  if (!window.nudge) document.addEventListener('visibilitychange', () => { visible = !document.hidden; if (visible) activate(); else { ++generation; clearTimeout(timer); refreshing = false; } });
  window.nudgeReady.then(activate);
})();
