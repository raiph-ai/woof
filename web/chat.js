(() => {
  const el = id => document.getElementById(id);
  const presetChoices = new Map();
  const make = (tag, text, cls) => { const n = document.createElement(tag); if (text !== undefined) n.textContent = text; if (cls) n.className = cls; return n; };
  let epoch = 0, revision = 0, profile = '', conversation = '', state = null, profiles = [], stage = 'home', server = '', pending = null, signature = '';
  let timer, active = true, sending = false, opening = false, creating = false, photoBusy = false, photoRevision = 0, photoChoice = null, loading = false, defaultTreat = '';
  const stored = (key, fallback = '') => { try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; } };
  const store = (key, value) => localStorage.setItem(key, value);
  const draftKey = () => 'woof-chat-draft:' + server + '|' + profile + '|' + conversation;
  const createKey = () => 'woof-treat-create:' + server + '|' + profile;
  const selectedProfile = () => profiles.find(p => p.id === profile);
  function feedback(text, error = false) { el('chat-status').textContent = text; el('chat-status').parentElement.dataset.error = String(error); el('chat-retry').hidden = !error; }
  function saveDraft() { if (profile && conversation) store(draftKey(), JSON.stringify({draft: el('chat-input').value, pending})); }
  function keepDraft() { try { saveDraft(); return true; } catch { feedback('Cannot save this draft on the desktop. Keep this panel open until it is sent.', true); return false; } }
  function restoreDraft() {
    let saved = {}; try { saved = JSON.parse(stored(draftKey(), '{}')); } catch {}
    const legacy = 'woof-chat-draft:' + server + '|' + profile;
    if (!stored(draftKey()) && conversation === defaultTreat) {
      try { const old = JSON.parse(stored(legacy, '{}')); if (!old.pending || old.pending.conversation_id === conversation) { saved = old; store(draftKey(), JSON.stringify(old)); localStorage.removeItem(legacy); } } catch {}
    }
    el('chat-input').value = typeof saved.draft === 'string' ? saved.draft.slice(0, 8000) : '';
    pending = saved.pending?.profile === profile && saved.pending?.conversation_id === conversation && typeof saved.pending?.request_id === 'string' ? saved.pending : null;
  }
  function controls() {
    const ready = !!state && window.nudgeConnected && stage === 'conversation';
    el('chat-input').disabled = !ready || sending || state.resumable === false;
    el('chat-send').disabled = !ready || sending || state.busy || state.status === 'error' || state.resumable === false || !el('chat-input').value.trim();
    el('chat-new').disabled = !profile || creating || opening || !window.nudgeConnected;
    el('chat-photo').disabled = !profile || photoBusy;
    for (const button of el('chat-roster').querySelectorAll('button')) button.disabled = opening;
    el('treat-save').disabled = creating;
    el('profile-photo-save').disabled = photoBusy || !photoChoice;
  }
  function showStage(next) {
    stage = next; el('chat-home').hidden = next !== 'home'; el('chat-profile-pane').hidden = next !== 'treats'; el('chat-conversation').hidden = next !== 'conversation'; controls();
  }
  function cancelDialogs() { for (const id of ['treat-create', 'profile-photo-dialog']) if (el(id).open) el(id).close(); }
  function home() {
    if (!keepDraft()) return;
    // Roster navigation must not invalidate the initial profile-discovery request.
    if (!loading) ++epoch;
    ++revision; clearTimeout(timer); cancelDialogs();
    profile = ''; conversation = ''; pending = null; state = null; opening = false; sending = false; signature = '';
    el('chat-input').value = ''; el('chat-messages').replaceChildren(); showStage('home');
    if (profiles.length) feedback('Choose a profile to explore its Treats.');
  }
  window.showWoofWorkspace = view => {
    if (!['chat', 'tools', 'barks'].includes(view)) view = 'chat';
    const chat = view === 'chat';
    for (const name of ['chat', 'tools', 'barks']) { el(name + '-workspace').hidden = view !== name; el('view-' + name).setAttribute('aria-pressed', String(view === name)); }
    try { store('woof-workspace', view); } catch {}
    if (!chat) clearTimeout(timer);
    if (chat) home();
    window.dispatchEvent(new CustomEvent('woof-workspace-changed', {detail: {view}}));
  };
  el('view-chat').addEventListener('click', () => window.showWoofWorkspace('chat'));
  el('view-tools').addEventListener('click', () => window.showWoofWorkspace('tools'));
  el('view-barks').addEventListener('click', () => window.showWoofWorkspace('barks'));
  window.showWoofWorkspace(stored('woof-workspace', 'chat'));
  function safeAvatar(avatar) {
    if (avatar?.kind === 'builtin' && avatar.value === 'wolf') return avatar;
    if (avatar?.kind === 'photo' && typeof avatar.value === 'string' && avatar.value.length <= 50000 && /^data:image\/jpeg;base64,[A-Za-z0-9+/]+={0,2}$/.test(avatar.value)) return avatar;
    return {kind: 'initials', value: ''};
  }
  function avatarNode(item, override) {
    const avatar = safeAvatar(override || item?.avatar), n = make('span', undefined, 'profile-avatar');
    if (avatar.kind === 'photo' || avatar.kind === 'builtin') { const img = make('img'); img.src = avatar.kind === 'photo' ? avatar.value : 'mascot.svg'; img.alt = ''; n.append(img); }
    else n.textContent = (item?.label || item?.id || '?').slice(0, 2).toUpperCase();
    return n;
  }
  function paintProfiles() {
    el('chat-roster').replaceChildren(...profiles.map(item => {
      const button = make('button', undefined, 'profile-seat'); button.dataset.profile = item.id;
      button.append(avatarNode(item), make('span', item.label, 'profile-seat-name')); button.setAttribute('aria-label', 'Open ' + item.label);
      button.addEventListener('click', () => chooseProfile(item.id)); return button;
    }));
    if (profile) {
      el('chat-profile-name').textContent = selectedProfile()?.label || profile;
      el('chat-profile-avatar').replaceChildren(avatarNode(selectedProfile()));
      el('chat-agent-label').replaceChildren(avatarNode(selectedProfile()), make('span', selectedProfile()?.label || profile));
    }
    controls();
  }
  function validateProfiles(data) {
    if (!Array.isArray(data?.profiles) || !data.profiles.length || data.profiles.some(p => typeof p.id !== 'string' || typeof p.label !== 'string')) throw Error('No chat profiles are available on this bridge.');
    return data.profiles;
  }
  function validate(data, selected = profile, id = conversation) {
    if (!data || data.profile !== selected || typeof data.conversation_id !== 'string' || (id && data.conversation_id !== id) || !Array.isArray(data.messages) || typeof data.busy !== 'boolean') throw Error('The bridge returned a different or invalid Treat. Reconnect before sending.');
    return data;
  }
  function validateTreats(data, selected = profile) {
    if (data?.profile !== selected || !Array.isArray(data.treats) || data.treats.some(t => typeof t.id !== 'string' || typeof t.title !== 'string')) throw Error('This bridge does not support saved Treats. Update the bridge and reconnect.');
    return data;
  }
  function render(data) {
    validate(data); state = data;
    if (pending && data.messages.some(m => m.role === 'user' && m.request_id === pending.request_id && m.content === pending.message)) {
      if (el('chat-input').value.trim() === pending.message) el('chat-input').value = '';
      pending = null; saveDraft();
    }
    el('chat-treat-title').textContent = data.title || 'Treat';
    const next = JSON.stringify([conversation, data.messages]);
    if (signature !== next) {
      const log = el('chat-messages'), atEnd = log.scrollHeight - log.clientHeight - log.scrollTop < 60, oldTop = log.scrollTop;
      const changed = log.dataset.conversation !== conversation;
      if (data.messages.length) log.replaceChildren(...data.messages.filter(m => ['user', 'assistant'].includes(m.role)).map(m => {
        const article = make('article', undefined, 'chat-message'); article.dataset.role = m.role;
        const suffix = ['running', 'queued'].includes(m.status) ? ' · sent' : m.status === 'error' ? ' · failed' : '';
        article.append(make('div', (m.role === 'user' ? 'You' : selectedProfile()?.label || profile) + suffix, 'chat-message-label'), make('div', typeof m.content === 'string' ? m.content : '', 'chat-message-body')); return article;
      }));
      else { const empty = make('div', undefined, 'chat-empty'); empty.append(avatarNode(selectedProfile()), make('h2', 'A fresh Treat.'), make('p', 'Keep this conversation focused on ' + (data.title || 'one topic') + '. You can come back and continue anytime.')); log.replaceChildren(empty); }
      log.dataset.conversation = conversation; log.scrollTop = atEnd || changed ? log.scrollHeight : oldTop; signature = next;
    }
    feedback(data.last_error || (data.resumable === false ? 'Archived transcript · its original Hermes session is unavailable. Create a new Treat to continue.' : data.busy ? 'Working · you can browse other Treats or hide Woof.' : 'Ready · ' + profile + ' · Hermes'), !!data.last_error);
    controls();
  }
  function schedule() { clearTimeout(timer); if (active && window.nudgeConnected && profile && !el('chat-workspace').hidden) timer = setTimeout(refresh, state?.busy ? 1000 : 5000); }
  async function refresh() {
    clearTimeout(timer); if (!profile || !window.nudgeConnected || sending || opening || creating) return;
    const owner = epoch, selected = profile, id = conversation, read = ++revision;
    try {
      if (stage === 'treats') {
        const result = validateTreats(await api('chat-treats', {profile: selected}), selected);
        if (owner !== epoch || read !== revision) return;
        paintTreats(result);
      } else if (stage === 'conversation') {
        const result = validate(await api('chat-state', {profile: selected, conversation_id: id}), selected, id);
        if (owner !== epoch || read !== revision) return;
        render(result);
      }
    } catch (error) { if (owner === epoch && read === revision) { state = null; controls(); feedback(error.message, true); } }
    finally { if (owner === epoch) schedule(); }
  }
  function paintTreats(data) {
    defaultTreat = data.current_conversation_id;
    el('chat-treat-list').replaceChildren(...data.treats.map(treat => {
      const button = make('button', undefined, 'treat-row'); button.dataset.treat = treat.id;
      const words = make('span', undefined, 'treat-row-copy'); words.append(make('strong', treat.title));
      const label = treat.status === 'running' || treat.status === 'queued' ? 'Working…' : treat.resumable === false ? 'Archived transcript' : treat.status === 'error' ? 'Needs attention' : 'Open conversation';
      words.append(make('span', label)); button.append(make('span', '◌', 'treat-mark'), words, make('span', '→', 'treat-arrow'));
      button.addEventListener('click', () => openTreat(treat.id)); return button;
    }));
    if (!data.treats.length) el('chat-treat-list').append(make('p', 'No Treats yet. Start one for your next topic.', 'empty'));
    feedback('Choose a Treat to continue, or start a new topic.');
  }
  async function chooseProfile(id) {
    if (opening || !profiles.some(p => p.id === id)) return;
    if (!keepDraft()) return;
    ++epoch; ++revision; clearTimeout(timer); cancelDialogs(); profile = id; conversation = ''; state = null; pending = null; sending = false; signature = '';
    el('chat-input').value = ''; el('chat-messages').replaceChildren(); el('chat-treat-list').replaceChildren();
    paintProfiles(); showStage('treats'); feedback('Loading Treats…'); await refresh();
  }
  async function openTreat(id) {
    if (opening || !profile) return;
    if (!keepDraft()) return;
    const owner = ++epoch, selected = profile; ++revision; opening = true; clearTimeout(timer); state = null; controls(); feedback('Opening Treat…');
    try {
      await api('chat-treat-open', {profile: selected, conversation_id: id});
      const read = validate(await api('chat-state', {profile: selected, conversation_id: id}), selected, id);
      if (owner !== epoch) return;
      conversation = id; pending = null; signature = ''; restoreDraft(); showStage('conversation'); render(read); el('chat-input').focus();
    } catch (error) { if (owner === epoch) feedback(error.message, true); }
    finally { if (owner === epoch) { opening = false; controls(); schedule(); } }
  }
  el('chat-back-profiles').addEventListener('click', home);
  el('chat-back-treats').addEventListener('click', () => chooseProfile(profile));
  async function connect() {
    keepDraft(); const owner = ++epoch; ++revision; clearTimeout(timer); cancelDialogs();
    profile = ''; conversation = ''; profiles = []; state = null; pending = null; sending = false; opening = false; loading = true;
    el('chat-input').value = ''; el('chat-messages').replaceChildren(); el('chat-roster').replaceChildren(); showStage('home');
    if (!window.nudgeConnected) {
      try { for (const k of Object.keys(localStorage)) if (k.startsWith('woof-chat-draft:' + server + '|') || k.startsWith('woof-treat-create:' + server + '|')) localStorage.removeItem(k); } catch {}
      loading = false; feedback('Connect to your Hermes bridge in Settings.'); return;
    }
    feedback('Loading Hermes profiles…');
    try {
      const config = window.nudge?.getConnection ? await window.nudge.getConnection() : {serverUrl: location.origin}; if (owner !== epoch) return;
      server = config.serverUrl || location.origin;
      const result = await api('chat-profiles'); if (owner !== epoch) return;
      profiles = validateProfiles(result); paintProfiles(); feedback('Choose a profile to explore its Treats.');
    } catch (error) { if (owner === epoch) feedback('Chat unavailable. Update the companion bridge if needed. ' + error.message, true); }
    finally { if (owner === epoch) { loading = false; controls(); } }
  }
  el('chat-input').addEventListener('input', () => { keepDraft(); controls(); });
  el('chat-input').addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); if (!el('chat-send').disabled) el('chat-form').requestSubmit(); } });
  el('chat-form').addEventListener('submit', async event => {
    event.preventDefault(); if (el('chat-send').disabled || !state) return;
    const owner = epoch, selected = profile, id = conversation, message = el('chat-input').value.trim();
    if (pending && pending.message !== message) { feedback('A previous send is unconfirmed. Reconnect to check its receipt, or restore that message before retrying.', true); return; }
    pending ||= {profile: selected, conversation_id: id, message, request_id: crypto.randomUUID()};
    const request = pending;
    try { saveDraft(); } catch { feedback('Cannot save the send receipt. No message was submitted.', true); return; }
    ++revision; sending = true; controls(); feedback('Sending to ' + selected + '…');
    try {
      await api('chat-send', request);
      const read = validate(await api('chat-state', {profile: selected, conversation_id: id}), selected, id); if (owner !== epoch) return;
      if (!read.messages.some(m => m.role === 'user' && m.request_id === request.request_id && m.content === message)) throw Error('Message receipt was not confirmed. Check this Treat before retrying.');
      pending = null; el('chat-input').value = ''; saveDraft(); render(read); el('chat-messages').scrollTop = el('chat-messages').scrollHeight;
    } catch (error) { if (owner === epoch) feedback(error.message + ' Your draft has been kept.', true); }
    finally { if (owner === epoch) { sending = false; controls(); schedule(); el('chat-input').focus(); } }
  });
  el('chat-new').addEventListener('click', () => {
    if (el('chat-new').disabled) return;
    let request = {}; try { request = JSON.parse(stored(createKey(), '{}')); } catch {}
    el('treat-title').value = request.title || ''; el('treat-create-status').textContent = ''; el('treat-create').showModal(); el('treat-title').focus();
  });
  el('treat-cancel').addEventListener('click', () => el('treat-create').close());
  el('treat-create-form').addEventListener('submit', async event => {
    event.preventDefault(); if (creating || opening || !profile) return;
    const title = el('treat-title').value.trim(); if (!title) { el('treat-create-status').textContent = 'Enter a Treat name.'; return; }
    const owner = epoch, selected = profile, dialog = el('treat-create'), storageKey = createKey();
    let request; try { request = JSON.parse(stored(storageKey, 'null')); } catch {}
    if (request && request.title !== title) { el('treat-create-status').textContent = 'The previous creation is unconfirmed. Restore its name before retrying, then check the Treat list.'; return; }
    request ||= {profile: selected, title, request_id: crypto.randomUUID()};
    try { store(storageKey, JSON.stringify(request)); } catch { el('treat-create-status').textContent = 'Cannot save the creation receipt. Nothing was submitted.'; return; }
    creating = true; controls(); el('treat-create-status').textContent = 'Creating Treat…';
    try {
      const created = validate(await api('chat-treat-create', request), selected, '');
      const list = validateTreats(await api('chat-treats', {profile: selected}), selected);
      if (!list.treats.some(t => t.id === created.conversation_id && t.title === title)) throw Error('Treat creation was not confirmed. Check the list before retrying.');
      localStorage.removeItem(storageKey);
      if (owner !== epoch || !dialog.open) return;
      defaultTreat = created.conversation_id; dialog.close(); creating = false; await openTreat(created.conversation_id);
    } catch (error) { if (owner === epoch && dialog.open) el('treat-create-status').textContent = error.message; }
    finally { creating = false; controls(); if (owner === epoch && stage === 'treats') refresh(); }
  });
  function previewPhoto() {
    el('profile-photo-preview').replaceChildren(avatarNode(selectedProfile(), photoChoice));
    el('profile-photo-initials').setAttribute('aria-pressed', String(photoChoice?.kind === 'initials'));
    el('profile-photo-wolf').setAttribute('aria-pressed', String(photoChoice?.kind === 'builtin' && photoChoice.value === 'wolf')); controls();
    for (const [button, choice] of presetChoices) button.setAttribute('aria-pressed', String(photoChoice?.kind === 'photo' && photoChoice.value === choice.value));
  }
  el('chat-photo').addEventListener('click', () => {
    if (!profile || photoBusy) return; ++photoRevision; photoChoice = safeAvatar(selectedProfile()?.avatar);
    el('profile-photo-name').textContent = selectedProfile()?.label || profile; el('profile-photo-status').textContent = ''; el('profile-photo-file').value = ''; previewPhoto(); el('profile-photo-dialog').showModal();
  });
  el('profile-photo-close').addEventListener('click', () => el('profile-photo-dialog').close());
  el('profile-photo-dialog').addEventListener('close', () => { ++photoRevision; });
  function choosePhoto(choice) { if (photoBusy) return; ++photoRevision; photoChoice = choice; el('profile-photo-status').textContent = 'Preview only. Save to apply.'; previewPhoto(); }
  el('profile-photo-initials').addEventListener('click', () => choosePhoto({kind: 'initials', value: ''}));
  el('profile-photo-wolf').addEventListener('click', () => choosePhoto({kind: 'builtin', value: 'wolf'}));
  async function normalizePhoto(src) {
    const image = new Image(); image.src = src; await image.decode();
    if (!image.naturalWidth || !image.naturalHeight || image.naturalWidth * image.naturalHeight > 20000000) throw Error('This photo is too large to process. Use an image under 20 megapixels.');
    const canvas = document.createElement('canvas'); canvas.width = canvas.height = 192;
    const context = canvas.getContext('2d'); const side = Math.min(image.naturalWidth, image.naturalHeight);
    context.fillStyle = '#f4f6fa'; context.fillRect(0, 0, 192, 192); context.drawImage(image, (image.naturalWidth - side) / 2, (image.naturalHeight - side) / 2, side, side, 0, 0, 192, 192);
    const value = canvas.toDataURL('image/jpeg', .85); if (value.length > 48000) throw Error('Photo is too detailed. Choose a simpler or smaller image.');
    return {kind: 'photo', value};
  }
  el('profile-photo-file').addEventListener('change', async () => {
    const file = el('profile-photo-file').files[0]; if (!file || photoBusy) return;
    const photoOwner = ++photoRevision, owner = epoch;
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 8 * 1024 * 1024) { el('profile-photo-status').textContent = 'Choose a JPG, PNG or WebP photo up to 8 MB. SVG is not supported.'; return; }
    photoBusy = true; controls(); el('profile-photo-status').textContent = 'Preparing photo…';
    try {
      const src = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result); reader.onerror = () => reject(Error('Photo could not be read.')); reader.readAsDataURL(file); });
      const choice = await normalizePhoto(src);
      if (owner !== epoch || photoOwner !== photoRevision || !el('profile-photo-dialog').open) return;
      photoChoice = choice; previewPhoto(); el('profile-photo-status').textContent = 'Preview only. Save to apply.';
    } catch (error) { if (owner === epoch && photoOwner === photoRevision) el('profile-photo-status').textContent = error.message; }
    finally { photoBusy = false; controls(); }
  });
  for (const item of window.WOOF_PROFILE_PICTURES || []) {
    if (!/^[a-zA-Z0-9_-]+$/.test(item.id) || !/^avatars\/[a-zA-Z0-9_-]+\.(jpg|jpeg|png|webp)$/.test(item.src) || typeof item.label !== 'string') continue;
    const button = make('button'); button.type = 'button'; button.dataset.preset = item.id; button.setAttribute('aria-pressed', 'false');
    const img = make('img'); img.src = item.src; img.alt = ''; button.append(img, make('span', item.label));
    button.addEventListener('click', async () => {
      if (photoBusy) return;
      const owner = epoch, photoOwner = ++photoRevision; photoBusy = true; controls(); el('profile-photo-status').textContent = 'Preparing photo…';
      try {
        const choice = presetChoices.get(button) || await normalizePhoto(item.src); presetChoices.set(button, choice);
        if (owner === epoch && photoOwner === photoRevision && el('profile-photo-dialog').open) { photoChoice = choice; previewPhoto(); el('profile-photo-status').textContent = 'Preview only. Save to apply.'; }
      } catch (error) { if (owner === epoch && photoOwner === photoRevision) el('profile-photo-status').textContent = error.message; }
      finally { photoBusy = false; controls(); }
    });
    el('profile-photo-defaults').append(button);
  }
  el('profile-photo-save').addEventListener('click', async () => {
    if (photoBusy || !photoChoice || !profile) return;
    const owner = epoch, photoOwner = photoRevision, selected = profile;
    const avatar = photoChoice.kind === 'initials' ? {kind: 'initials', value: selected.slice(0, 2).toUpperCase()} : {...photoChoice};
    photoBusy = true; controls(); el('profile-photo-status').textContent = 'Saving photo…';
    try {
      await api('chat-profile-save', {profile: selected, avatar});
      const read = validateProfiles(await api('chat-profiles')); const item = read.find(p => p.id === selected);
      if (!item || item.avatar?.kind !== avatar.kind || item.avatar?.value !== avatar.value) throw Error('Photo save was not confirmed. Reopen profile photos before retrying.');
      if (owner !== epoch) return;
      profiles = read; paintProfiles();
      if (photoOwner === photoRevision && el('profile-photo-dialog').open) el('profile-photo-status').textContent = 'Saved and verified on the bridge.';
    } catch (error) { if (owner === epoch && photoOwner === photoRevision) el('profile-photo-status').textContent = error.message; }
    finally { photoBusy = false; controls(); }
  });
  el('chat-retry').addEventListener('click', () => profile ? refresh() : connect());
  window.addEventListener('woof-connection-changed', connect);
  window.nudge?.onVisibility?.(visible => { active = visible; if (visible) { if (!profiles.length && !loading) connect(); else refresh(); } else clearTimeout(timer); });
  if (!window.nudge) document.addEventListener('visibilitychange', () => { active = !document.hidden; if (active) refresh(); else clearTimeout(timer); });
  const pin = el('pin-panel');
  function renderPin(result) { if (result.error) throw Error(result.error); pin.setAttribute('aria-pressed', String(result.pinned)); pin.textContent = result.pinned ? 'Pinned' : 'Pin'; }
  if (window.nudge?.getPanelPreferences) {
    window.nudge.getPanelPreferences().then(renderPin).catch(e => feedback(e.message, true));
    pin.addEventListener('click', async () => { pin.disabled = true; try { await window.nudge.setPanelPinned(pin.getAttribute('aria-pressed') !== 'true'); renderPin(await window.nudge.getPanelPreferences()); } catch (error) { feedback(error.message, true); } finally { pin.disabled = false; } });
  } else pin.hidden = true;
  window.nudgeReady.then(connect);
})();
