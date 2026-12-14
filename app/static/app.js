"use strict";
const $ = id => document.getElementById(id);
const labels = {
  platform: "Площадка",
  object: "Объект",
  rights: "Основание прав",
  placement: "Способ размещения",
  demands: "Требования",
  event_date: "Дата события"
};
const statuses = {
  queued: "В ОЧЕРЕДИ",
  running: "В РАБОТЕ",
  completed: "РАЗБОР ЗАВЕРШЁН",
  needs_clarification: "НУЖНЫ УТОЧНЕНИЯ",
  failed: "ОШИБКА",
  cancelled: "ОСТАНОВЛЕНО"
};
let config = {},
  currentId = null,
  lastRendered = "",
  submission = null;
let revisionParent = null;
let submittingIntake = false;
let uploadingDocuments = false;
let uploadController = null;

function updateSubmitState() {
  $('submit').disabled = submittingIntake || uploadingDocuments;
}

function cancelDocumentUpload() {
  uploadController?.abort();
  uploadController = null;
  uploadingDocuments = false;
  $('upload-progress').hidden = true;
  updateSubmitState();
}

function updateCounter() {
  $('narrative-count').textContent = $('narrative').value.length.toLocaleString('ru-RU') + ' / 12 000';
}

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

// Known local assets only. Model/user text remains textContent, never HTML.
function appendMarketplaceText(node, value) {
  const text = String(value || '');
  const icons = [];
  if (/ozon|озон/i.test(text)) icons.push(['ozon', 30]);
  if (/wildberries|вайлдберриз|вилдберриз|(?:^|[^\p{L}\p{N}_])(?:wb|вб)(?:$|[^\p{L}\p{N}_])/iu.test(text)) icons.push(['wildberries', 23]);
  for (const [name, width] of icons) {
    const icon = el('img'); icon.src = '/static/brands/' + name + '.svg';
    icon.alt = ''; icon.width = width; icon.height = 20; icon.className = 'marketplace-icon';
    icon.setAttribute('aria-hidden', 'true'); node.append(icon);
  }
  node.append(document.createTextNode(text));
}

function showError(error) {
  $('error').textContent = error.message || String(error);
  $('error').hidden = false;
}

function clearError() {
  $('error').hidden = true;
}
async function api(path, options = {}) {
  const r = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {})
    }
  });
  const value = await r.json();
  if (!r.ok) {
    const error = new Error(typeof value.detail === 'string' ? value.detail : 'Проверьте поля: ' + JSON.stringify(value.detail));
    error.status = r.status;
    throw error;
  }
  return value;
}

function modeNote() {
  const online = $('mode').value !== 'demo';
  $('consent-wrap').hidden = !online;
  $('consent').required = online;
  $('mode-note').textContent = online ? (config.yandex_ready ? 'Все этапы анализа через YandexGPT Pro 5.1. Требуется согласие на облачную обработку.' : 'YandexGPT пока не настроен. Проверьте ключ, каталог и URI модели в .env.') : 'Учебный режим по правилам. Модель и внешние судебные источники не вызываются.';
}

function addDocument(name = '', text = '', origin = null) {
  if ($('documents').children.length >= 6) throw new Error('Можно добавить не более 6 текстов');
  const box = el('div', undefined, 'document'),
    remove = el('button', 'Удалить', 'remove');
  remove.type = 'button';
  remove.onclick = () => box.remove();
  const nameInput = el('input');
  nameInput.value = name.slice(0, 120);
  nameInput.placeholder = 'Название документа';
  nameInput.maxLength = 120;
  nameInput.required = true;
  nameInput.setAttribute('aria-label', 'Название документа');
  const body = el('textarea');
  body.value = text;
  body.rows = 4;
  body.maxLength = 12000;
  body.required = true;
  body.placeholder = 'Вставьте текст документа';
  body.setAttribute('aria-label', 'Текст документа');
  box.append(remove, nameInput, body);
  box.documentOrigin = origin ? {...origin} : null;
  if (origin?.excerpt || origin?.extraction_incomplete) {
    const note = el('p', 'Анализируется выбранный фрагмент. Остальная часть документа не исследуется.', 'notice warn');
    const label = el('label', undefined, 'checkbox');
    const reviewed = el('input');
    reviewed.type = 'checkbox';
    reviewed.required = true;
    reviewed.setAttribute('aria-label', 'Подтверждаю выбор фрагмента документа');
    reviewed.onchange = () => { box.documentOrigin.reviewed = reviewed.checked; };
    box.documentOrigin.reviewed = false;
    label.append(reviewed, document.createTextNode('Я сверил фрагмент с оригиналом и понимаю ограничение исследования'));
    box.append(note, label);
  }
  body.oninput = () => body.setCustomValidity(body.value.length > 12000 ? 'Не более 12 000 символов в выбранном фрагменте' : '');
  body.oninput();
  $('documents').append(box);
  return box;
}

function loadSample(sample) {
  cancelDocumentUpload();
  revisionParent = null;
  $('revision-notice').hidden = true;
  $('revision-answers').replaceChildren();
  $('title').value = sample.title;
  $('narrative').value = sample.narrative;
  $('role').value = sample.role;
  $('mode').value = 'demo';
  $('consent').checked = false;
  $('documents').replaceChildren();
  sample.documents.forEach(d => addDocument(d.name, d.text, d.origin));
  modeNote();
  updateCounter();
}
function modeLabel(mode) {
  return mode === 'demo' ? 'ДЕМОНСТРАЦИЯ' : mode === 'yandex' ? 'YandexGPT' : 'АРХИВ';
}
function currentMode(mode) {
  return mode === 'demo' || mode === 'yandex';
}

async function history() {
  const runs = await api('/api/runs');
  $('history').replaceChildren();
  $('history-count').textContent = runs.length;
  if (!runs.length) $('history').append(el('p', 'Здесь появятся ваши исследования', 'history-empty'));
  for (const run of runs) {
    const b = el('button', run.title);
    b.append(el('small', statuses[run.status] + ' · ' + modeLabel(run.mode)));
    b.onclick = () => selectRun(run.id);
    b.classList.toggle('selected', run.id === currentId);
    $('history').append(b);
  }
}

function render(run) {
  document.querySelector('.output-panel').setAttribute('aria-busy', String(['queued', 'running'].includes(run.status)));
  $('empty').hidden = true;
  $('result').hidden = false;
  $('run-actions').hidden = false;
  $('trace-wrap').hidden = false;
  $('run-status').textContent = run.result?.search?.status === 'partial' ? 'ЧАСТИЧНЫЙ РЕЗУЛЬТАТ' : statuses[run.status];
  if (run.result?.search?.coverage?.source === 'local' && !run.result.search.cases?.length) {
    $('run-status').textContent = 'НЕТ ДАННЫХ ДЛЯ ПОИСКА';
  }
  $('export').href = '/api/runs/' + run.id + '/export';
  $('retry').hidden = run.status !== 'failed' || !currentMode(run.payload.mode);
  $('cancel').hidden = !['queued', 'running'].includes(run.status);
  $('resume').hidden = !['cancelled', 'failed'].includes(run.status) || !currentMode(run.payload.mode);
  const box = $('result');
  box.replaceChildren();
  box.append(el('h3', run.payload.title, 'result-heading'));
  box.append(el('div', (run.payload.mode === 'demo' ? 'ДЕМОНСТРАЦИЯ БЕЗ МОДЕЛИ' : modeLabel(run.payload.mode)) + ' · Попытка ' + run.attempts, 'run-meta'));
  const excerpts = run.payload.documents.filter(d => d.origin?.excerpt || d.origin?.extraction_incomplete);
  if (excerpts.length) box.append(el('p', 'Ограниченный объём входных документов: ' + excerpts.map(d => d.name).join(', ') + '. Исследованы только переданные фрагменты.', 'notice warn'));
  for (const doc of run.payload.documents) {
    if (doc.origin?.original_sha256) {
      const link = el('a', 'Оригинал: ' + doc.name + ' ↗');
      link.href = '/api/documents/' + doc.origin.original_sha256 + '/original';
      link.target = '_blank'; link.rel = 'noopener noreferrer';
      box.append(link);
    }
  }
  if (run.parent_id) box.append(el('div', 'Новая версия. Исходный запуск и его материалы сохранены.', 'run-meta'));
  if (run.payload.revision_note) box.append(el('p', run.payload.revision_note, 'hint'));
  if (run.status === 'cancelled') box.append(el('p', 'Исследование остановлено. Сохранённые этапы можно продолжить.', 'notice warn'));
  if (!currentMode(run.payload.mode)) box.append(el('p', 'Архивный режим. Создайте новую версию с новым согласием для повторного исследования.', 'notice warn'));
  if (run.error) box.append(el('p', run.error, 'notice fail'));
  if (['queued', 'running'].includes(run.status)) {
    const p = el('p', undefined, 'notice');
    p.append(el('span', undefined, 'spinner'), document.createTextNode('Исследование выполняется. Текущий агент и его действия показаны в панели этапов выше.'));
    box.append(p);
    return;
  }
  if (!run.result) return;
  const result = run.result;
  const metrics = el('div', undefined, 'result-metrics');
  for (const [value, label] of [
      [result.facts.length, 'сведений с источниками'],
      [result.questions.length, 'уточнений'],
      [result.search?.case_records?.length || new Set((result.search?.cases || []).map(c => c.number)).size, 'дел в подборке']
    ]) {
    const metric = el('div');
    metric.append(el('strong', String(value)), el('span', label));
    metrics.append(metric);
  }
  box.append(metrics);
  const reuse = el('button', 'Исправить исходные сведения ↗', 'text-button');
  reuse.type = 'button';
  reuse.onclick = () => {
    loadSample(run.payload);
    revisionParent = run.id;
    $('revision-notice').hidden = false;
    $('revision-notice').textContent = 'Редактирование сохранённой ситуации. Изменения создадут новую версию; исходный разбор останется в истории.';
    for (const [field, value] of Object.entries(run.payload.answers || {})) {
      const label = el('label', 'Предыдущее уточнение: ' + labels[field]);
      const input = el('textarea'); input.value = value; input.maxLength = 1000;
      input.dataset.field = field; input.rows = 2; input.className = 'revision-answer';
      label.append(input); $('revision-answers').append(label);
    }
    $('mode').value = currentMode(run.payload.mode) ? run.payload.mode : 'yandex';
    $('search-enabled').checked = Boolean(run.payload.search_enabled);
    $('search-query').value = run.payload.search_query || '';
    modeNote();
    $('title').focus();
    $('intake-form').scrollIntoView({
      behavior: 'smooth',
      block: 'start'
    });
  };
  box.append(reuse);
  box.append(el('p', result.ready_for_search ? 'Исходная карточка заполнена. Результаты поиска, если он включён, показаны ниже.' : 'Нужны уточнения. Система сохранила пробелы и не подставляла догадки.', 'notice' + (result.questions.length ? ' warn' : '')));
  for (const conflict of result.conflicts) box.append(el('p', conflict.message, 'notice warn'));
  const factsWrap = el('details', undefined, 'facts-wrap');
  factsWrap.open = !result.search?.cases?.length;
  factsWrap.append(el('summary', 'Исходные сведения · ' + result.facts.length));
  for (const [key, label] of Object.entries(labels)) {
    const section = el('div', undefined, 'field');
    section.append(el('h3', label.toUpperCase()));
    const facts = result.fields[key];
    if (!facts.length) section.append(el('div', 'Не установлено по представленным сведениям', 'unknown'));
    for (const fact of facts) {
      const f = el('div', undefined, 'fact');
      const factValue = el('div');
      if (key === 'platform') appendMarketplaceText(factValue, fact.value);
      else factValue.textContent = fact.value;
      f.append(factValue);
      f.append(el('span', fact.status === 'client_statement' ? 'Со слов клиента' : 'Указано в документе', 'source-tag'));
      const source = el('details', undefined, 'evidence-detail');
      source.append(el('summary', fact.source_name + ' · показать цитату'), el('blockquote', fact.quote));
      f.append(source);
      section.append(f);
    }
    factsWrap.append(section);
  }
  box.append(factsWrap);
  if (result.questions.length && currentMode(run.payload.mode)) {
    const form = el('form', undefined, 'questions');
    form.append(el('h3', 'Уточнения для юриста'));
    for (const q of result.questions) {
      const label = el('label', q.question);
      const input = el('textarea');
      input.name = q.field;
      input.maxLength = 1000;
      input.rows = 2;
      label.append(input);
      form.append(label);
    }
    const submit = el('button', 'Сохранить уточнения и повторить разбор', 'primary');
    let followupConsent = null;
    if (run.payload.mode !== 'demo') {
      const consentLabel = el('label', undefined, 'checkbox');
      followupConsent = el('input');
      followupConsent.type = 'checkbox';
      followupConsent.required = true;
      consentLabel.append(followupConsent, document.createTextNode('Разрешаю передать уточнения и исходные тексты в ' + modeLabel(run.payload.mode)));
      form.append(consentLabel);
    }
    submit.type = 'submit';
    form.append(submit);
    form.onsubmit = async event => {
      event.preventDefault();
      clearError();
      const answers = {};
      for (const input of form.querySelectorAll('textarea'))
        if (input.value.trim()) answers[input.name] = input.value.trim();
      if (!Object.keys(answers).length) return showError(new Error('Введите хотя бы одно уточнение'));
      const cloudConsent = Boolean(followupConsent?.checked);
      if (followupConsent && !cloudConsent) return showError(new Error('Подтвердите передачу уточнений выбранной модели'));
      submit.disabled = true;
      try {
        const child = await api('/api/runs/' + run.id + '/clarifications', {
          method: 'POST',
          headers: {
            'Idempotency-Key': crypto.randomUUID()
          },
          body: JSON.stringify({
            answers,
            consent_to_yandex: cloudConsent,
            consent_to_cloud: cloudConsent
          })
        });
        await selectRun(child.id);
        await history();
      } catch (e) {
        showError(e);
      } finally {
        submit.disabled = false;
      }
    };
    box.append(form);
  }
  if (result.search && window.renderSearch) window.renderSearch(box, result.search);
  if (result.search_notice) box.append(el('p', result.search_notice, 'notice warn'));
  box.append(el('p', result.limits[1], 'hint'));
}
async function refreshRun(id = currentId, isCurrent = () => id === currentId) {
  if (!id || !isCurrent()) return false;
  const [run, events] = await Promise.all([api('/api/runs/' + id), api('/api/runs/' + id + '/events')]);
  if (currentId !== id || !isCurrent()) return false;
  const signature = id + run.status + run.updated_at;
  if (signature !== lastRendered) {
    render(run);
    lastRendered = signature;
  }
  window.updateResearchProgress?.(run, events);
  $('trace').replaceChildren();
  for (const event of events) {
    const li = el('li');
    li.append(el('b', (event.detail.stage ? event.detail.stage + ' · ' : '') + (event.detail.tool || event.kind)), el('span', event.detail.reason || event.detail.message || ''));
    if (event.detail.ok === false) li.append(el('span', ' · ' + event.detail.message));
    $('trace').append(li);
  }
  const active = ['queued', 'running'].includes(run.status);
  if (!active) await history();
  return active;
}
function clearConnectionNotice() {
  $('connection-status').hidden = true;
}
const runPoller = new window.DovodRunPoller({
  refresh: refreshRun,
  onRecovered: clearConnectionNotice,
  onError: (error, state) => {
    $('connection-status').hidden = false;
    $('connection-message').textContent = state.retrying
      ? 'Связь с локальным сервером прервалась. Повтор через ' + Math.ceil(state.delay / 1000) + ' с. Результат на сервере не сбрасывается.'
      : (error.message || 'Не удалось открыть исследование') + '. Можно повторить обновление.';
  }
});
$('refresh-connection').onclick = () => {
  if (currentId) { clearConnectionNotice(); void runPoller.start(currentId); }
};
async function selectRun(id) {
  window.openDovodWorkspace?.();
  document.body.classList.remove('history-open');
  $('menu-toggle').setAttribute('aria-expanded', 'false');
  runPoller.stop();
  clearConnectionNotice();
  currentId = id;
  lastRendered = '';
  location.hash = id;
  try {
    await runPoller.start(id);
  } catch (e) {
    showError(e);
  }
}
$('intake-form').onsubmit = async event => {
  event.preventDefault();
  clearError();
  if (uploadingDocuments || submittingIntake) return;
  submittingIntake = true;
  updateSubmitState();
  const payload = {
    title: $('title').value,
    narrative: $('narrative').value,
    role: $('role').value,
    mode: $('mode').value,
    consent_to_yandex: $('consent').checked,
    consent_to_cloud: $('consent').checked,
    search_enabled: $('search-enabled').checked,
    search_query: $('search-query').value,
    revision_note: revisionParent ? 'Исходные сведения отредактированы пользователем' : '',
    answers: Object.fromEntries([...document.querySelectorAll('.revision-answer')]
      .filter(input => input.value.trim()).map(input => [input.dataset.field, input.value.trim()])),
    documents: [...$('documents').children].map(d => ({
      name: d.querySelector('input').value,
      text: d.querySelector('textarea').value,
      ...(d.documentOrigin ? {origin: d.documentOrigin} : {})
    }))
  };
  const body = JSON.stringify(payload);
  const endpoint = revisionParent ? '/api/runs/' + revisionParent + '/revisions' : '/api/runs';
  if (!submission || submission.body !== body || submission.endpoint !== endpoint) submission = {
    body,
    endpoint,
    key: crypto.randomUUID()
  };
  try {
    const run = await api(endpoint, {
      method: 'POST',
      headers: {
        'Idempotency-Key': submission.key
      },
      body
    });
    submission = null;
    revisionParent = null;
    $('revision-notice').hidden = true;
    await selectRun(run.id);
    await history();
  } catch (e) {
    showError(e);
  } finally {
    submittingIntake = false;
    updateSubmitState();
  }
};
$('new-run').onclick = () => {
  cancelDocumentUpload();
  runPoller.stop();
  clearConnectionNotice();
  currentId = null;
  revisionParent = null;
  submission = null;
  $('revision-notice').hidden = true;
  $('revision-answers').replaceChildren();
  location.hash = '';
  $('intake-form').reset();
  $('documents').replaceChildren();
  $('empty').hidden = false;
  $('result').hidden = true;
  $('trace-wrap').hidden = true;
  $('run-actions').hidden = true;
  $('run-status').textContent = 'ОЖИДАЕТ ВВОДА';
  document.querySelector('.output-panel').setAttribute('aria-busy', 'false');
  window.updateResearchProgress?.(null, []);
  clearError();
  modeNote();
  updateCounter();
  $('workspace').scrollIntoView({behavior: 'smooth'});
};
$('retry').onclick = async () => {
  try {
    await api('/api/runs/' + currentId + '/retry', {
      method: 'POST'
    });
    await selectRun(currentId);
  } catch (e) {
    showError(e);
  }
};
$('mode').onchange = modeNote;
$('narrative').oninput = updateCounter;
$('menu-toggle').onclick = () => {
  const open = document.body.classList.toggle('history-open');
  $('menu-toggle').setAttribute('aria-expanded', String(open));
};
for (const [id, target] of [['nav-library', 'library-section'], ['nav-settings', 'settings-section']]) {
  $(id).onclick = () => {
    const panel = $(target);
    panel.querySelector('details').open = true;
    panel.scrollIntoView({behavior: 'smooth'});
    document.body.classList.remove('history-open');
    $('menu-toggle').setAttribute('aria-expanded', 'false');
  };
}
for (const action of ['cancel', 'resume']) $(action).onclick = async () => {
  const id = currentId;
  $(action).disabled = true;
  clearError();
  try {
    await api('/api/runs/' + id + '/' + action, {method: 'POST'});
    await selectRun(id);
  } catch (error) { showError(error); }
  finally { $(action).disabled = false; }
};
window.addEventListener('hashchange', () => {
  const id = location.hash.slice(1);
  if (id === 'welcome') window.openDovodWelcome?.();
  else if (id && id !== currentId) selectRun(id);
});
$('add-document').onclick = () => {
  try {
    addDocument();
  } catch (e) {
    showError(e);
  }
};
async function addFiles(files) {
  if (uploadingDocuments || submittingIntake) return;
  clearError();
  uploadingDocuments = true;
  const controller = new AbortController();
  uploadController = controller;
  const isCurrent = () => uploadController === controller && !controller.signal.aborted;
  const progress = $('upload-progress');
  updateSubmitState();
  progress.hidden = false;
  try {
    const entries = Array.from(files);
    if ($('documents').children.length + entries.length > 6) throw new Error('Можно добавить не более 6 документов');
    for (let i = 0; i < entries.length; i++) {
      const file = entries[i];
      progress.textContent = 'Обработка ' + (i + 1) + ' из ' + entries.length + ': ' + file.name;
      if (/\.txt$/i.test(file.name)) {
        if (file.size > 48000) throw new Error('TXT превышает допустимый размер');
        const text = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer());
        if (!isCurrent()) return;
        if (!text.trim() || text.length > 12000) throw new Error('TXT должен содержать от 1 до 12 000 символов');
        addDocument(file.name, text);
        continue;
      }
      if (!/\.(pdf|png|jpe?g)$/i.test(file.name)) throw new Error('Поддерживаются PDF, JPG, PNG и TXT');
      if (!file.size || file.size > 10000000) throw new Error('PDF/изображение должно быть не больше 10 МБ');
      const response = await fetch('/api/documents/extract', {
        method: 'POST',
        headers: {'Content-Type': 'application/octet-stream', 'X-Document-Name': 'document.' + file.name.split('.').pop().toLowerCase()},
        body: file,
        signal: controller.signal
      });
      const data = await response.json();
      if (!isCurrent()) return;
      if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Ошибка распознавания');
      const origin = {
        source_kind: /\.pdf$/i.test(file.name) ? 'pdf' : 'image',
        page_count: data.pages,
        extracted_characters: data.extracted_characters,
        original_sha256: data.original_sha256 || null,
        excerpt: Boolean(data.selection_required),
        extraction_incomplete: Boolean(data.extraction_incomplete),
        reviewed: false
      };
      const box = addDocument(file.name, data.text, origin);
      if (data.selection_required) {
        const preview = el('details');
        preview.open = true;
        preview.append(el('summary', 'Извлечённый текст по страницам · выберите нужный фрагмент'));
        const fullText = el('textarea');
        fullText.readOnly = true; fullText.rows = 8;
        fullText.setAttribute('aria-label', 'Извлечённый текст документа по страницам');
        fullText.value = (data.extracted_pages || []).map(p => '[Страница ' + p.page + ']\n' + p.text).join('\n\n');
        preview.append(fullText);
        box.append(preview);
        box.querySelector('textarea').placeholder = 'Вставьте сюда выбранный фрагмент из текста по страницам — до 12 000 символов';
      }
      const status = el('p', 'Страниц: ' + data.pages + '. ' + (data.ocr_used ? 'Применён OCR. ' : 'Извлечён текст PDF. ') + (data.selection_required ? 'Требуется вручную выбрать фрагмент до 12 000 символов. ' : '') + (data.extraction_incomplete ? 'Некоторые страницы прочитаны не полностью. ' : '') + 'Проверьте и при необходимости исправьте текст.', 'hint');
      if (data.original_url) {
        const link = el('a', 'Открыть PDF ↗');
        link.href = data.original_url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        status.append(document.createTextNode(' '), link);
      }
      box.append(status);
    }
    progress.textContent = 'Документы обработаны. Проверьте распознанный текст перед исследованием.';
  } catch (error) {
    if (!isCurrent()) return;
    showError(error);
    progress.textContent = 'Обработка прервана. Уже добавленные документы сохранены.';
  } finally {
    if (uploadController === controller) {
      uploadController = null;
      uploadingDocuments = false;
      updateSubmitState();
    }
  }
}
$('files').onchange = async event => {
  const selected = Array.from(event.target.files);
  event.target.value = '';
  await addFiles(selected);
};
const dropZone = $('upload-zone');
dropZone.addEventListener('dragover', event => {event.preventDefault(); dropZone.classList.add('drag-over');});
dropZone.addEventListener('dragleave', () => dropZone.classList.remove('drag-over'));
dropZone.addEventListener('drop', event => {
  event.preventDefault();
  dropZone.classList.remove('drag-over');
  if (event.dataTransfer?.files) void addFiles(event.dataTransfer.files);
});
for (const button of document.querySelectorAll('[data-sample]')) button.onclick = async () => {
  clearError();
  try {
    loadSample(await api('/api/samples/' + button.dataset.sample));
  } catch (e) {
    showError(e);
  }
};
(async () => {
  try {
    config = await api('/api/config');
    modeNote();
    await history();
    if (location.hash && location.hash !== '#welcome') await selectRun(location.hash.slice(1));
  } catch (e) {
    showError(e);
  }
})();
