const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const API = (window.NEUROUTE_API || 'http://localhost:8000').replace(/\/$/, '');

const modal = $('#loginModal'), workspace = $('#workspace');
let authMode = 'login';
let conversations = [];
let activeConversationId = null;
const token = () => localStorage.getItem('neuroroute_token');
function authHeaders(extra = {}) { return { ...extra, ...(token() ? { Authorization: `Bearer ${token()}` } : {}) }; }
function openLogin(mode = 'login') { modal.classList.remove('hidden'); setAuthMode(mode); }
function closeLogin() { modal.classList.add('hidden'); }
function setAuthMode(mode) {
  authMode = mode;
  const signup = mode === 'signup';
  $('#authTitle').textContent = signup ? 'Create your account' : 'Welcome back';
  $('#authDescription').textContent = signup ? 'Create a secure account for your UNIO workspace.' : 'Log in to your UNIO account.';
  $('#showSignup').classList.toggle('active', signup); $('#showLogin').classList.toggle('active', !signup);
  $('#nameFields').classList.toggle('hidden', !signup); $('#repeatField').classList.toggle('hidden', !signup);
  $('#passwordRules').classList.toggle('hidden', !signup);
  $('#firstName').required = signup; $('#lastName').required = signup; $('#repeatPassword').required = signup;
  $('#password').autocomplete = signup ? 'new-password' : 'current-password';
  $('#authSubmit').innerHTML = signup ? 'Create account <span>?</span>' : 'Log in <span>?</span>';
  $('#authError').classList.add('hidden');
}
$('#showLogin').addEventListener('click', () => setAuthMode('login'));
$('#showSignup').addEventListener('click', () => setAuthMode('signup'));
['#navLogin', '#heroLogin', '#bottomLogin'].forEach(s => $(s).addEventListener('click', () => openLogin('login')));
$$('[data-close]').forEach(x => x.addEventListener('click', closeLogin));
function enterWorkspace(user) {
  localStorage.setItem('neuroroute_user', JSON.stringify(user));
  loadConversations(user.email);
  $('#userEmail').textContent = `${user.first_name} ${user.last_name}`;
  $('#userInitial').textContent = user.first_name[0]?.toUpperCase() || 'U';
  closeLogin(); workspace.classList.remove('hidden'); document.body.style.overflow = 'hidden'; showTab('chat');
}
$('#loginForm').addEventListener('submit', async e => {
  e.preventDefault();
  const error = $('#authError'); error.classList.add('hidden');
  const body = { email: $('#email').value.trim(), password: $('#password').value };
  if (authMode === 'signup') Object.assign(body, { first_name: $('#firstName').value.trim(), last_name: $('#lastName').value.trim(), repeat_password: $('#repeatPassword').value });
  const submit = $('#authSubmit'); submit.disabled = true;
  try {
    const response = await fetch(`${API}/api/auth/${authMode}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || `Authentication failed (${response.status})`);
    localStorage.setItem('neuroroute_token', data.token); enterWorkspace(data.user);
  } catch (err) {
    error.textContent = explainNetworkError(err); error.classList.remove('hidden');
  } finally { submit.disabled = false; }
});
async function restoreSession() {
  if (!token()) return;
  try {
    const response = await fetch(`${API}/api/auth/me`, { headers: authHeaders() });
    if (!response.ok) throw new Error('Session expired');
    enterWorkspace(await response.json());
  } catch { localStorage.removeItem('neuroroute_token'); localStorage.removeItem('neuroroute_user'); }
}
restoreSession();
async function leaveWorkspace() {
  try { if (token()) await fetch(`${API}/api/auth/logout`, { method: 'POST', headers: authHeaders() }); } catch {}
  localStorage.removeItem('neuroroute_token'); localStorage.removeItem('neuroroute_user');
  workspace.classList.add('hidden'); document.body.style.overflow = ''; window.scrollTo(0, 0);
}
$('#logout').addEventListener('click', leaveWorkspace); $('#toHome').addEventListener('click', leaveWorkspace);
function showTab() { $('#workspaceTitle').textContent = conversations.find(c => c.id === activeConversationId)?.title || 'New chat'; }
$$('.suggestions button').forEach(b => b.addEventListener('click', () => { $('#prompt').value = b.textContent; $('#prompt').focus(); }));

function toast(text, error = false) {
  const el = document.createElement('div'); el.className = 'toast' + (error ? ' error' : ''); el.textContent = text;
  document.body.append(el); setTimeout(() => el.remove(), 3500);
}
function explainNetworkError(error) {
  if (error instanceof TypeError && /fetch/i.test(error.message)) {
    return `Cannot reach the UNIO API at ${API}. Check that the backend is running and that this page is opened on the same computer.`;
  }
  return error.message;
}
function addMessage(text, cls, tag = '') {
  const el = document.createElement('div'); el.className = 'message ' + cls;
  const body = document.createElement('div'); body.textContent = text; el.append(body);
  if (tag) { const sm = document.createElement('small'); sm.textContent = tag; el.append(sm); }
  $('#messages').append(el); el.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); saveConversation(); return el;
}
function showTrace(data) {
  const nodes = Array.isArray(data.trace) ? data.trace : [];
  const details = $('#traceNodes'); details.replaceChildren();
  if (!nodes.length) {
    const p = document.createElement('p'); p.className = 'admin-note'; p.textContent = 'The API returned no execution trace.'; details.append(p);
  }
  for (const node of nodes) {
    const row = document.createElement('div'); row.className = 'trace-node';
    const icon = document.createElement('span'); icon.textContent = node.status === 'ok' ? '✓' : '!';
    const content = document.createElement('div');
    const title = document.createElement('b'); title.textContent = node.node || node.type || 'Execution step';
    const sub = document.createElement('small');
    sub.textContent = [node.task, node.tier, node.model, node.provider, node.verdict, node.matches == null ? '' : `${node.matches} matches`, node.score == null ? '' : `route score ${node.score}`, node.reason, node.status].filter(Boolean).join(' · ');
    content.append(title, sub); row.append(icon, content);
    if (node.latency_ms != null) { const time = document.createElement('em'); time.textContent = `${node.latency_ms} ms`; row.append(time); }
    details.append(row);
  }
  const route = nodes.find(node => node.node === 'route');
  const comparison = $('#modelComparison'); comparison.replaceChildren();
  if (route) {
    comparison.classList.remove('hidden');
    const heading = document.createElement('h4'); heading.textContent = 'Why this model won'; comparison.append(heading);
    const note = document.createElement('p'); note.className = 'comparison-note';
    note.textContent = route.comparison_note || 'Scores are routing heuristics, not measured answer quality.'; comparison.append(note);
    const ranked = route.alternatives || [];
    const eligibleRanked = route.eligible_alternatives || ranked.filter(option => option.eligible);
    if (eligibleRanked.length > 1) {
      const margin = document.createElement('p'); margin.className = 'comparison-margin';
      const delta = Number(eligibleRanked[0].route_score_percent) - Number(eligibleRanked[1].route_score_percent);
      margin.textContent = `Route-score lead over the next eligible model: ${delta.toFixed(1)} points.`; comparison.append(margin);
    }
    const list = document.createElement('div'); list.className = 'model-comparison-list';
    for (const option of ranked) {
      const card = document.createElement('article'); card.className = 'model-comparison-card' + (option.selected ? ' selected' : '');
      const title = document.createElement('b'); title.textContent = `${option.provider} · ${option.model}`;
      const badge = document.createElement('span'); badge.className = 'comparison-badge'; badge.textContent = option.selected ? 'USED' : option.eligible ? `${option.variant} option` : 'HYPOTHETICAL';
      const row = document.createElement('div'); row.className = 'comparison-values';
      const score = document.createElement('span'); score.textContent = `${option.eligible ? 'Route score' : 'Hypothetical route score'} ${Number(option.route_score_percent).toFixed(1)}/100`;
      const confidence = document.createElement('span'); confidence.textContent = `Uncalibrated heuristic confidence estimate ${Number(option.heuristic_confidence_percent).toFixed(1)}%`;
      const latency = document.createElement('span'); latency.textContent = `Latency ${option.estimated_latency_ms} ms (${option.latency_basis})`;
      const cost = document.createElement('span'); cost.textContent = option.estimated_cost_usd == null ? 'Estimated cost unknown' : `Estimated cost $${Number(option.estimated_cost_usd).toFixed(6)}`;
      row.append(score, confidence, latency, cost); card.append(title, badge, row);
      if (!option.eligible) { const reason = document.createElement('small'); reason.className = 'comparison-blocked'; reason.textContent = option.blocked_reason || 'Not called because this provider is disabled.'; card.append(reason); }
      list.append(card);
    }
    comparison.append(list);
    for (const blocked of route.unavailable_providers || []) {
      const item = document.createElement('p'); item.className = 'comparison-blocked'; item.textContent = `${blocked.provider} not scored: ${blocked.reason}`; comparison.append(item);
    }
    const why = document.createElement('p'); why.className = 'comparison-why'; why.textContent = route.reason || ''; comparison.append(why);
  } else {
    comparison.classList.add('hidden');
  }
  $('#traceModel').textContent = `${data.model || 'Unknown model'} · ${data.provider || 'Unknown provider'}`;
  $('#traceConfidence').textContent = Number.isFinite(Number(data.confidence)) ? Number(data.confidence).toFixed(2) : 'Unavailable';
  const sourceList = $('#sources'); sourceList.replaceChildren();
  const label = document.createElement('div'); label.className = 'eyebrow'; label.textContent = 'SOURCES'; sourceList.append(label);
  if (data.sources?.length) {
    data.sources.forEach(s => { const p = document.createElement('p'); p.textContent = `${s.document || 'Document'}${s.page ? ` · page ${s.page}` : ''}: ${s.snippet || ''}`; sourceList.append(p); });
  } else { const p = document.createElement('p'); p.textContent = 'No document source was returned for this answer.'; sourceList.append(p); }
  $('#traceDecision').textContent = `Decision: ${data.decision || 'unknown'}`;
}

const fileInput = $('#fileInput');
fileInput.addEventListener('change', () => { $('#fileName').textContent = fileInput.files[0]?.name || ''; });
$('#promptForm').addEventListener('submit', async e => {
  e.preventDefault();
  const input = $('#prompt'), question = input.value.trim(), file = fileInput.files[0];
  if (!question) return;
  const chat = conversations.find(c => c.id === activeConversationId);
  if (chat && chat.title === 'New chat') chat.title = question.slice(0, 48) + (question.length > 48 ? '…' : '');
  showTab();
  addMessage(question + (file ? `\n[Attached PDF: ${file.name}]` : ''), 'user'); input.value = '';
  $('.welcome-card').classList.add('hidden'); $('#traceEmpty').classList.add('hidden'); $('#traceContent').classList.remove('hidden');
  $('#traceNodes').replaceChildren(); $('#traceModel').textContent = 'Request in progress…'; $('#traceConfidence').textContent = '—';
  const pending = addMessage('Working on it…', 'assistant', 'UNIO · request in progress');
  const send = $('#promptForm button[type="submit"]'); send.disabled = true;
  try {
    if (file) {
      if (!file.name.toLowerCase().endsWith('.pdf')) throw new Error('Only PDF uploads are supported by the backend.');
      const fd = new FormData(); fd.append('file', file);
      const uploaded = await fetch(`${API}/api/documents`, { method: 'POST', headers: authHeaders(), body: fd });
      const result = await uploaded.json();
      if (!uploaded.ok) throw new Error(result.detail || `Upload failed (${uploaded.status})`);
      $('#fileName').textContent = result.indexed ? `${result.name} · indexed (${result.chunks} text chunks)` : `${result.name} · no extractable text found`;
    }
    const routedPrompt = file ? `According to the uploaded document: ${question}` : question;
    const response = await fetch(`${API}/api/query`, { method: 'POST', headers: authHeaders({ 'Content-Type': 'application/json' }), body: JSON.stringify({ prompt: routedPrompt }) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || `Request failed (${response.status})`);
    pending.firstChild.textContent = data.answer || 'The API returned an empty answer.';
    pending.querySelector('small').textContent = `${data.model || 'Model unavailable'} · ${data.provider || 'Provider unavailable'} · heuristic confidence ${Number(data.confidence).toFixed(2)} · ${data.decision || 'unknown'}`;
    showTrace(data); saveConversation();
    if (data.decision === 'abstain') toast('UNIO abstained. Review an authoritative source.', true);
    if (file) { fileInput.value = ''; }
  } catch (err) {
    const message = explainNetworkError(err);
    pending.firstChild.textContent = `Request failed: ${message}`; pending.querySelector('small').textContent = 'No answer was generated.';
    $('#traceModel').textContent = 'Request failed'; $('#traceConfidence').textContent = 'Unavailable';
    toast(message, true); saveConversation();
  } finally { send.disabled = false; }
});

function historyKey(email) { return `unio_chats_${email.toLowerCase()}`; }
function loadConversations(email) {
  try { conversations = JSON.parse(localStorage.getItem(historyKey(email)) || '[]'); } catch { conversations = []; }
  activeConversationId = null; renderHistory(); startConversation();
}
function renderHistory() {
  const list = $('#chatHistory'); list.replaceChildren();
  for (const chat of [...conversations].reverse()) {
    const button = document.createElement('button'); button.className = 'history-item' + (chat.id === activeConversationId ? ' active' : '');
    button.textContent = chat.title || 'New chat'; button.title = button.textContent;
    button.addEventListener('click', () => openConversation(chat.id)); list.append(button);
  }
}
function saveConversation() {
  if (!activeConversationId) return;
  const chat = conversations.find(c => c.id === activeConversationId); if (!chat) return;
  chat.messages = [...$('#messages').children].map(el => ({ text: el.firstChild?.textContent || '', cls: el.classList.contains('user') ? 'user' : 'assistant', tag: el.querySelector('small')?.textContent || '' }));
  const user = JSON.parse(localStorage.getItem('neuroroute_user') || '{}');
  localStorage.setItem(historyKey(user.email || 'guest'), JSON.stringify(conversations)); renderHistory();
}
function startConversation() {
  activeConversationId = crypto.randomUUID();
  conversations.push({ id: activeConversationId, title: 'New chat', messages: [] });
  $('#messages').replaceChildren(); $('.welcome-card').classList.remove('hidden');
  $('#traceEmpty').classList.remove('hidden'); $('#traceContent').classList.add('hidden');
  $('#fileInput').value = ''; $('#fileName').textContent = ''; $('#prompt').value = '';
  showTab(); saveConversation();
}
function openConversation(id) {
  const chat = conversations.find(c => c.id === id); if (!chat) return;
  activeConversationId = id; $('#messages').replaceChildren();
  for (const message of chat.messages || []) {
    const el = document.createElement('div'); el.className = `message ${message.cls}`;
    const body = document.createElement('div'); body.textContent = message.text; el.append(body);
    if (message.tag) { const tag = document.createElement('small'); tag.textContent = message.tag; el.append(tag); }
    $('#messages').append(el);
  }
  $('.welcome-card').classList.toggle('hidden', !!chat.messages?.length); showTab(); renderHistory();
}
$('#newChat').addEventListener('click', startConversation);
$('#openModels').addEventListener('click', () => $('#modelsModal').classList.remove('hidden'));
$$('[data-model-close]').forEach(el => el.addEventListener('click', () => $('#modelsModal').classList.add('hidden')));
$('#modelForm').addEventListener('submit', e => { e.preventDefault(); toast('Add this provider to backend configuration before routing can use it. API keys are not stored in this browser.', true); $('#modelsModal').classList.add('hidden'); });
async function loadModelCatalog() {
  const grid = $('#modelCatalog'), note = $('#modelCatalogNote');
  try {
    const response = await fetch(`${API}/api/routing/options`); const data = await response.json();
    if (!response.ok) throw new Error(data.detail || `Request failed (${response.status})`);
    grid.replaceChildren();
    const items = [...(data.models || []), ...(data.hypothetical_models || [])];
    for (const item of items) {
      const card = document.createElement('article'); card.className = 'model-card';
      const head = document.createElement('div'); head.className = 'model-card-head';
      const icon = document.createElement('span'); icon.className = 'model-icon'; icon.textContent = item.provider === 'Gemini' ? 'G' : 'K';
      const variant = document.createElement('span'); variant.className = 'role'; variant.textContent = `${item.provider.toUpperCase()} · ${item.eligible ? item.variant.toUpperCase() : 'DISABLED'}`;
      head.append(icon, variant);
      const title = document.createElement('h3'); title.textContent = item.model;
      const desc = document.createElement('p'); desc.textContent = item.eligible ? `Task fit prior: ${item.task_fit_prior}. Selection also considers prompt type, output budget, estimated token cost, and response time.` : `Key detected, but not eligible for live routing. ${data.providers?.[item.provider]?.reason || 'Provider is disabled.'}`;
      card.append(head, title, desc); grid.append(card);
    }
    if (!grid.children.length) { const p = document.createElement('p'); p.className = 'admin-note'; p.textContent = 'No supported provider keys are configured.'; grid.append(p); }
    note.textContent = data.note || '';
  } catch (err) {
    grid.replaceChildren(); const p = document.createElement('p'); p.className = 'admin-note'; p.textContent = `Could not load provider options: ${explainNetworkError(err)}`; grid.append(p);
  }
}
loadModelCatalog();

document.addEventListener('keydown', e => { if (e.key === 'Escape') closeLogin(); });

