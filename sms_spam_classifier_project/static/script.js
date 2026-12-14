(() => {
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const MAX_FILES = 10;
  const MAX_FILE_BYTES = 5 * 1024 * 1024;
  const MAX_BATCH_BYTES = 25 * 1024 * 1024;
  const SUPPORTED = new Set(['txt', 'csv', 'xlsx', 'pdf', 'docx', 'eml']);
  let nextFileId = 1;
  let selectedFiles = [];
  let currentResults = [];
  let sessionEvents = [];
  let uploadedFileCount = 0;
  let extractionFailures = 0;
  let comparisonChart;
  let distributionChart;
  let sessionChart;
  let metricsData = [];

  const percent = (value) => `${(Number(value) * 100).toFixed(2)}%`;
  const displayName = (id) => ({linear_svm: 'Linear SVM', logistic_regression: 'Logistic Regression', multinomial_naive_bayes: 'Multinomial Naive Bayes'}[id] || id);
  const escText = (value) => String(value ?? '');
  const apiError = async (response) => {
    let payload = {};
    try { payload = await response.json(); } catch { /* Keep a general message for non-JSON failures. */ }
    if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : `Request failed (${response.status}).`);
    return payload;
  };
  async function getJSON(url) { return apiError(await fetch(url)); }

  function setTheme(theme) {
    document.body.classList.toggle('light', theme === 'light');
    try { localStorage.setItem('spamshield-theme', theme); } catch { /* Theme still works for this page view. */ }
    if (metricsData.length) renderModelCharts();
    if (sessionEvents.length) renderSessionAnalytics();
  }
  let storedTheme = '';
  try { storedTheme = localStorage.getItem('spamshield-theme') || ''; } catch { /* Use system preference. */ }
  setTheme(storedTheme || (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'));
  $('#theme-toggle').addEventListener('click', () => setTheme(document.body.classList.contains('light') ? 'dark' : 'light'));

  function switchTab(name) {
    $$('.nav-link[data-tab]').forEach((button) => {
      const active = button.dataset.tab === name;
      button.classList.toggle('active', active);
      button.setAttribute('aria-selected', String(active));
    });
    $$('.view-panel').forEach((panel) => {
      const active = panel.dataset.panel === name;
      panel.classList.toggle('active', active);
      panel.hidden = !active;
    });
    if (name === 'models') loadModelPerformance();
    if (name === 'analytics') renderSessionAnalytics();
  }
  $$('.nav-link[data-tab]').forEach((button) => button.addEventListener('click', () => switchTab(button.dataset.tab)));
  $$('[data-open-tab]').forEach((link) => link.addEventListener('click', (event) => { event.preventDefault(); switchTab(link.dataset.openTab); window.scrollTo({top: 0, behavior: 'smooth'}); }));

  function showError(selector, message) { const node = $(selector); node.textContent = message; node.hidden = false; }
  function hideError(selector) { const node = $(selector); node.textContent = ''; node.hidden = true; }
  function setButtonLoading(button, loading, text) {
    button.disabled = loading;
    button.classList.toggle('loading', loading);
    const label = $('.button-text', button);
    if (label) label.textContent = loading ? text : button.dataset.idleLabel;
  }
  $$('.primary-button').forEach((button) => { if ($('.button-text', button)) button.dataset.idleLabel = $('.button-text', button).textContent; });

  function appendSessionEvent(event) { sessionEvents.push(event); renderSessionAnalytics(); }
  function resultBadge(text) {
    const badge = document.createElement('span');
    badge.className = `status-badge ${text}`;
    badge.textContent = text.replaceAll('_', ' ');
    return badge;
  }
  function showSmsResult(node, prediction, modelName) {
    node.replaceChildren();
    node.className = `result-card ${prediction}`;
    const title = document.createElement('strong');
    title.textContent = prediction === 'spam' ? 'Likely spam' : 'Likely legitimate (ham)';
    const detail = document.createElement('p');
    detail.textContent = `Classified with ${modelName}. This is a model prediction, not proof that a message is fraudulent.`;
    node.append(title, detail);
    node.hidden = false;
  }

  const smsForm = $('#prediction-form');
  smsForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    hideError('#sms-error');
    const value = $('#message').value;
    if (!value.trim()) return showError('#sms-error', 'Enter a message before analyzing it.');
    const button = $('#analyze-button');
    setButtonLoading(button, true, 'Analyzing…');
    try {
      const response = await fetch('/predict', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({message: value, model: $('#model').value})});
      const payload = await apiError(response);
      showSmsResult($('#sms-result'), payload.prediction, payload.model_name);
      appendSessionEvent({type: 'sms', classification: payload.prediction});
    } catch (error) { showError('#sms-error', error.message || 'Could not analyze this SMS.'); }
    finally { setButtonLoading(button, false); }
  });
  $('#message').addEventListener('input', (event) => { $('#character-count').textContent = `${event.target.value.length} / 2000`; hideError('#sms-error'); });
  $('#clear-sms').addEventListener('click', () => { $('#message').value = ''; $('#message').dispatchEvent(new Event('input')); $('#sms-result').hidden = true; });
  $$('.sample-button[data-sample="sms"]').forEach((button) => button.addEventListener('click', () => {
    $('#message').value = button.dataset.text || '';
    $('#message').dispatchEvent(new Event('input'));
    $('#sms-result').hidden = true;
  }));

  function listLines(value) { return value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean); }
  function renderEmailResult(payload) {
    const result = $('#email-result');
    result.replaceChildren();
    result.className = `email-result ${payload.classification}`;
    const heading = document.createElement('strong');
    heading.textContent = payload.classification.replaceAll('_', ' ');
    const reasons = document.createElement('ul');
    reasons.className = 'result-reasons';
    (payload.reasons || []).forEach((reason) => { const item = document.createElement('li'); item.textContent = reason; reasons.append(item); });
    const note = document.createElement('p');
    note.className = 'result-note';
    note.textContent = payload.authenticity_note || 'Rule-based signals do not verify sender authenticity.';
    result.append(heading, reasons, note);
    result.hidden = false;
  }
  $('#email-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    hideError('#email-error');
    const payload = {
      sender: $('#email-sender').value,
      reply_to: $('#email-reply').value,
      subject: $('#email-subject').value,
      body: $('#email-body').value,
      urls: listLines($('#email-urls').value),
      attachment_names: listLines($('#email-attachments').value),
      authentication_results: listLines($('#email-auth').value).filter((line) => /^\s*authentication-results\s*:/i.test(line)).map((line) => line.replace(/^\s*authentication-results\s*:\s*/i, '')),
      received_spf: listLines($('#email-auth').value).filter((line) => /^\s*received-spf\s*:/i.test(line)).map((line) => line.replace(/^\s*received-spf\s*:\s*/i, '')),
    };
    const button = $('button[type="submit"]', event.currentTarget);
    setButtonLoading(button, true, 'Reviewing…');
    try {
      const response = await fetch('/analyze-email', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
      const result = await apiError(response);
      renderEmailResult(result);
      appendSessionEvent({type: 'email', classification: result.classification});
    } catch (error) { showError('#email-error', error.message || 'Could not review this email.'); }
    finally { setButtonLoading(button, false); }
  });
  $('#clear-email').addEventListener('click', () => { $('#email-form').reset(); $('#email-result').hidden = true; hideError('#email-error'); });
  $$('.sample-button[data-sample="email"]').forEach((button) => button.addEventListener('click', () => {
    $('#email-sender').value = 'Security Team <notice@account-check.example>';
    $('#email-reply').value = 'helpdesk@free-mail.example';
    $('#email-subject').value = 'Urgent: verify your account immediately';
    $('#email-body').value = 'Your account will be suspended. Reply with your password and one-time password to restore access. Review http://192.0.2.10/login now.';
    $('#email-urls').value = 'http://192.0.2.10/login';
    $('#email-attachments').value = 'account-details.docm';
    switchTab('email');
  }));

  const fileInput = $('#file-input');
  const dropZone = $('#drop-zone');
  const fileList = $('#file-list');
  const fileCount = $('#file-count');
  const analyzeAll = $('#analyze-all');
  function ext(file) { const parts = file.name.split('.'); return parts.length > 1 ? parts.at(-1).toLowerCase() : ''; }
  function makeFileEntry(file) {
    const extension = ext(file);
    const entry = {id: nextFileId++, file, extension, columns: [], columnName: '', inspectError: '', localError: ''};
    if (!SUPPORTED.has(extension)) entry.localError = 'Unsupported file type.';
    else if (file.size === 0) entry.localError = 'File is empty.';
    else if (file.size > MAX_FILE_BYTES) entry.localError = 'File exceeds 5 MB.';
    return entry;
  }
  function addFiles(fileCollection) {
    const newItems = [...fileCollection];
    const room = Math.max(0, MAX_FILES - selectedFiles.length);
    if (newItems.length > room) showError('#bulk-error', `Only ${MAX_FILES} files can be selected at once. ${newItems.length - room} file(s) were not added.`);
    else hideError('#bulk-error');
    selectedFiles.push(...newItems.slice(0, room).map(makeFileEntry));
    renderFileList();
    inspectQueue();
  }
  dropZone.addEventListener('click', () => fileInput.click());
  dropZone.addEventListener('keydown', (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); fileInput.click(); } });
  fileInput.addEventListener('change', () => { addFiles(fileInput.files); fileInput.value = ''; });
  ['dragenter', 'dragover'].forEach((type) => dropZone.addEventListener(type, (event) => { event.preventDefault(); dropZone.classList.add('drag-over'); }));
  ['dragleave', 'drop'].forEach((type) => dropZone.addEventListener(type, (event) => { event.preventDefault(); dropZone.classList.remove('drag-over'); }));
  dropZone.addEventListener('drop', (event) => { if (event.dataTransfer?.files?.length) addFiles(event.dataTransfer.files); });
  $('#bulk-mode').addEventListener('change', () => { selectedFiles.forEach((item) => { item.columns = []; item.columnName = ''; }); renderFileList(); inspectQueue(); });

  function fileRow(entry) {
    const row = document.createElement('div');
    row.className = 'file-item';
    const title = document.createElement('div'); title.className = 'file-name';
    const name = document.createElement('strong'); name.textContent = entry.file.name;
    const meta = document.createElement('small');
    meta.className = entry.localError || entry.inspectError ? 'file-error' : '';
    meta.textContent = entry.localError || entry.inspectError || `${entry.extension.toUpperCase()} · ${(entry.file.size / 1024).toFixed(1)} KB`;
    title.append(name, meta); row.append(title);
    if (['csv', 'xlsx'].includes(entry.extension) && !entry.localError) {
      const label = document.createElement('label'); label.className = 'column-select'; label.textContent = 'CONTENT COLUMN';
      const select = document.createElement('select'); select.setAttribute('aria-label', `Content column for ${entry.file.name}`);
      const placeholder = document.createElement('option'); placeholder.value = ''; placeholder.textContent = entry.columns.length ? 'Select a column' : 'Reading columns…'; select.append(placeholder);
      entry.columns.forEach((column) => { const option = document.createElement('option'); option.value = column; option.textContent = column; select.append(option); });
      select.value = entry.columnName;
      select.disabled = !entry.columns.length;
      select.addEventListener('change', () => { entry.columnName = select.value; });
      label.append(select); row.append(label);
    } else { const type = document.createElement('small'); type.className = 'column-select'; type.textContent = entry.extension.toUpperCase() || 'FILE'; row.append(type); }
    const remove = document.createElement('button'); remove.className = 'remove-file'; remove.type = 'button'; remove.textContent = '×'; remove.setAttribute('aria-label', `Remove ${entry.file.name}`); remove.addEventListener('click', () => { selectedFiles = selectedFiles.filter((item) => item.id !== entry.id); renderFileList(); });
    row.append(remove);
    return row;
  }
  function renderFileList() {
    fileCount.textContent = String(selectedFiles.length);
    fileList.replaceChildren();
    if (!selectedFiles.length) { const empty = document.createElement('p'); empty.className = 'empty-state'; empty.textContent = 'Your selected files will appear here.'; fileList.append(empty); }
    selectedFiles.forEach((entry) => fileList.append(fileRow(entry)));
    analyzeAll.disabled = selectedFiles.length === 0 || analyzeAll.classList.contains('loading');
  }
  async function inspectQueue() {
    let bytes = 0;
    const candidates = selectedFiles.filter((entry) => {
      entry.inspectError = '';
      if (entry.localError) return false;
      if (bytes + entry.file.size > MAX_BATCH_BYTES) {
        entry.inspectError = 'Not inspected: batch exceeds 25 MB.';
        return false;
      }
      bytes += entry.file.size;
      return true;
    });
    if (!candidates.length) { renderFileList(); return; }
    const data = new FormData();
    data.append('mode', $('#bulk-mode').value);
    candidates.forEach((entry) => data.append('files', entry.file, entry.file.name));
    candidates.forEach((entry) => { entry.inspectError = ''; });
    renderFileList();
    try {
      const response = await fetch('/inspect-files', {method: 'POST', body: data});
      const payload = await apiError(response);
      payload.files.forEach((inspected, index) => {
        const entry = candidates[index];
        if (!entry) return;
        entry.columns = inspected.columns || [];
        entry.inspectError = inspected.error || '';
        if (entry.columns.length === 1) entry.columnName = entry.columns[0];
      });
    } catch (error) {
      candidates.forEach((entry) => { entry.inspectError = error.message || 'Could not inspect this file.'; });
    }
    renderFileList();
  }

  function setUploadStatus(visible, label = '', progress = 0, indeterminate = false) {
    const status = $('#upload-status'); status.hidden = !visible;
    $('#progress-label').textContent = label;
    const bar = $('#progress-bar'); bar.classList.toggle('indeterminate', indeterminate); bar.style.width = `${progress}%`;
  }
  function xhrBulk(formData, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', '/bulk-predict');
      xhr.upload.addEventListener('progress', (event) => { if (event.lengthComputable) onProgress(Math.min(85, Math.round(event.loaded / event.total * 85))); });
      xhr.addEventListener('load', () => {
        let payload;
        try { payload = JSON.parse(xhr.responseText); } catch { return reject(new Error('Server returned an unreadable response.')); }
        if (xhr.status < 200 || xhr.status >= 300) return reject(new Error(typeof payload.detail === 'string' ? payload.detail : `Upload failed (${xhr.status}).`));
        resolve(payload);
      });
      xhr.addEventListener('error', () => reject(new Error('Upload failed. Check your connection and try again.')));
      xhr.addEventListener('abort', () => reject(new Error('Upload was cancelled.')));
      xhr.send(formData);
    });
  }
  function clientErrorFile(entry, error) { return {filename: entry.file.name, file_type: entry.extension || 'unknown', status: 'error', message_count: 0, results: [], error}; }
  function toFlatResults(fileResults, mode) {
    const flat = [];
    fileResults.forEach((file) => {
      const fileMode = file.file_type === 'eml' ? 'email' : mode;
      if (file.status === 'error') {
        flat.push({filename: file.filename, record_index: '—', type: fileMode, classification: 'error', details: file.error || 'File extraction failed.'});
        return;
      }
      file.results.forEach((result) => {
        const isEmail = fileMode === 'email';
        flat.push({filename: file.filename, record_index: result.record_index ?? '—', type: fileMode, classification: result.classification || 'error', details: result.error || (isEmail ? (result.reasons || []).join('; ') : result.model_name || ''), sender_domain: result.sender_domain || ''});
      });
    });
    return flat;
  }
  function renderResults() {
    const body = $('#results-body'); body.replaceChildren();
    const query = $('#result-search').value.trim().toLowerCase();
    const filter = $('#result-filter').value;
    const filtered = currentResults.filter((row) => (filter === 'all' || row.classification === filter) && (!query || `${row.filename} ${row.type} ${row.classification} ${row.details} ${row.sender_domain}`.toLowerCase().includes(query)));
    if (!filtered.length) { const tr = document.createElement('tr'); const td = document.createElement('td'); td.colSpan = 5; td.className = 'empty-cell'; td.textContent = currentResults.length ? 'No rows match these filters.' : 'Results will appear after analysis.'; tr.append(td); body.append(tr); return; }
    filtered.forEach((row) => {
      const tr = document.createElement('tr');
      [row.filename, row.record_index, row.type.toUpperCase()].forEach((value) => { const td = document.createElement('td'); td.textContent = escText(value); tr.append(td); });
      const classification = document.createElement('td'); classification.append(resultBadge(row.classification)); tr.append(classification);
      const detail = document.createElement('td'); detail.textContent = [row.sender_domain, row.details].filter(Boolean).join(' — ') || 'No additional details.'; tr.append(detail);
      body.append(tr);
    });
  }
  $('#result-search').addEventListener('input', renderResults);
  $('#result-filter').addEventListener('change', renderResults);

  $('#download-csv').addEventListener('click', () => {
    if (!currentResults.length) return;
    const columns = ['filename', 'record_index', 'type', 'classification', 'sender_domain', 'details'];
    const csv = window.SpamShieldCsvExport.stringify(columns, currentResults);
    const blob = new Blob([csv], {type: 'text/csv;charset=utf-8'});
    const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = 'spamshield-results.csv'; link.click(); URL.revokeObjectURL(link.href);
  });

  function updateBatchSummary(files, messages) { $('#batch-summary').textContent = `${files} file(s) · ${messages} message(s) analyzed`; }
  analyzeAll.addEventListener('click', async () => {
    if (!selectedFiles.length) return;
    hideError('#bulk-error');
    const mode = $('#bulk-mode').value;
    const accepted = [];
    const localResults = new Map();
    let bytes = 0;
    selectedFiles.forEach((entry) => {
      if (entry.localError) { localResults.set(entry.id, clientErrorFile(entry, entry.localError)); return; }
      if (bytes + entry.file.size > MAX_BATCH_BYTES) { localResults.set(entry.id, clientErrorFile(entry, 'Combined files exceed the 25 MB batch limit.')); return; }
      bytes += entry.file.size;
      accepted.push(entry);
    });
    const button = analyzeAll;
    setButtonLoading(button, true, 'Uploading…');
    $('#download-csv').disabled = true;
    let serverResults = [];
    let uploaded = 0;
    if (accepted.length) {
      const data = new FormData();
      data.append('mode', mode);
      data.append('model', $('#bulk-model').value);
      accepted.forEach((entry) => { data.append('files', entry.file, entry.file.name); data.append('column_names', entry.columnName || ''); });
      setUploadStatus(true, 'Uploading selected files…', 0);
      try {
        const payload = await xhrBulk(data, (progress) => setUploadStatus(true, `Uploading… ${progress}%`, progress));
        setUploadStatus(true, 'Files received. Extracting and analyzing sequentially…', 90, true);
        serverResults = payload.files || [];
        uploaded = payload.files_received || 0;
      } catch (error) {
        showError('#bulk-error', error.message || 'Batch analysis failed.');
        accepted.forEach((entry) => localResults.set(entry.id, clientErrorFile(entry, error.message || 'Batch request failed.')));
      }
    }
    const serverQueue = [...serverResults];
    const combined = selectedFiles.map((entry) => {
      return localResults.get(entry.id) || serverQueue.shift() || clientErrorFile(entry, 'No result was returned for this file.');
    });
    const flat = toFlatResults(combined, mode);
    currentResults = flat;
    uploadedFileCount += uploaded;
    extractionFailures += combined.filter((file) => file.status === 'error').length + combined.reduce((sum, file) => sum + file.results.filter((item) => item.classification === 'error').length, 0);
    flat.filter((row) => row.classification !== 'error').forEach((row) => sessionEvents.push({type: row.type, classification: row.classification}));
    renderResults(); renderSessionAnalytics();
    $('#download-csv').disabled = currentResults.length === 0;
    updateBatchSummary(uploaded, flat.filter((row) => row.classification !== 'error').length);
    setUploadStatus(false);
    setButtonLoading(button, false);
  });

  $('#clear-all').addEventListener('click', () => {
    selectedFiles = []; currentResults = []; renderFileList(); renderResults();
    $('#download-csv').disabled = true; $('#batch-summary').textContent = 'No batch analyzed';
    hideError('#bulk-error'); setUploadStatus(false);
  });
  $('#clear-analytics').addEventListener('click', () => {
    sessionEvents = []; uploadedFileCount = 0; extractionFailures = 0; currentResults = [];
    renderResults(); renderSessionAnalytics(); updateBatchSummary(0, 0); $('#download-csv').disabled = true;
  });

  function renderSessionAnalytics() {
    const count = (type, classification) => sessionEvents.filter((item) => item.type === type && item.classification === classification).length;
    $('#count-files').textContent = String(uploadedFileCount);
    $('#count-messages').textContent = String(sessionEvents.length);
    $('#count-legitimate').textContent = String(count('email', 'likely_legitimate'));
    $('#count-spam').textContent = String(count('sms', 'spam'));
    $('#count-suspicious').textContent = String(count('email', 'suspicious'));
    $('#count-phishing').textContent = String(count('email', 'potential_phishing'));
    $('#count-failures').textContent = String(extractionFailures);
    const counts = new Map(); sessionEvents.forEach((item) => counts.set(item.classification, (counts.get(item.classification) || 0) + 1));
    const entries = [...counts.entries()].filter(([label]) => label !== 'error');
    $('#chart-empty').hidden = entries.length > 0;
    if (!window.Chart) return;
    const canvas = $('#session-chart');
    const style = getComputedStyle(document.body);
    const palette = [style.getPropertyValue('--green').trim(), style.getPropertyValue('--red').trim(), style.getPropertyValue('--amber').trim(), '#8fa5c3', '#b699e8'];
    if (sessionChart) sessionChart.destroy();
    sessionChart = new Chart(canvas, {type: 'doughnut', data: {labels: entries.map(([name]) => name.replaceAll('_', ' ')), datasets: [{data: entries.map(([, value]) => value), backgroundColor: entries.map((_, index) => palette[index % palette.length]), borderColor: style.getPropertyValue('--surface').trim(), borderWidth: 4}]}, options: {responsive: true, maintainAspectRatio: false, cutout: '68%', plugins: {legend: {position: 'bottom', labels: {color: style.getPropertyValue('--muted').trim(), usePointStyle: true, pointStyle: 'circle', boxWidth: 8, font: {family: 'DM Sans', size: 10}}}}}});
  }

  function metricCell(row, value) { const td = document.createElement('td'); td.textContent = value; row.append(td); }
  function renderModelMetrics() {
    const best = metricsData.find((item) => item.id === 'linear_svm') || metricsData[0];
    if (!best) return;
    const metrics = [['Accuracy', percent(best.accuracy)], ['Spam precision', percent(best.precision)], ['Spam recall', percent(best.recall)], ['Spam F1', Number(best.f1).toFixed(4)]];
    const container = $('#model-metrics'); container.replaceChildren();
    metrics.forEach(([label, value]) => { const card = document.createElement('article'); card.className = 'metric-card'; const name = document.createElement('div'); name.className = 'metric-label'; name.textContent = `${label.toUpperCase()} · ${best.name.toUpperCase()}`; const number = document.createElement('div'); number.className = 'metric-number'; number.textContent = value; card.append(name, number); container.append(card); });
    const tbody = $('#metrics-table'); tbody.replaceChildren();
    metricsData.forEach((item) => { const tr = document.createElement('tr'); [item.name, percent(item.accuracy), percent(item.precision), percent(item.recall), Number(item.f1).toFixed(4)].forEach((value) => metricCell(tr, String(value))); tbody.append(tr); });
  }
  function modelColors() { const style = getComputedStyle(document.body); return {accent: style.getPropertyValue('--accent').trim(), green: style.getPropertyValue('--green').trim(), red: style.getPropertyValue('--red').trim(), text: style.getPropertyValue('--muted').trim(), grid: style.getPropertyValue('--line').trim(), surface: style.getPropertyValue('--surface').trim()}; }
  function renderModelCharts() {
    if (!window.Chart || !metricsData.length) return;
    const colors = modelColors();
    if (comparisonChart) comparisonChart.destroy();
    comparisonChart = new Chart($('#comparison-chart'), {type: 'bar', data: {labels: metricsData.map((item) => item.name.replace('Multinomial ', '')), datasets: [
      {label: 'Accuracy', data: metricsData.map((item) => item.accuracy * 100), backgroundColor: colors.accent, borderRadius: 3},
      {label: 'Spam precision', data: metricsData.map((item) => item.precision * 100), backgroundColor: colors.green, borderRadius: 3},
      {label: 'Spam recall', data: metricsData.map((item) => item.recall * 100), backgroundColor: '#6a9de4', borderRadius: 3},
      {label: 'Spam F1', data: metricsData.map((item) => item.f1 * 100), backgroundColor: '#c29be9', borderRadius: 3},
    ]}, options: {responsive: true, maintainAspectRatio: false, interaction: {mode: 'index', intersect: false}, plugins: {legend: {position: 'bottom', labels: {color: colors.text, usePointStyle: true, pointStyle: 'circle', boxWidth: 8, font: {family: 'DM Sans', size: 9}}}, tooltip: {callbacks: {label: (context) => `${context.dataset.label}: ${context.raw.toFixed(2)}%`}}}, scales: {x: {grid: {display: false}, ticks: {color: colors.text}}, y: {min: 0, max: 100, grid: {color: colors.grid}, ticks: {color: colors.text, callback: (value) => `${value}%`}}}}});
    if (distributionChart) distributionChart.destroy();
    getJSON('/api/dataset').then((data) => {
      const classes = data.classes || [];
      distributionChart = new Chart($('#distribution-chart'), {type: 'doughnut', data: {labels: classes.map((item) => item.label.toUpperCase()), datasets: [{data: classes.map((item) => item.messages), backgroundColor: [colors.green, colors.red], borderColor: colors.surface, borderWidth: 4}]}, options: {responsive: true, maintainAspectRatio: false, cutout: '75%', plugins: {legend: {display: false}, tooltip: {callbacks: {label: (context) => `${context.label}: ${context.raw.toLocaleString()} (${Number(classes[context.dataIndex].percentage).toFixed(1)}%)`}}}}});
      const legend = $('#distribution-legend'); legend.replaceChildren();
      classes.forEach((item, index) => { const part = document.createElement('span'); part.className = 'legend-item'; const dot = document.createElement('i'); dot.className = 'legend-dot'; dot.style.background = index === 0 ? colors.green : colors.red; part.append(dot, document.createTextNode(`${item.label.toUpperCase()} ${Number(item.percentage).toFixed(1)}%`)); legend.append(part); });
    }).catch(() => {});
  }
  let modelLoadStarted = false;
  async function loadModelPerformance() {
    if (modelLoadStarted) { renderModelCharts(); return; }
    modelLoadStarted = true;
    try { const data = await getJSON('/metrics'); metricsData = data.models || []; renderModelMetrics(); renderModelCharts(); }
    catch (error) { const container = $('#model-metrics'); container.replaceChildren(); const card = document.createElement('div'); card.className = 'error-message'; card.textContent = `Could not load model metrics: ${error.message}`; container.append(card); modelLoadStarted = false; }
  }

  renderResults(); renderSessionAnalytics(); renderFileList();
})();
