'use strict';

const $ = (id) => document.getElementById(id);
const bridge = window.chrome?.webview;
const requests = new Map();
const pages = ['overview', 'settings', 'diagnostics'];
const fields = ['display', 'port', 'name', 'interval', 'storage', 'interface', 'sensors', 'autostart'];
let requestId = 0;
let saved;
let draft;
let state;
let busy = false;
let swapping;

function request(action, data = {}) {
  const id = ++requestId;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      requests.delete(id);
      reject(new Error('The local agent did not respond.'));
    }, 10000);
    requests.set(id, { resolve, reject, timer });
    bridge.postMessage({ id, action, data });
  });
}

function message(text, error = false) {
  $('save-message').textContent = text;
  $('save-message').dataset.tone = error ? 'error' : 'neutral';
}

function show(page) {
  page = pages.includes(page) ? page : 'overview';
  document.body.dataset.page = page;
  for (const id of pages) $(id).hidden = page !== id;
  for (const button of document.querySelectorAll('nav [data-target]')) {
    if (button.dataset.target === page) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
}

function controls() {
  const changed = draft && (JSON.stringify(draft) !== JSON.stringify(saved) ||
    $('pairing-key').value || $('forget-pairing').checked);
  $('apply').disabled = busy || !changed;
  $('discard').disabled = busy || !changed;
  $('run-toggle').disabled = busy || !state;
}

function configForUi(config) {
  const values = {};
  for (const name of fields) values[name] = config[name];
  values.port = String(values.port);
  values.interval = String(values.interval);
  values.slots = config.slots.map(({ key, pc_id, enabled, mode }) => ({ key, pc_id, enabled, mode: mode || 'fixed' }));
  return values;
}

function adoptConfig(config) {
  saved = configForUi(config);
  draft = structuredClone(saved);
  for (const name of fields) {
    if ($(name).type === 'checkbox') $(name).checked = draft[name];
    else $(name).value = draft[name];
  }
  $('pairing-key').value = '';
  $('forget-pairing').checked = false;
  renderAdapters();
  controls();
}

function updateFacts(data) {
  state = data;
  $('machine').textContent = data.machine;
  $('destination').textContent = data.destination;
  $('last-send').textContent = data.lastSend;
  $('gpu-count').textContent = data.detected;
  $('active-ids').textContent = data.activeIds;
  $('agent-status').querySelector('span').textContent = data.status;
  $('agent-status').dataset.tone = data.tone;
  $('run-toggle').textContent = data.paused ? 'Start' : 'Pause';
  $('diagnostic-text').textContent = data.diagnostics;
  $('open-display').disabled = !data.config.display;
  $('pairing-status').textContent = data.paired ? 'Saved for this display' : 'Optional';
  $('forget-control').hidden = !data.paired;
  const occupied = $('automatic-pool');
  occupied.hidden = !Number.isInteger(data.occupied);
  if (!occupied.hidden) {
    const ids = Array.from({ length: 16 }, (_, id) => id).filter((id) => data.occupied & (1 << id));
    const free = 7 - ids.filter((id) => id >= 1 && id <= 7).length;
    occupied.textContent = 'Automatic pool: ' + free + '/7 free · Occupied: ' +
      (ids.map((id) => 'PC' + id).join(', ') || 'None');
  }
  controls();
}

function renderAdapters() {
  if (!draft || !state) return;
  const list = $('adapter-list');
  list.replaceChildren();
  for (const info of state.cards) {
    const slot = draft.slots.find((item) => item.key === info.key);
    const card = $('adapter-template').content.firstElementChild.cloneNode(true);
    card.dataset.key = info.key;
    card.dataset.vendor = info.vendor;
    card.querySelector('h3').textContent = info.name;
    const badge = card.querySelector('.availability');
    badge.textContent = info.availability;
    badge.dataset.tone = info.present ? 'active' : 'neutral';
    const details = card.querySelectorAll('.adapter-details span');
    details[0].textContent = info.vendorLabel;
    details[1].textContent = info.location;
    const mode = card.querySelector('.id-mode');
    mode.value = slot?.mode ?? 'fixed';
    mode.disabled = !slot;
    mode.setAttribute('aria-label', 'ID mode for ' + info.name);
    mode.addEventListener('change', () => {
      slot.mode = mode.value;
      if (slot.mode === 'fixed' && (slot.pc_id === null ||
          draft.slots.some((other) => other !== slot && other.mode === 'fixed' && other.pc_id === slot.pc_id))) {
        slot.pc_id = null;
        slot.enabled = false;
      }
      renderAdapters();
      message(slot.mode === 'automatic' && !state.paired
        ? 'Set the display pairing key in Settings and apply the changes.' : 'Apply settings to update the ID mode.');
      controls();
    });
    const idSelect = card.querySelector('.fixed-id');
    const automatic = slot?.mode === 'automatic';
    card.querySelector('.fixed-control').hidden = automatic;
    idSelect.setAttribute('aria-label', 'PC ID for ' + info.name);
    idSelect.append(new Option('—', ''));
    for (let id = 0; id < 16; id++) idSelect.append(new Option(String(id), String(id)));
    idSelect.value = slot?.pc_id ?? '';
    idSelect.disabled = !slot;
    idSelect.addEventListener('change', () => changeId(slot, idSelect, info.name));
    const toggle = card.querySelector('.send-toggle');
    toggle.checked = slot?.enabled ?? false;
    toggle.disabled = !slot || (!automatic && slot.pc_id === null) || (!info.present && !slot.enabled);
    toggle.setAttribute('aria-label', 'Send telemetry for ' + info.name);
    toggle.addEventListener('change', () => {
      slot.enabled = toggle.checked;
      message('Apply settings to update telemetry.');
      controls();
    });
    if (automatic) {
      const readout = card.querySelector('.lease-readout');
      readout.hidden = false;
      const status = !slot.enabled ? 'Disabled' : info.leaseStatus || 'Apply to request an ID';
      const confirmed = status === 'Confirmed' && Number.isInteger(info.assignedId);
      readout.textContent = confirmed ? 'Confirmed · PC' + info.assignedId : status +
        (Number.isInteger(info.lastAssignedId) ? ' · Last confirmed PC' + info.lastAssignedId : '');
      readout.dataset.tone = confirmed ? 'active' :
        ['Unconfirmed', 'Slot occupied', 'Automatic pool full', 'Pairing required'].includes(status) ? 'error' : 'neutral';
    }
    list.append(card);
  }
  if (!list.childElementCount) {
    const empty = document.createElement('p');
    empty.className = 'inline-note';
    empty.textContent = 'Windows did not report a graphics adapter.';
    list.append(empty);
  }
}

function changeId(slot, select, name) {
  const next = select.value === '' ? null : Number(select.value);
  const other = draft.slots.find((item) => next !== null && item !== slot && item.mode === 'fixed' && item.pc_id === next);
  if (!other) {
    slot.pc_id = next;
    if (next === null) slot.enabled = false;
    renderAdapters();
    message('Apply settings to use this PC ID.');
    controls();
    return;
  }
  const otherName = state.cards.find((item) => item.key === other.key)?.name ?? 'Another adapter';
  select.value = slot.pc_id ?? '';
  if (slot.pc_id === null) {
    message('PC ID ' + next + ' is assigned to ' + otherName + '. Move that adapter first.', true);
    return;
  }
  swapping = { slot, other, next };
  $('swap-description').textContent = name + ' → ' + next + '\n' + otherName + ' → ' + slot.pc_id;
  $('swap-dialog').showModal();
}

function syncAdapters(data) {
  const available = new Set(data.config.slots.map((slot) => slot.key));
  saved.slots = saved.slots.filter((slot) => available.has(slot.key));
  draft.slots = draft.slots.filter((slot) => available.has(slot.key));
  const known = new Set(draft.slots.map((slot) => slot.key));
  const added = data.config.slots.filter((slot) => !known.has(slot.key));
  const before = JSON.stringify(state?.cards);
  updateFacts(data);
  for (const { key, pc_id, enabled, mode = 'fixed' } of added) {
    saved.slots.push({ key, pc_id, enabled, mode });
    const claimed = mode === 'fixed' && pc_id !== null &&
      draft.slots.some((slot) => slot.mode === 'fixed' && slot.pc_id === pc_id);
    draft.slots.push({ key, pc_id: claimed ? null : pc_id, enabled: !claimed && enabled, mode });
  }
  if (before !== JSON.stringify(data.cards)) renderAdapters();
  controls();
}

async function apply() {
  if (!draft || busy) return;
  if (!$('settings-form').checkValidity()) {
    show('settings');
    $('settings-form').reportValidity();
    return;
  }
  busy = true;
  controls();
  try {
    const data = await request('save', { ...draft, pairingKey: $('pairing-key').value,
      forgetPairing: $('forget-pairing').checked });
    updateFacts(data);
    adoptConfig(data.config);
    message(data.warning || 'Settings applied.', Boolean(data.warning));
  } catch (error) {
    message(error.message, true);
  } finally {
    busy = false;
    controls();
  }
}

async function action(callback) {
  if (busy) return;
  busy = true;
  controls();
  try {
    await callback();
  } catch (error) {
    message(error.message, true);
  } finally {
    busy = false;
    controls();
  }
}

show(document.body.dataset.page);
for (const button of document.querySelectorAll('[data-target]')) {
  button.addEventListener('click', () => show(button.dataset.target));
}

if (bridge) {
  bridge.addEventListener('message', ({ data }) => {
    if (data.page) show(data.page);
    const pending = requests.get(data.id);
    if (!pending) return;
    clearTimeout(pending.timer);
    requests.delete(data.id);
    if (data.error) pending.reject(new Error(data.error));
    else pending.resolve(data.result);
  });
  for (const name of fields) $(name).addEventListener('input', () => {
    if (!draft) return;
    draft[name] = $(name).type === 'checkbox' ? $(name).checked : $(name).value;
    controls();
  });
  $('pairing-key').addEventListener('input', () => {
    if ($('pairing-key').value) $('forget-pairing').checked = false;
    controls();
  });
  $('forget-pairing').addEventListener('change', () => {
    if ($('forget-pairing').checked) $('pairing-key').value = '';
    controls();
  });
  $('settings-form').addEventListener('submit', (event) => {
    event.preventDefault();
    apply();
  });
  $('apply').addEventListener('click', apply);
  $('discard').addEventListener('click', () => {
    adoptConfig(state.config);
    message('Changes discarded.');
  });
  $('cancel-swap').addEventListener('click', () => $('swap-dialog').close());
  $('swap-dialog').addEventListener('close', () => { swapping = undefined; });
  $('confirm-swap').addEventListener('click', () => {
    const { slot, other, next } = swapping;
    other.pc_id = slot.pc_id;
    slot.pc_id = next;
    $('swap-dialog').close();
    renderAdapters();
    message('Apply settings to swap these PC IDs.');
    controls();
  });
  $('run-toggle').addEventListener('click', () => action(async () => {
    syncAdapters(await request('run', { paused: !state.paused }));
  }));
  $('rescan').addEventListener('click', () => action(async () => {
    const data = await request('rescan');
    syncAdapters(data);
    message('Detected ' + data.detected + (data.detected === 1 ? ' GPU.' : ' GPUs.'));
  }));
  $('open-logs').addEventListener('click', () => action(() => request('logs')));
  $('open-display').addEventListener('click', () => action(() => request('display')));
  $('copy-diagnostics').addEventListener('click', () => action(async () => {
    await navigator.clipboard.writeText($('diagnostic-text').textContent);
    message('Diagnostics copied.');
  }));
  window.addEventListener('keydown', (event) => {
    if (event.ctrlKey && event.key.toLowerCase() === 's') {
      event.preventDefault();
      apply();
    }
  });
  request('state').then((data) => {
    updateFacts(data);
    adoptConfig(data.config);
    message(data.warning || '', Boolean(data.warning));
    setInterval(() => {
      if (!busy) request('state').then((next) => {
        if (!busy) syncAdapters(next);
      }).catch((error) => message(error.message, true));
    }, 750);
  }).catch((error) => message(error.message, true));
}
