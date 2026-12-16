'use strict';
// SeedBoxBuntu - console : publication sur Veldra (veldra-upload). Page « Publication » et assistant en étapes, dans une boîte
// de dialogue : compte, sélection, regroupement, préparation, vérification, publication. Un lot se reprend depuis la page :
// la préparation et la publication sont des tâches du serveur, qui continuent si la fenêtre est fermée.
// Chargé après ops5.js et avant app.js ; s'appuie sur ui.js (el, pill, formats, ask, drawer) et app.js (api, followJob).

const PUB = { data: null, lot: null, step: 'select', showAccount: false, selection: new Map(), where: { root: 'local', path: '' },
  listing: null, grouping: 'each', name: '', dirty: false, timer: null, seedAfter: true, busy: false };
const PUB_STEPS = [['account', 'Compte'], ['select', 'Sélection'], ['group', 'Regroupement'], ['prepare', 'Préparation'], ['review', 'Vérification'], ['send', 'Publication']];
const PUB_GROUPING = { each: 'Un torrent par élément', links: 'Un seul torrent, sans archive', zip: 'Une archive ZIP', zips: 'Une archive ZIP par élément' };
const PUB_RESULT = {
  'dry-run': ['prêt', 'ok'], skipped: ['à corriger', 'warn'], invalid: ['invalide', 'err'], failed: ['échec', 'err'], active: ['en ligne', 'ok'],
  pending: ['en attente de validation', 'info'], probable: ['probablement publié', 'info'], uncertain: ['à vérifier sur le site', 'warn'],
  duplicate: ['déjà sur le site', 'warn'], filtered: ['filtré', 'unknown'], '': ['non simulé', 'unknown'],
};
const PUB_LOT_KIND = { draft: 'unknown', preparing: 'info', analysing: 'info', ready: 'ok', sending: 'info', sent: 'ok', error: 'err' };
const PUB_PHASE = { links: 'Liens physiques', zip: 'Archive ZIP', create: 'Création des .torrent', analyse: 'Simulation', send: 'Publication', describe: 'Rédaction des descriptions' };
const PUB_SEEDABLE = ['active', 'pending', 'probable'];
const PUB_DONE = PUB_SEEDABLE.concat(['uncertain', 'duplicate']);
const pubResult = (status) => PUB_RESULT[status] || [status, 'unknown'];
const pubKey = (root, path) => `${root}:${path}`;

// ---------------------------------------------------------------------------------------------------------------
//  Page
// ---------------------------------------------------------------------------------------------------------------
async function loadPublication() {
  const data = await api('/api/publish');
  PUB.data = data;
  const account = data.account || {};
  const state = $('pub-state');
  if (!data.token_set) { state.className = 'notice info'; state.textContent = 'Enregistrez d’abord le jeton d’API de votre compte Veldra, plus bas sur cette page.'; }
  else if (!account.username) { state.className = 'notice warn'; state.textContent = `Compte illisible : ${account.error || 'réponse inattendue du site'}.`; }
  else if (!account.can_upload) { state.className = 'notice warn'; state.textContent = `Connecté avec le compte ${account.username}, mais ce compte ne peut pas encore publier : ${account.blocked || 'droit de publication manquant'}.`; }
  else { state.className = 'notice ok'; state.textContent = `Connecté à ${data.settings.base_url} avec le compte ${account.username}.`; }
  $('pub-account').textContent = data.token_set ? (account.username ? `Jeton enregistré : compte ${account.username}${account.role ? ` (${account.role})` : ''}.` : 'Jeton enregistré, compte illisible pour le moment.') : 'Aucun jeton enregistré.';
  $('pub-token-remove').disabled = !data.token_set;
  const form = $('pub-settings-form');
  for (const name of ['base_url', 'tmdb_mode', 'seed_check', 'qbit_category']) form.elements[name].value = data.settings[name];
  form.elements.auto_seed.checked = Boolean(data.settings.auto_seed);
  $('pub-default-category').replaceChildren(el('option', { value: '' }, 'Règles de veldra-upload'),
    ...data.categories.map((c) => el('option', { class: 'no-i18n', value: c.slug || String(c.id) }, c.name)));
  form.elements.default_category.value = data.settings.default_category || '';
  renderPubTool(data.tool);
  renderPubLots(data.lots);
}

const pubVersion = (v) => (v ? `${v.version} (commit ${v.commit.slice(0, 12)})` : '-');
function renderPubTool(tool) {
  const state = $('pub-tool');
  const last = tool.last_update || {};
  const latest = tool.latest;
  if (tool.error) { state.className = 'notice warn'; state.textContent = `Recherche de mise à jour impossible : ${tool.error}.`; }
  else if (!tool.checked) { state.className = 'notice info'; state.textContent = 'Aucune recherche de mise à jour pour le moment.'; }
  else if (tool.available && last.version === latest.version && !last.ok) { state.className = 'notice warn'; state.textContent = `La version ${latest.version} a été écartée à l’essai : ${last.error}.`; }
  else if (tool.available) { state.className = 'notice info'; state.textContent = `veldra-upload ${latest.version} est disponible (installé : ${tool.current.version}).`; }
  else { state.className = 'notice ok'; state.textContent = `veldra-upload ${tool.current.version} est à jour.`; }
  $('pub-tool-kv').replaceChildren(
    el('dt', {}, 'Version installée'), el('dd', {}, pubVersion(tool.current), tool.current.shipped ? el('span', { class: 'muted small' }, ' · ', 'livrée avec l’appliance') : null),
    el('dt', {}, 'Dernière version publiée'), el('dd', {}, latest ? el('a', { href: latest.url, target: '_blank', rel: 'noopener' }, latest.version) : '-',
      latest && latest.published ? el('span', { class: 'muted small' }, ' · ', fmtDay(latest.published)) : null),
    el('dt', {}, 'Dernière recherche'), el('dd', {}, tool.checked ? fmtDateTime(tool.checked) : '-'),
    ...(tool.previous ? [el('dt', {}, 'Version précédente'), el('dd', {}, pubVersion(tool.previous))] : []));
  const notes = latest && tool.available ? latest.notes : '';
  $('pub-tool-notes-box').classList.toggle('hidden', !notes);
  $('pub-tool-notes').textContent = notes || '';
  const update = $('pub-tool-update');
  update.classList.toggle('hidden', !tool.available);
  if (tool.available) { update.textContent = `Mettre à jour vers ${latest.version}`; update.removeAttribute('data-ic'); }
  const revert = $('pub-tool-revert');
  revert.classList.toggle('hidden', !tool.previous);
  if (tool.previous) { revert.textContent = `Revenir à ${tool.previous.version}`; revert.removeAttribute('data-ic'); }
  $('pub-tool-auto').checked = Boolean(tool.auto);
}

async function checkPubTool(event) {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const tool = await api('/api/publish/tool/check', {});
    renderPubTool(tool);
    toast(tool.error ? 'warn' : 'ok', tool.error ? `Recherche impossible : ${tool.error}.` : tool.available ? `veldra-upload ${tool.latest.version} est disponible.` : 'Aucune version plus récente.');
  } catch (error) { showError(error); } finally { button.disabled = false; }
}

function updatePubTool(event) {
  const tool = PUB.data.tool;
  confirmAction(event.currentTarget, `veldra-upload ${tool.latest.version} est construit sur le serveur puis essayé. S’il passe l’essai, il remplace ${tool.current.version} pour les prochaines préparations et publications ; sinon rien ne change.`,
    () => runJob('/api/publish/tool/update', {}, () => loadPublication().catch(showError)));
}

function revertPubTool(event) {
  const tool = PUB.data.tool;
  confirmAction(event.currentTarget, `veldra-upload ${tool.previous.version} reprend la place de ${tool.current.version}.`,
    () => runJob('/api/publish/tool/revert', {}, () => loadPublication().catch(showError)));
}

async function savePubToolAuto(event) {
  try {
    await api('/api/publish/settings', { tool_auto: event.currentTarget.checked });
    toast('ok', event.currentTarget.checked ? 'Les nouvelles versions s’installeront seules, dans la fenêtre de maintenance.' : 'Les nouvelles versions attendront votre accord.');
  } catch (error) { showError(error); event.currentTarget.checked = !event.currentTarget.checked; }
}

function renderPubLots(lots) {
  $('pub-lots').replaceChildren(...(lots.length ? lots.map((lot) => el('tr', {},
    el('td', { class: 'nowrap' }, fmtDateTime(lot.created)),
    el('td', { class: 'path' }, el('span', { class: 'no-i18n' }, lot.name || lot.first), lot.sources > 1 ? el('div', { class: 'muted small' }, `${lot.sources} éléments choisis`) : null),
    el('td', {}, PUB_GROUPING[lot.grouping] || lot.grouping),
    el('td', {}, lot.items ? `${lot.published} / ${lot.items}` : '-'),
    el('td', {}, pill(lot.state_label, PUB_LOT_KIND[lot.state] || 'unknown'), lot.error ? el('div', { class: 'muted small' }, lot.error) : null,
      ['preparing', 'analysing', 'sending'].includes(lot.state) && lot.progress && lot.progress.step ? el('div', { class: 'muted small' }, PUB_PHASE[lot.progress.step] || '',
        lot.progress.total && lot.progress.step === 'zip' ? ` ${fmtPercent(100 * lot.progress.done / lot.progress.total)}` : '') : null),
    el('td', { class: 'nowrap' },
      el('button', { class: 'btn sm', type: 'button', onclick: () => openPubWizard(lot.id).catch(showError) }, 'Reprendre'), ' ',
      el('button', { class: 'btn sm danger', type: 'button', 'aria-label': 'Supprimer le lot', onclick: (event) => forgetPubLot(event, lot) }, 'Supprimer'))))
    : [emptyRow(6, 'Aucune publication pour le moment : cliquez sur Nouvelle publication.')]));
}

function forgetPubLot(event, lot) {
  const message = lot.published
    ? 'Le lot est retiré de la liste. Les torrents publiés restent sur le site et dans qBittorrent, et les fichiers ne sont pas touchés.'
    : 'Le lot est retiré de la liste, avec ses .torrent. L’archive ou le dossier de liens qu’il avait créé est supprimé ; vos fichiers d’origine ne sont pas touchés.';
  confirmAction(event.currentTarget, message, async () => {
    try {
      const data = await api('/api/publish/forget', { id: lot.id });
      renderPubLots(data.lots);
      toast('ok', 'Lot supprimé.');
    } catch (error) { showError(error); }
  });
}

async function savePubToken(event) {
  event.preventDefault();
  const form = event.target;
  const button = form.querySelector('[type=submit]');
  button.disabled = true;
  try {
    await api('/api/publish/token', { token: form.elements.token.value.trim() });
    form.reset();
    toast('ok', 'Jeton enregistré.');
    await loadPublication();
  } catch (error) { showError(error); } finally { button.disabled = false; }
}

function removePubToken(event) {
  confirmAction(event.currentTarget, 'Le jeton est effacé du serveur : plus aucune publication ne part tant qu’un autre n’est pas enregistré. Pensez à le révoquer aussi sur le site.', async () => {
    try { await api('/api/publish/token', { token: '' }); toast('ok', 'Jeton retiré.'); await loadPublication(); } catch (error) { showError(error); }
  });
}

async function savePubSettings(event) {
  event.preventDefault();
  const form = event.target;
  try {
    const body = Object.fromEntries(['base_url', 'tmdb_mode', 'seed_check', 'qbit_category', 'default_category'].map((n) => [n, form.elements[n].value.trim()]));
    body.auto_seed = form.elements.auto_seed.checked;
    await api('/api/publish/settings', body);
    toast('ok', 'Réglages enregistrés.');
    await loadPublication();
  } catch (error) { showError(error); }
}

// ---------------------------------------------------------------------------------------------------------------
//  Assistant : ouverture, étapes, navigation
// ---------------------------------------------------------------------------------------------------------------
function pubStepFor(lot) {
  if (['draft', 'preparing', 'analysing'].includes(lot.state) || (lot.state === 'error' && !lot.complete)) return 'prepare';
  if (lot.state === 'sending' || lot.state === 'sent' || lot.published) return 'send';
  return 'review';
}

async function openPubWizard(lotId) {
  if (!PUB.data) PUB.data = await api('/api/publish');
  Object.assign(PUB, { lot: null, selection: new Map(), where: { root: 'local', path: '' }, listing: null, grouping: 'each', name: '', dirty: false, describing: false,
    seedAfter: Boolean(PUB.data.settings.auto_seed), busy: false });
  PUB.showAccount = !PUB.data.token_set || !PUB.data.account.username;
  if (lotId) {
    PUB.lot = await api(`/api/publish/lot?id=${encodeURIComponent(lotId)}`);
    PUB.step = pubStepFor(PUB.lot);
  } else {
    PUB.step = PUB.showAccount ? 'account' : 'select';
    if (!PUB.showAccount) await pubBrowse('local', '');
  }
  $('pub-wiz-title').textContent = lotId ? 'Publication en cours' : 'Nouvelle publication';
  renderPubWizard();
  const dialog = $('pub-wizard');
  if (!dialog.open) dialog.showModal();
  $('pub-wiz-body').focus();
}

function closePubWizard() {
  clearInterval(PUB.timer);
  PUB.timer = null;
  if ($('pub-wizard').open) $('pub-wizard').close();
}

function pubError(text) {
  const box = $('pub-wiz-error');
  box.textContent = text || '';
  box.classList.toggle('hidden', !text);
}

function renderPubWizard() {
  const steps = PUB_STEPS.filter(([id]) => id !== 'account' || PUB.showAccount);
  const current = steps.findIndex(([id]) => id === PUB.step);
  $('pub-steps').replaceChildren(...steps.map(([id, label], index) => el('li', {
    class: index === current ? 'current' : index < current ? 'done' : '', ...(index === current ? { 'aria-current': 'step' } : {}),
  }, el('span', { class: 'wiz-num', 'aria-hidden': 'true' }, index < current ? '✓' : String(index + 1)), el('span', {}, label))));
  pubError('');
  const body = $('pub-wiz-body');
  const render = { account: pubAccountStep, select: pubSelectStep, group: pubGroupStep, prepare: pubPrepareStep, review: pubReviewStep, send: pubSendStep }[PUB.step];
  body.replaceChildren(...render().filter((node) => node !== null && node !== undefined));
  pubButtons();
  clearInterval(PUB.timer);
  PUB.timer = null;
  const lot = PUB.lot;
  if (lot && (lot.busy || ['draft', 'preparing', 'analysing', 'sending'].includes(lot.state))) PUB.timer = setInterval(pubPoll, 2000);
}

/** Boutons du bas : libellé et disponibilité selon l'étape. */
function pubButtons() {
  const back = $('pub-wiz-back');
  const next = $('pub-wiz-next');
  const lot = PUB.lot;
  next.disabled = PUB.busy;
  next.classList.remove('hidden');
  back.classList.toggle('hidden', !['group', 'send'].includes(PUB.step) || (PUB.step === 'send' && (!lot || lot.published || lot.state === 'sending')));
  next.removeAttribute('data-ic');
  next.querySelector('.ic')?.remove();
  const label = {
    account: 'Enregistrer et continuer', select: 'Continuer', group: 'Préparer', prepare: 'Continuer',
    review: PUB.dirty || (lot && lot.needs_analysis) ? 'Simuler à nouveau' : 'Continuer', send: lot && (lot.published || lot.state === 'sent') ? 'Terminer' : 'Publier',
  }[PUB.step];
  next.textContent = label;
  if (PUB.step === 'select') next.disabled = !PUB.selection.size;
  if (PUB.step === 'group' && PUB.grouping === 'zips') next.disabled = PUB.busy || pubZipNames([...PUB.selection.values()]).some((a) => a.duplicate);
  if (PUB.step === 'prepare') next.disabled = !lot || !['ready', 'sent'].includes(lot.state);
  if (PUB.step === 'review') next.disabled = PUB.busy || PUB.describing || (!PUB.dirty && !lot.items.some((i) => i.status === 'dry-run'));
  if (PUB.step === 'send' && label === 'Publier') next.disabled = PUB.busy || !lot.items.some((i) => i.status === 'dry-run') || lot.state === 'sending';
}

async function pubNext() {
  pubError('');
  try {
    if (PUB.step === 'account') {
      const input = $('pub-wiz-body').querySelector('[name=pub-token]');
      if (!input.value.trim()) { pubError('Collez le jeton d’API du site.'); return; }
      await api('/api/publish/token', { token: input.value.trim() });
      PUB.data = await api('/api/publish');
      PUB.step = 'select';
      await pubBrowse('local', '');
    } else if (PUB.step === 'select') {
      if (!pubSameVolume() && PUB.grouping !== 'each') PUB.grouping = 'each';
      PUB.step = 'group';
    } else if (PUB.step === 'group') {
      await pubCreate();
      return;
    } else if (PUB.step === 'prepare') {
      PUB.step = pubStepFor(PUB.lot) === 'prepare' ? 'review' : pubStepFor(PUB.lot);
    } else if (PUB.step === 'review') {
      if (PUB.dirty || PUB.lot.needs_analysis) { await pubResimulate(); return; }
      PUB.step = 'send';
    } else if (PUB.step === 'send') {
      if (PUB.lot.published || PUB.lot.state === 'sent') { closePubWizard(); return; }
      pubSend();
      return;
    }
    renderPubWizard();
  } catch (error) { pubError(error.message || String(error)); }
}

function pubBack() {
  if (PUB.step === 'group') PUB.step = 'select';
  else if (PUB.step === 'send') PUB.step = 'review';
  renderPubWizard();
}

async function pubPoll() {
  if (!PUB.lot || !$('pub-wizard').open) { clearInterval(PUB.timer); PUB.timer = null; return; }
  try {
    const fresh = await api(`/api/publish/lot?id=${encodeURIComponent(PUB.lot.id)}`);
    const changed = fresh.state !== PUB.lot.state || fresh.busy !== PUB.lot.busy || JSON.stringify(fresh.progress) !== JSON.stringify(PUB.lot.progress)
      || JSON.stringify(fresh.items.map((i) => [i.status, i.seed])) !== JSON.stringify(PUB.lot.items.map((i) => [i.status, i.seed]));
    PUB.lot = fresh;
    PUB.busy = fresh.busy;                // toujours suivi, même sans autre changement : sinon les boutons restent grisés
    if (!changed) return;
    if (PUB.step === 'prepare' && !fresh.busy && fresh.state === 'ready') { PUB.step = 'review'; PUB.dirty = fresh.needs_analysis; }
    if (PUB.step === 'prepare' && !fresh.busy && fresh.state === 'sent') PUB.step = 'send';
    PUB.busy = fresh.busy;
    renderPubWizard();
  } catch (error) { pubError(error.message || String(error)); }
}

// ---------------------------------------------------------------------------------------------------------------
//  Étape « Compte »
// ---------------------------------------------------------------------------------------------------------------
function pubAccountStep() {
  const account = PUB.data.account || {};
  return [
    el('p', {}, 'veldra-upload publie avec un jeton d’API de votre compte. Sur le site, ouvrez Réglages, Accès et API, puis créez un jeton avec la portée « upload ».'),
    account.error && PUB.data.token_set ? el('p', { class: 'notice warn' }, `Le jeton enregistré ne fonctionne pas : ${account.error}.`) : null,
    el('label', {}, 'Jeton d’API', el('input', { name: 'pub-token', type: 'password', autocomplete: 'off', spellcheck: 'false', placeholder: 'atlas_…' })),
    el('p', { class: 'muted small' }, 'Il reste sur le serveur, dans un fichier réservé à root, et n’est jamais réaffiché.'),
  ];
}

// ---------------------------------------------------------------------------------------------------------------
//  Étape « Sélection » : explorateur du stockage et des partages
// ---------------------------------------------------------------------------------------------------------------
async function pubBrowse(root, path) {
  PUB.listing = await api(`/api/publish/browse?root=${encodeURIComponent(root)}&path=${encodeURIComponent(path)}`);
  PUB.where = { root, path: PUB.listing.path };
}

async function pubGo(root, path) {
  try { await pubBrowse(root, path); renderPubWizard(); } catch (error) { pubError(error.message || String(error)); }
}

/** Un élément est déjà compris dans la sélection quand un de ses dossiers parents est choisi. */
function pubCovered(root, path) {
  for (const item of PUB.selection.values()) if (item.root === root && item.kind === 'dir' && path.startsWith(`${item.path}/`)) return true;
  return false;
}

function pubToggle(entry, on) {
  const { root, path } = PUB.where;
  const full = path ? `${path}/${entry.name}` : entry.name;
  const key = pubKey(root, full);
  if (on) {
    for (const [other, item] of PUB.selection) if (item.root === root && item.path.startsWith(`${full}/`)) PUB.selection.delete(other);
    PUB.selection.set(key, { root, path: full, name: entry.name, kind: entry.kind, size: entry.size });
  } else PUB.selection.delete(key);
}

function pubSameVolume() {
  return new Set([...PUB.selection.values()].map((i) => i.root)).size <= 1;
}

function pubSelectStep() {
  const listing = PUB.listing;
  const roots = PUB.data.roots;
  const { root, path } = PUB.where;
  const parts = path ? path.split('/') : [];
  const crumbs = el('nav', { class: 'row pub-crumbs', 'aria-label': 'Dossier affiché' },
    el('button', { class: 'btn sm', type: 'button', onclick: () => pubGo(root, '') }, listing.label),
    ...parts.map((part, index) => el('button', { class: 'btn sm', type: 'button', ...(index === parts.length - 1 ? { 'aria-current': 'location' } : {}),
      onclick: () => pubGo(root, parts.slice(0, index + 1).join('/')) }, el('span', { class: 'no-i18n' }, part))));
  const covered = pubCovered(root, path) || (path && PUB.selection.has(pubKey(root, path)));
  const entries = listing.entries;
  const boxes = [];
  const rows = entries.map((entry) => {
    const full = path ? `${path}/${entry.name}` : entry.name;
    const box = el('input', { type: 'checkbox', 'aria-label': `Choisir ${entry.name}`, ...(PUB.selection.has(pubKey(root, full)) || covered ? { checked: '' } : {}), ...(covered ? { disabled: '' } : {}) });
    box.addEventListener('change', () => { pubToggle(entry, box.checked); renderPubWizard(); });
    boxes.push([box, entry]);
    return el('tr', {},
      el('td', { class: 'check-col' }, box),
      el('td', { class: 'path' }, icon(entry.kind === 'dir' ? 'folder' : 'file'), ' ', el('span', { class: 'no-i18n' }, entry.name)),
      el('td', { class: 'nowrap' }, entry.kind === 'file' ? fmtSize(entry.size) : '-'),
      el('td', { class: 'nowrap muted small' }, fmtDateTime(entry.mtime)),
      el('td', {}, entry.kind === 'dir' ? el('button', { class: 'btn sm', type: 'button', 'aria-label': `Ouvrir ${entry.name}`, onclick: () => pubGo(root, full) }, 'Ouvrir') : null));
  });
  const all = el('input', { type: 'checkbox', 'aria-label': 'Tout choisir dans ce dossier', ...(covered ? { disabled: '' } : {}),
    ...(entries.length && boxes.every(([b]) => b.checked) ? { checked: '' } : {}) });
  all.addEventListener('change', () => { for (const [, entry] of boxes) pubToggle(entry, all.checked); renderPubWizard(); });
  const picked = [...PUB.selection.values()];
  const rootLabel = (id) => (roots.find((r) => r.id === id) || { label: id }).label;
  return [
    el('div', { class: 'row' },
      el('div', { class: 'segmented', role: 'group', 'aria-label': 'Emplacement' }, ...roots.map((r) => el('button', {
        class: `seg${r.id === root ? ' active' : ''}`, type: 'button', 'aria-pressed': String(r.id === root), onclick: () => pubGo(r.id, ''),
      }, r.label)))),
    crumbs,
    covered ? el('p', { class: 'notice info' }, 'Ce dossier fait déjà partie de la sélection : tout son contenu sera publié.') : null,
    el('div', { class: 'table-wrap pub-list', tabindex: '0', role: 'region', 'aria-label': 'Contenu du dossier' }, el('table', {},
      el('thead', {}, el('tr', {}, el('th', { class: 'check-col' }, all), el('th', {}, 'Nom'), el('th', {}, 'Taille'), el('th', {}, 'Modifié'), el('th', {}, ''))),
      el('tbody', {}, ...(rows.length ? rows : [emptyRow(5, 'Dossier vide.')])))),
    listing.truncated ? el('p', { class: 'muted small' }, 'Dossier très fourni : seuls les 2 000 premiers éléments sont affichés.') : null,
    el('h3', { class: 'pub-sub' }, picked.length ? `Sélection : ${picked.length} élément(s)` : 'Sélection vide'),
    picked.length ? el('ul', { class: 'pub-picked' }, ...picked.map((item) => el('li', {},
      icon(item.kind === 'dir' ? 'folder' : 'file'),
      el('span', { class: 'path' }, el('span', { class: 'no-i18n' }, item.path), el('span', { class: 'muted small' }, ' · ', rootLabel(item.root))),
      el('button', { class: 'btn sm', type: 'button', 'aria-label': `Retirer ${item.name}`, onclick: () => { PUB.selection.delete(pubKey(item.root, item.path)); renderPubWizard(); } }, 'Retirer'))))
      : el('p', { class: 'muted small' }, 'Cochez un ou plusieurs fichiers, ou un dossier entier. Vous pouvez parcourir plusieurs dossiers : la sélection est gardée.'),
  ];
}

// ---------------------------------------------------------------------------------------------------------------
//  Étape « Regroupement »
// ---------------------------------------------------------------------------------------------------------------
const PUB_GROUP_HELP = {
  each: 'Chaque fichier ou dossier choisi devient un torrent. Les fichiers restent où ils sont : c’est ce que demandent la plupart des trackers.',
  links: 'Toute la sélection dans un seul torrent à plusieurs fichiers. Un dossier de liens physiques est créé dans publications/ sur le même volume : aucune copie, aucun espace consommé. Un partage SMB ne permet pas toujours les liens physiques ; la préparation le dira.',
  zip: 'Toute la sélection dans une archive .zip sans compression, écrite dans publications/ sur le même volume. L’archive est une copie : l’espace est consommé deux fois tant qu’elle est partagée, et beaucoup de trackers refusent les archives de vidéos. Vérifiez les règles de Veldra avant.',
  zips: 'Chaque dossier ou fichier choisi devient sa propre archive .zip sans compression, nommée comme lui, et chaque archive un torrent. Les archives sont écrites dans publications/ sur le volume de chaque élément ; elles consomment aussi l’espace deux fois.',
};

function pubGroupStep() {
  const picked = [...PUB.selection.values()];
  const same = pubSameVolume();
  const choices = Object.keys(PUB_GROUPING).map((id) => {
    const allowed = id === 'each' || id === 'zips' || (same && (picked.length > 1 || id === 'zip' || picked[0].kind === 'file'));
    const radio = el('input', { type: 'radio', name: 'pub-grouping', value: id, ...(PUB.grouping === id ? { checked: '' } : {}), ...(allowed ? {} : { disabled: '' }) });
    radio.addEventListener('change', () => { PUB.grouping = id; if (!PUB.name) PUB.name = pubDefaultName(); renderPubWizard(); });
    return el('label', { class: `pub-choice${PUB.grouping === id ? ' active' : ''}${allowed ? '' : ' off'}` }, radio,
      el('span', {}, el('strong', {}, PUB_GROUPING[id]), el('span', { class: 'muted small' }, PUB_GROUP_HELP[id])));
  });
  const name = el('input', { name: 'pub-name', maxlength: '120', autocomplete: 'off', spellcheck: 'false', value: PUB.name || pubDefaultName() });
  name.addEventListener('input', () => { PUB.name = name.value; });
  const count = ['each', 'zips'].includes(PUB.grouping) ? picked.length : 1;
  const archives = PUB.grouping === 'zips' ? pubZipNames(picked) : [];
  return [
    el('fieldset', { class: 'pub-choices' }, el('legend', {}, 'Comment regrouper la sélection ?'), ...choices),
    !same ? el('p', { class: 'notice info' }, 'Votre sélection est sur plusieurs volumes : un seul torrent n’est possible que pour des éléments d’un même volume (stockage local ou un même partage).') : null,
    ['links', 'zip'].includes(PUB.grouping) ? el('label', {}, PUB.grouping === 'zip' ? 'Nom de l’archive (sans .zip)' : 'Nom du dossier du torrent', name) : null,
    archives.length ? el('div', {}, el('h3', { class: 'pub-sub' }, 'Archives créées'), el('ul', { class: 'pub-picked' }, ...archives.map((a) => el('li', {}, icon('file'),
      el('span', { class: 'path no-i18n' }, a.name), el('span', { class: 'muted small nowrap' }, a.duplicate ? 'nom en double' : '')))),
      archives.some((a) => a.duplicate) ? el('p', { class: 'notice warn' }, 'Deux éléments donneraient la même archive : retirez l’un d’eux de la sélection, ou faites deux lots.') : null) : null,
    el('p', { class: 'muted small' }, count > 1 ? `${count} torrents seront créés, puis simulés : rien ne part sur le site avant l’étape Publication.` : 'Un torrent sera créé, puis simulé : rien ne part sur le site avant l’étape Publication.'),
    el('p', { class: 'muted small' }, 'La création lit chaque fichier en entier : sur un partage réseau, comptez quelques minutes par dizaine de Go.'),
  ];
}

/** Noms des archives du regroupement « une par élément », comme le serveur les calcule (pour l'aperçu). */
function pubZipNames(picked) {
  const seen = new Map();
  const names = picked.map((item) => {
    let base = item.kind === 'file' ? item.name.replace(/\.[^.]{1,5}$/, '') : item.name;
    base = base.replace(/[^\p{L}\p{N}_ .()[\]+,&'-]/gu, '_').replace(/^[ ._]+|[ ._]+$/g, '').slice(0, 120) || 'archive';
    if (!/^[\p{L}\p{N}]/u.test(base)) base = `archive ${base}`;
    const key = `${item.root}:${base.toLowerCase()}`;
    seen.set(key, (seen.get(key) || 0) + 1);
    return { key, name: `${base}.zip` };
  });
  return names.map((n) => ({ name: n.name, duplicate: seen.get(n.key) > 1 }));
}

function pubDefaultName() {
  const first = [...PUB.selection.values()][0];
  if (!first) return '';
  const base = first.kind === 'file' ? first.name.replace(/\.[^.]{1,5}$/, '') : first.name;
  return base;
}

async function pubCreate() {
  const sources = [...PUB.selection.values()].map((i) => ({ root: i.root, path: i.path }));
  const name = PUB.grouping === 'each' ? '' : ($('pub-wiz-body').querySelector('[name=pub-name]')?.value || PUB.name || '').trim();
  PUB.busy = true;
  pubButtons();
  try {
    const { lot, job } = await api('/api/publish/create', { sources, grouping: PUB.grouping, name });
    PUB.lot = { ...lot, busy: true };
    PUB.step = 'prepare';
    $('pub-wiz-title').textContent = 'Publication en cours';
    followJob(job, () => pubPoll());
    renderPubWizard();
  } finally { PUB.busy = false; pubButtons(); }
}

// ---------------------------------------------------------------------------------------------------------------
//  Étape « Préparation » (et simulation) : suivi de la tâche du serveur
// ---------------------------------------------------------------------------------------------------------------
function pubPrepareStep() {
  const lot = PUB.lot;
  const progress = lot.progress || {};
  const running = lot.busy || ['draft', 'preparing', 'analysing'].includes(lot.state);
  const phases = (lot.grouping === 'links' ? ['links'] : ['zip', 'zips'].includes(lot.grouping) ? ['zip'] : []).concat(lot.items.length && lot.state === 'analysing' ? ['analyse'] : ['create', 'analyse']);
  const at = phases.indexOf(progress.step);
  const failed = lot.state === 'error';
  return [
    el('ol', { class: 'pub-phases' }, ...phases.map((phase, index) => {
      const done = (!running && !failed) || index < at;
      const now = running && index === at;
      return el('li', { class: done ? 'done' : now ? 'current' : '' },
        now ? el('span', { class: 'spinner', 'aria-hidden': 'true' }) : icon(done ? 'check-circle' : failed && index === Math.max(at, 0) ? 'x-circle' : 'clock'),
        el('span', {}, PUB_PHASE[phase]),
        now && progress.total ? el('span', { class: 'muted small' }, ` ${phase === 'zip' ? fmtPercent(100 * progress.done / progress.total) : `${progress.done + 1} / ${progress.total}`}`) : null,
        now && phase === 'zip' ? pubRate(progress) : null,
        now && progress.text && ['create', 'zip'].includes(phase) ? el('span', { class: 'muted small path no-i18n' }, ` · ${progress.text}`) : null);
    })),
    failed ? el('div', { class: 'notice err' }, el('div', {}, el('strong', {}, /interrompue/.test(lot.error) ? 'La préparation a été interrompue' : 'La préparation a échoué'), el('div', {}, lot.error),
      el('div', { class: 'row pub-gap' }, el('button', { class: 'btn sm', type: 'button', onclick: pubRetry }, 'Réessayer'),
        lot.items.length || lot.published ? null : el('button', { class: 'btn sm', type: 'button', onclick: pubRegroup }, 'Changer le regroupement'),
        el('button', { class: 'btn sm', type: 'button', onclick: () => drawer.open() }, 'Afficher le journal')))) : null,
    running ? el('div', { class: 'pub-ai' }, el('button', { class: 'btn', type: 'button', 'data-icon': 'clock', onclick: pubBackground }, 'Continuer en arrière-plan'),
      el('span', { class: 'muted small', role: 'status' }, 'La préparation continue sur le serveur : une notification vous prévient à la fin, et le lot se reprend depuis la page Publication.')) : null,
    running && progress.step === 'zip' ? el('p', { class: 'muted small' }, 'L’archive est lue puis écrite sur le même partage : le débit dépend du réseau et des disques du NAS. Son .torrent est calculé pendant l’écriture, sans relecture.') : null,
    !running && !failed ? el('p', { class: 'notice ok' }, 'Préparation terminée : vérifiez le résultat de la simulation.') : null,
  ];
}

/** Lot jamais préparé : il est abandonné (archive ou liens partiels compris) et la sélection revient à l'étape Regroupement. */
async function pubRegroup() {
  const lot = PUB.lot;
  try {
    await api('/api/publish/forget', { id: lot.id });
    PUB.selection = new Map(lot.sources.map((source) => [pubKey(source.root, source.path),
      { root: source.root, path: source.path, name: source.path.split('/').pop(), kind: source.is_file ? 'file' : 'dir' }]));
    Object.assign(PUB, { lot: null, grouping: lot.grouping === 'links' ? 'zip' : 'each', name: lot.name, step: 'group' });
    $('pub-wiz-title').textContent = 'Nouvelle publication';
    await pubBrowse(lot.sources[0].root, lot.sources[0].path.split('/').slice(0, -1).join('/'));
    renderPubWizard();
  } catch (error) { pubError(error.message || String(error)); }
}

/** Débit et temps restant d'une étape qui avance en octets (archive). */
function pubRate(progress) {
  const elapsed = (progress.at || 0) - (progress.started || 0);
  // Avancement d'une version antérieure (sans heure de départ), ou relevé trop ancien : pas de débit plutôt qu'un débit faux
  if (!progress.done || !progress.started || elapsed < 3 || elapsed > 7 * 86400 || Date.now() / 1000 - progress.at > 120) return null;
  const rate = progress.done / elapsed;
  const left = Math.max(0, (progress.total - progress.done) / rate);
  return el('span', { class: 'muted small' }, ` · ${fmtSize(rate)}/s · reste ${fmtDuration(left)}`);
}

function pubBackground() {
  closePubWizard();
  toast('info', 'La préparation continue en arrière-plan : une notification vous prévient à la fin.');
}

async function pubRetry() {
  try {
    const { lot, job } = await api('/api/publish/retry', { id: PUB.lot.id });
    PUB.lot = { ...lot, state: lot.items.length ? 'analysing' : 'preparing', busy: true, error: '' };
    followJob(job, () => pubPoll());
    renderPubWizard();
  } catch (error) { pubError(error.message || String(error)); }
}

// ---------------------------------------------------------------------------------------------------------------
//  Étape « Vérification » : titre, catégorie, description, résultat de la simulation
// ---------------------------------------------------------------------------------------------------------------
function pubReviewStep() {
  const lot = PUB.lot;
  const cats = PUB.data.categories || [];
  const ready = lot.items.filter((i) => i.status === 'dry-run').length;
  const fix = lot.items.filter((i) => !PUB_DONE.includes(i.status) && i.status !== 'dry-run').length;
  const sent = lot.items.filter((i) => PUB_DONE.includes(i.status)).length;
  const mark = () => { if (!PUB.dirty) { PUB.dirty = true; pubButtons(); } };
  const ai = PUB.data.ai || {};
  const writing = PUB.describing || lot.busy;
  const rows = lot.items.map((item) => {
    const locked = PUB_DONE.includes(item.status) || writing;
    const [label, kind] = pubResult(item.status);
    const title = el('input', { value: item.title, maxlength: '250', 'aria-label': `Titre de ${item.torrent}`, 'data-key': item.key, 'data-field': 'title', ...(locked ? { disabled: '' } : {}) });
    const category = el('select', { 'aria-label': `Catégorie de ${item.torrent}`, 'data-key': item.key, 'data-field': 'category', ...(locked ? { disabled: '' } : {}) },
      el('option', { value: '' }, 'Automatique'), ...cats.map((c) => el('option', { class: 'no-i18n', value: c.slug || String(c.id) }, c.name)));
    category.value = item.category || '';
    if (item.category && category.value !== item.category) category.append(el('option', { value: item.category, selected: '' }, item.category));
    const description = el('textarea', { rows: '4', maxlength: '20000', 'aria-label': `Description de ${item.torrent}`, 'data-key': item.key, 'data-field': 'description',
      placeholder: 'Vide : description automatique (fiche TMDB ou gabarit). Sinon, 20 caractères au moins.', ...(locked ? { disabled: '' } : {}) });
    description.value = item.description || '';
    for (const field of [title, description]) field.addEventListener('input', mark);
    category.addEventListener('change', () => { pubCapture(); PUB.dirty = true; renderPubWizard(); });
    return el('tr', {},
      el('td', { class: 'pub-title' }, title, el('details', item.described && !PUB_DONE.includes(item.status) ? { open: '' } : {}, el('summary', {}, 'Description'), description,
        ai.enabled && !PUB_DONE.includes(item.status) ? el('button', { class: 'btn sm', type: 'button', 'data-icon': 'pencil', ...(writing ? { disabled: '' } : {}),
          onclick: () => pubDescribe([item.key], true) }, item.description ? 'Rédiger à nouveau avec l’IA' : 'Rédiger avec l’IA') : null,
        item.described ? el('p', { class: 'muted small' }, 'Rédigée par l’IA : relisez-la avant de publier.') : null),
        el('div', { class: 'muted small path no-i18n' }, item.torrent)),
      el('td', { class: 'pub-cat' }, category, pubAttrFields(item, locked, mark)),
      el('td', { class: 'nowrap' }, fmtSize(item.size)),
      el('td', {}, pill(label, kind), item.message && item.status !== 'dry-run' ? el('div', { class: 'muted small' }, item.message) : null));
  });
  return [
    el('p', { class: `notice ${fix ? 'warn' : 'ok'}` }, fix ? `${ready} torrent(s) prêt(s), ${fix} à corriger : une ligne signalée ne part jamais sur le site.`
      : `${ready} torrent(s) prêt(s) : la simulation n’a rien trouvé à redire.`),
    sent ? el('p', { class: 'muted small' }, `${sent} ligne(s) déjà envoyée(s) au site : elles ne se corrigent plus ici.`) : null,
    pubAiBlock(lot, ai, writing),
    el('div', { class: 'table-wrap', tabindex: '0', role: 'region', 'aria-label': 'Torrents du lot' }, el('table', { class: 'pub-review' },
      el('thead', {}, el('tr', {}, el('th', {}, 'Titre'), el('th', {}, 'Catégorie'), el('th', {}, 'Taille'), el('th', {}, 'Simulation'))),
      el('tbody', {}, ...rows))),
    el('p', { class: 'muted small' }, 'Après une correction, « Simuler à nouveau » relance la simulation : veldra-upload revérifie titre, catégorie, attributs et données, sans rien envoyer.'),
  ];
}

/** Saisies en cours de l'étape Vérification (titre, catégorie, description), pour les enregistrer avant une autre opération. */
function pubRows() {
  const rows = {};
  for (const field of $('pub-wiz-body').querySelectorAll('[data-key]')) {
    if (field.disabled) continue;
    const row = rows[field.dataset.key] = rows[field.dataset.key] || { key: field.dataset.key };
    if (field.dataset.field === 'attr') {
      const values = field.tagName === 'SELECT' ? [field.value] : field.checked ? [field.value] : [];
      row.attributes = (row.attributes || []).concat(values.map(Number).filter(Boolean));
    } else {
      row[field.dataset.field] = field.value;
      if (field.dataset.field === 'category') row.attributes = row.attributes || [];   // une catégorie sans attribut les efface
    }
  }
  return Object.values(rows);
}

/** Recopie les saisies en cours dans le lot affiché, pour redessiner l'étape sans les perdre (changement de catégorie). */
function pubCapture() {
  for (const row of pubRows()) Object.assign(PUB.lot.items.find((i) => i.key === row.key) || {}, row);
}

const pubNorm = (text) => String(text || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]/g, '');
const pubCategoryOf = (value) => (PUB.data.categories || []).find((c) => (c.slug || String(c.id)) === value || String(c.id) === value) || null;

/** Valeur proposée d'après le titre : la plus longue contenue dans le titre, sinon la seule qui contienne le titre ; rien si c'est ambigu. */
function pubGuess(group, title) {
  const t = pubNorm(title);
  const inside = group.values.filter((v) => pubNorm(v.name).length >= 2 && t.includes(pubNorm(v.name)));
  if (inside.length) {
    const best = Math.max(...inside.map((v) => pubNorm(v.name).length));
    const longest = inside.filter((v) => pubNorm(v.name).length === best);
    return longest.length === 1 ? longest[0] : null;
  }
  const around = t.length >= 3 ? group.values.filter((v) => pubNorm(v.name).includes(t)) : [];
  return around.length === 1 ? around[0] : null;
}

/** Attributs de la catégorie d'une ligne : les obligatoires d'emblée, les autres repliés (vides : reconnus automatiquement). */
function pubAttrFields(item, locked, mark) {
  const category = pubCategoryOf(item.category);
  const groups = (category && category.groups || []).filter((g) => g.values && g.values.length);
  if (!groups.length) return null;
  const chosen = new Set(item.attributes || []);
  const shared = PUB.lot.items.filter((i) => i.category === item.category && !PUB_DONE.includes(i.status)).length > 1;
  const field = (group) => {
    const picked = group.values.filter((v) => chosen.has(v.id));
    const guess = !picked.length && group.required && !group.multiple && !locked && item.status !== 'dry-run' ? pubGuess(group, item.title) : null;
    if (guess && !PUB.dirty) { PUB.dirty = true; queueMicrotask(pubButtons); }
    const data = { 'data-key': item.key, 'data-field': 'attr', 'data-group': String(group.id ?? group.slug), ...(locked ? { disabled: '' } : {}) };
    // Plusieurs valeurs possibles : des cases à cocher ; une seule : une liste
    const input = group.multiple
      ? el('div', { class: 'pub-checks no-i18n', role: 'group', 'aria-label': group.name }, ...group.values.map((v) => {
        const box = el('input', { type: 'checkbox', value: String(v.id), ...data, ...(chosen.has(v.id) ? { checked: '' } : {}) });
        box.addEventListener('change', mark);
        return el('label', { class: 'check' }, box, v.name);
      }))
      : el('select', { class: 'no-i18n', 'aria-label': group.name, ...data }, el('option', { value: '' }, '—'),
        ...group.values.map((v) => el('option', { value: String(v.id), ...(chosen.has(v.id) || (guess && guess.id === v.id) ? { selected: '' } : {}) }, v.name)));
    if (!group.multiple) input.addEventListener('change', mark);
    const fields = () => (group.multiple ? [...input.querySelectorAll('input')] : [input]);
    const copy = shared && !locked ? el('button', { class: 'btn sm', type: 'button', title: 'Reprendre ce choix sur toutes les lignes de la même catégorie', onclick: () => {
      const values = new Set(fields().filter((f) => f.tagName === 'SELECT' || f.checked).map((f) => f.value));
      for (const other of $('pub-wiz-body').querySelectorAll(`[data-field=attr][data-group="${CSS.escape(data['data-group'])}"]`)) {
        if (fields().includes(other) || other.disabled || pubCategoryOf(PUB.lot.items.find((i) => i.key === other.dataset.key)?.category) !== category) continue;
        if (other.tagName === 'SELECT') other.value = [...values][0] || '';
        else other.checked = values.has(other.value);
      }
      mark();
      toast('ok', 'Valeur reprise sur les lignes de la même catégorie.');
    } }, 'Appliquer partout') : null;
    return el('div', { class: 'pub-attr' }, group.multiple
      ? el('div', { class: 'pub-attr-name' }, el('span', { class: 'no-i18n' }, group.name), group.required ? ' *' : '', el('span', { class: 'muted small' }, ' · plusieurs choix possibles'))
      : el('label', {}, el('span', {}, el('span', { class: 'no-i18n' }, group.name), group.required ? ' *' : ''), input), group.multiple ? input : null,
      guess ? el('span', { class: 'muted small' }, 'Proposé d’après le titre') : null, copy);
  };
  const required = groups.filter((g) => g.required);
  const optional = groups.filter((g) => !g.required);
  return el('div', { class: 'pub-attrs' }, ...required.map(field),
    optional.length ? el('details', {}, el('summary', {}, 'Autres attributs'), el('p', { class: 'muted small' }, 'Vides : reconnus automatiquement (nom, NFO, MediaInfo).'), ...optional.map(field)) : null,
    required.length ? el('p', { class: 'muted small' }, '* exigé par le site pour cette catégorie') : null);
}

function pubAiBlock(lot, ai, writing) {
  if (!ai.enabled) {
    return el('p', { class: 'muted small' }, 'Pour faire rédiger les descriptions par l’IA, activez le connecteur Ollama dans ',
      el('a', { href: '#settings', onclick: closePubWizard }, 'Paramètres'), '.');
  }
  const progress = lot.progress || {};
  if (writing && progress.step === 'describe') {
    return el('p', { class: 'notice info', role: 'status' }, el('span', { class: 'spinner', 'aria-hidden': 'true' }),
      ` Rédaction en cours : ${Math.min(progress.done + 1, progress.total)} / ${progress.total}`, el('span', { class: 'no-i18n' }, progress.text ? ` · ${progress.text}` : ''));
  }
  const empty = lot.items.filter((i) => !PUB_DONE.includes(i.status) && !i.description).length;
  return el('div', { class: 'pub-ai' },
    el('button', { class: 'btn', type: 'button', 'data-icon': 'pencil', ...(empty && !writing ? {} : { disabled: '' }), onclick: () => pubDescribe(null, false) },
      'Rédiger les descriptions vides avec l’IA'),
    el('span', { class: 'muted small' }, 'Titre, catégorie, liste des fichiers et NFO partent vers votre serveur Ollama (modèle ', el('span', { class: 'no-i18n' }, ai.model),
      ') ; aucun chemin du serveur ni nom de tracker. Comptez de quelques secondes à quelques minutes par torrent.'));
}

async function pubDescribe(keys, overwrite) {
  PUB.describing = true;
  pubButtons();
  try {
    const { lot, job } = await api('/api/publish/describe', { id: PUB.lot.id, rows: pubRows(), keys: keys || [], overwrite });
    PUB.lot = { ...lot, busy: true, progress: { step: 'describe', done: 0, total: keys ? keys.length : lot.items.filter((i) => !PUB_DONE.includes(i.status) && !i.description).length } };
    renderPubWizard();
    followJob(job, async (done) => {
      PUB.describing = false;
      try {
        PUB.lot = await api(`/api/publish/lot?id=${encodeURIComponent(PUB.lot.id)}`);
        PUB.busy = PUB.lot.busy;
        PUB.dirty = PUB.dirty || PUB.lot.needs_analysis;
        if (done.state === 'ok') toast('ok', 'Descriptions rédigées : relisez-les, puis simulez à nouveau.');
        else pubError(pubJobError(done));
      } catch (error) { PUB.busy = false; pubError(error.message || String(error)); }
      if (PUB.step === 'review') renderPubWizard();
    });
  } catch (error) { PUB.describing = false; pubError(error.message || String(error)); renderPubWizard(); }
}

/** Dernière ligne « Erreur : … » du journal d'une tâche, pour l'afficher dans l'assistant plutôt que seulement dans le tiroir. */
function pubJobError(job) {
  const line = String(job.log || '').split('\n').reverse().find((l) => l.startsWith('Erreur : '));
  return line ? line.slice('Erreur : '.length) : 'La rédaction a échoué : le journal de la tâche donne le détail.';
}

async function pubResimulate() {
  PUB.busy = true;
  pubButtons();
  try {
    const { lot, job } = await api('/api/publish/edit', { id: PUB.lot.id, rows: pubRows() });
    PUB.lot = { ...lot, state: 'analysing', busy: true, progress: { step: 'analyse' } };
    PUB.dirty = false;
    PUB.step = 'prepare';
    followJob(job, () => pubPoll());
    renderPubWizard();
  } finally { PUB.busy = false; pubButtons(); }
}

// ---------------------------------------------------------------------------------------------------------------
//  Étape « Publication » : confirmation, envoi, résultats et mise en seed
// ---------------------------------------------------------------------------------------------------------------
function pubSendStep() {
  const lot = PUB.lot;
  const data = PUB.data;
  if (lot.state === 'sending' || lot.published || lot.state === 'sent') return pubResults();
  const ready = lot.items.filter((i) => i.status === 'dry-run');
  const left = lot.items.length - ready.length;
  const seed = el('input', { type: 'checkbox', ...(PUB.seedAfter ? { checked: '' } : {}) });
  seed.addEventListener('change', () => { PUB.seedAfter = seed.checked; });
  return [
    el('dl', { class: 'kv' },
      el('dt', {}, 'Site'), el('dd', {}, data.settings.base_url),
      el('dt', {}, 'Compte'), el('dd', {}, data.account.username || '-'),
      el('dt', {}, 'Torrents à publier'), el('dd', {}, String(ready.length)),
      left ? el('dt', {}, 'Lignes laissées de côté') : null, left ? el('dd', {}, String(left)) : null),
    el('ul', { class: 'pub-picked' }, ...ready.map((i) => el('li', {}, icon('send'), el('span', { class: 'path no-i18n' }, i.title), el('span', { class: 'muted small nowrap' }, fmtSize(i.size))))),
    el('label', { class: 'check' }, seed, 'Mettre en seed dans qBittorrent après la publication'),
    el('p', { class: 'muted small' }, 'qBittorrent vérifie les fichiers en place puis les partage, sans rien télécharger. Le tracker ne valide une publication en attente qu’une fois le torrent en seed.'),
    data.account.can_upload ? null : el('p', { class: 'notice warn' }, `Ce compte ne peut pas encore publier : ${data.account.blocked || 'droit de publication manquant'}.`),
    el('p', { class: 'notice warn' }, 'La publication est définitive : chaque torrent part sur le site avec votre compte.'),
  ];
}

function pubSend() {
  const count = PUB.lot.items.filter((i) => i.status === 'dry-run').length;
  ask({ title: 'Publier', message: `${count} torrent(s) partent sur ${PUB.data.settings.base_url} avec le compte ${PUB.data.account.username}.`, confirm: 'Publier' })
    .then(async (yes) => {
      if (!yes) return;
      PUB.busy = true;
      pubButtons();
      try {
        const { job } = await api('/api/publish/send', { id: PUB.lot.id, seed: PUB.seedAfter });
        PUB.lot = { ...PUB.lot, state: 'sending', busy: true };
        followJob(job, () => pubPoll());
        renderPubWizard();
      } catch (error) { pubError(error.message || String(error)); } finally { PUB.busy = false; pubButtons(); }
    });
}

function pubSeedText(item) {
  if (item.qbit) return `${item.qbit.state}${item.qbit.progress < 100 ? ` · ${fmtPercent(item.qbit.progress)}` : ''}`;
  return item.seed || '-';
}

function pubResults() {
  const lot = PUB.lot;
  const sending = lot.state === 'sending' || lot.busy;
  const rows = lot.items.map((item) => {
    const [label, kind] = pubResult(item.status);
    const canSeed = !sending && (PUB_SEEDABLE.includes(item.status) || item.status === 'uncertain') && (!item.seed || item.seed.startsWith('échec'));
    return el('tr', {},
      el('td', { class: 'path no-i18n' }, item.title),
      el('td', {}, pill(label, kind), item.message && !PUB_SEEDABLE.includes(item.status) ? el('div', { class: 'muted small' }, item.message) : null),
      el('td', { class: 'nowrap' }, item.site_id || '-'),
      el('td', { class: 'nowrap' }, pubSeedText(item)),
      el('td', { class: 'nowrap' }, canSeed ? el('button', { class: 'btn sm', type: 'button', onclick: (event) => pubSeed(event, item) }, 'Mettre en seed') : null));
  });
  const left = lot.items.filter((i) => !PUB_DONE.includes(i.status)).length;
  return [
    sending ? el('p', { class: 'notice info', role: 'status' }, el('span', { class: 'spinner', 'aria-hidden': 'true' }), ' Publication en cours : une pause de quelques secondes sépare deux envois, comme le demande le site.')
      : el('p', { class: `notice ${lot.published ? 'ok' : 'warn'}` }, lot.published ? `${lot.published} torrent(s) publié(s). Un torrent « en attente de validation » est validé par l’équipe du site une fois en seed.` : 'Aucun torrent publié : voyez le détail de chaque ligne.'),
    lot.error ? el('p', { class: 'notice err' }, lot.error) : null,
    el('div', { class: 'table-wrap', tabindex: '0', role: 'region', 'aria-label': 'Résultat de la publication' }, el('table', {},
      el('thead', {}, el('tr', {}, el('th', {}, 'Titre'), el('th', {}, 'Résultat'), el('th', {}, 'N° sur le site'), el('th', {}, 'qBittorrent'), el('th', {}, ''))),
      el('tbody', {}, ...rows))),
    !sending && left ? el('div', { class: 'row' }, el('span', { class: 'muted small' }, `${left} ligne(s) non publiée(s).`),
      el('button', { class: 'btn sm', type: 'button', onclick: () => { PUB.step = 'review'; renderPubWizard(); } }, 'Corriger les lignes restantes')) : null,
  ];
}

async function pubSeed(event, item) {
  event.currentTarget.disabled = true;
  try {
    PUB.lot = { ...(await api('/api/publish/seed', { id: PUB.lot.id, keys: [item.key] })), busy: false };
    const line = PUB.lot.items.find((i) => i.key === item.key);
    if (line && line.seed.startsWith('échec')) toast('warn', line.seed); else toast('ok', 'Torrent ajouté à qBittorrent : il vérifie les fichiers puis les partage.');
    renderPubWizard();
  } catch (error) { showError(error); event.currentTarget.disabled = false; }
}

// ---------------------------------------------------------------------------------------------------------------
//  Branchements
// ---------------------------------------------------------------------------------------------------------------
function initPublication() {
  $('pub-new').addEventListener('click', () => openPubWizard().catch(showError));
  $('pub-refresh').addEventListener('click', () => loadPublication().catch(showError));
  $('pub-token-form').addEventListener('submit', savePubToken);
  $('pub-token-remove').addEventListener('click', removePubToken);
  $('pub-settings-form').addEventListener('submit', savePubSettings);
  $('pub-tool-check').addEventListener('click', checkPubTool);
  $('pub-tool-update').addEventListener('click', updatePubTool);
  $('pub-tool-revert').addEventListener('click', revertPubTool);
  $('pub-tool-auto').addEventListener('change', savePubToolAuto);
  $('pub-wiz-next').addEventListener('click', pubNext);
  $('pub-wiz-back').addEventListener('click', pubBack);
  $('pub-wiz-close').addEventListener('click', closePubWizard);
  $('pub-wizard').addEventListener('close', () => {
    clearInterval(PUB.timer);
    PUB.timer = null;
    if (location.hash === '#publication') loadPublication().catch(() => {});
  });
}
