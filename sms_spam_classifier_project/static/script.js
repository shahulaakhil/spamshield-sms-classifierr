(() => {
  const $ = (selector) => document.querySelector(selector);
  const form = $('#prediction-form');
  const message = $('#message');
  const modelSelect = $('#model');
  const analyzeButton = $('#analyze-button');
  const resultCard = $('#result-card');
  const errorBox = $('#error-message');
  const confusionSelect = $('#confusion-model');
  let metricsData = [];
  let confusionData = [];
  let datasetData = null;
  let charts = [];

  const percent = (value) => `${(Number(value) * 100).toFixed(2)}%`;
  const displayName = (id) => ({linear_svm: 'Linear SVM', logistic_regression: 'Logistic Regression', multinomial_naive_bayes: 'Multinomial Naive Bayes'}[id] || id);

  function setTheme(theme) {
    document.body.classList.toggle('light', theme === 'light');
    localStorage.setItem('spamshield-theme', theme);
    $('#theme-toggle').setAttribute('aria-label', theme === 'light' ? 'Switch to dark theme' : 'Switch to light theme');
    if (metricsData.length && window.Chart && datasetData) drawCharts(datasetData);
  }

  const savedTheme = localStorage.getItem('spamshield-theme');
  setTheme(savedTheme || (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'));
  $('#theme-toggle').addEventListener('click', () => setTheme(document.body.classList.contains('light') ? 'dark' : 'light'));

  message.addEventListener('input', () => {
    $('#character-count').textContent = `${message.value.length} / 2000`;
    if (!errorBox.hidden) hideError();
  });
  document.querySelectorAll('.sample-button').forEach((button) => button.addEventListener('click', () => {
    message.value = button.dataset.sample;
    message.dispatchEvent(new Event('input'));
    message.focus();
    resultCard.hidden = true;
  }));

  function showError(text) {
    errorBox.textContent = text;
    errorBox.hidden = false;
  }
  function hideError() { errorBox.hidden = true; errorBox.textContent = ''; }
  function setLoading(loading) {
    analyzeButton.disabled = loading;
    analyzeButton.classList.toggle('loading', loading);
    $('.button-text').textContent = loading ? 'Analyzing…' : 'Analyze message';
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    hideError();
    resultCard.hidden = true;
    if (!message.value.trim()) {
      showError('Enter a message before analyzing it.');
      message.focus();
      return;
    }
    setLoading(true);
    try {
      const response = await fetch('/predict', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({message: message.value, model: modelSelect.value}),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.detail || 'The message could not be analyzed.');
      const isSpam = payload.prediction === 'spam';
      resultCard.className = `result-card ${isSpam ? 'spam' : 'ham'}`;
      $('#result-icon').textContent = isSpam ? '!' : '✓';
      $('#result-label').textContent = isSpam ? 'THREAT DETECTED' : 'MESSAGE CLEARED';
      $('#result-title').textContent = isSpam ? 'Likely spam' : 'Likely legitimate';
      $('#result-model').textContent = `Analyzed with ${payload.model_name}`;
      resultCard.hidden = false;
    } catch (error) {
      showError(error.message || 'Unable to connect to SpamShield. Please try again.');
    } finally {
      setLoading(false);
    }
  });

  $('#clear-button').addEventListener('click', () => {
    message.value = '';
    message.dispatchEvent(new Event('input'));
    resultCard.hidden = true;
    hideError();
    message.focus();
  });
  $('#dismiss-result').addEventListener('click', () => { resultCard.hidden = true; });

  async function getJSON(url) {
    const response = await fetch(url);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || `Could not load ${url}`);
    return payload;
  }

  function renderMetricCards() {
    const best = metricsData.find((item) => item.id === 'linear_svm') || metricsData[0];
    if (!best) throw new Error('The model metrics report contains no model rows.');
    const values = [
      ['ACCURACY', percent(best.accuracy), 'Overall correct predictions'],
      ['SPAM PRECISION', percent(best.precision), 'Predicted spam that was spam'],
      ['SPAM RECALL', percent(best.recall), 'Actual spam messages detected'],
      ['SPAM F1 SCORE', Number(best.f1).toFixed(4), 'Precision and recall balance'],
    ];
    $('#metric-grid').innerHTML = values.map(([label, value, foot]) => `<article class="metric-card"><div class="metric-label">${label} · ${best.name.toUpperCase()}</div><div class="metric-number">${value}</div><div class="metric-foot">${foot}</div></article>`).join('');
    $('#metrics-table').innerHTML = metricsData.map((item) => `<tr><td>${item.name}</td><td>${percent(item.accuracy)}</td><td>${percent(item.precision)}</td><td>${percent(item.recall)}</td><td>${Number(item.f1).toFixed(4)}</td></tr>`).join('');
  }

  function chartColors() {
    const style = getComputedStyle(document.body);
    return {accent: style.getPropertyValue('--accent').trim(), green: style.getPropertyValue('--green').trim(), red: style.getPropertyValue('--red').trim(), text: style.getPropertyValue('--muted').trim(), grid: style.getPropertyValue('--line').trim(), surface: style.getPropertyValue('--surface').trim()};
  }

  function drawCharts(dataset) {
    if (!window.Chart) return;
    charts.forEach((chart) => chart.destroy());
    charts = [];
    const color = chartColors();
    const comparison = document.getElementById('comparison-chart');
    const distribution = document.getElementById('distribution-chart');
    charts.push(new Chart(comparison, {
      type: 'bar',
      data: {labels: metricsData.map((item) => item.name.replace('Multinomial ', '')), datasets: [
        {label: 'Accuracy', data: metricsData.map((item) => item.accuracy * 100), backgroundColor: color.accent, borderRadius: 3},
        {label: 'Spam precision', data: metricsData.map((item) => item.precision * 100), backgroundColor: color.green, borderRadius: 3},
        {label: 'Spam recall', data: metricsData.map((item) => item.recall * 100), backgroundColor: '#6a9de4', borderRadius: 3},
        {label: 'Spam F1', data: metricsData.map((item) => item.f1 * 100), backgroundColor: '#c29be9', borderRadius: 3},
      ]},
      options: {responsive: true, maintainAspectRatio: false, interaction: {mode: 'index', intersect: false}, plugins: {legend: {position: 'bottom', labels: {color: color.text, usePointStyle: true, pointStyle: 'circle', boxWidth: 7, padding: 15, font: {family: 'DM Sans', size: 9}}}, tooltip: {callbacks: {label: (context) => `${context.dataset.label}: ${context.raw.toFixed(2)}%`}}}, scales: {x: {grid: {display: false}, ticks: {color: color.text, font: {size: 9}}}, y: {min: 0, max: 100, grid: {color: color.grid}, ticks: {color: color.text, font: {size: 8}, callback: (value) => `${value}%`}}}},
    }));
    const classes = dataset.classes;
    charts.push(new Chart(distribution, {
      type: 'doughnut',
      data: {labels: classes.map((item) => item.label.toUpperCase()), datasets: [{data: classes.map((item) => item.messages), backgroundColor: [color.green, color.red], borderColor: color.surface, borderWidth: 4, hoverOffset: 5}]},
      options: {responsive: true, maintainAspectRatio: false, cutout: '76%', plugins: {legend: {display: false}, tooltip: {callbacks: {label: (context) => `${context.label}: ${context.raw.toLocaleString()} (${Number(classes[context.dataIndex].percentage).toFixed(1)}%)`}}}},
    }));
    $('#distribution-legend').innerHTML = classes.map((item, index) => `<span class="legend-item"><i class="legend-dot" style="background:${index === 0 ? color.green : color.red}"></i>${item.label.toUpperCase()} <b>${Number(item.percentage).toFixed(1)}%</b></span>`).join('');
  }

  function renderConfusionMatrix(modelName) {
    const selected = confusionData.find((item) => item.name.toLowerCase() === modelName.toLowerCase()) || confusionData[0];
    if (!selected) return;
    $('#confusion-matrix').innerHTML = `<table class="matrix-table" aria-label="Confusion matrix for ${selected.name}"><thead><tr><th></th><th colspan="2">PREDICTED</th></tr><tr><th>ACTUAL</th><th>HAM</th><th>SPAM</th></tr></thead><tbody><tr><th class="cell-label">HAM</th><td class="matrix-good">${selected.true_ham}</td><td class="matrix-bad">${selected.false_spam}</td></tr><tr><th class="cell-label">SPAM</th><td class="matrix-bad">${selected.missed_spam}</td><td class="matrix-good">${selected.detected_spam}</td></tr></tbody></table>`;
  }

  async function initializeDashboard() {
    try {
      const [metrics, dataset, confusion, modelInfo] = await Promise.all([getJSON('/api/metrics'), getJSON('/api/dataset'), getJSON('/api/confusion-matrices'), getJSON('/api/models')]);
      metricsData = metrics.models;
      datasetData = dataset;
      confusionData = confusion.models;
      const unavailable = modelInfo.models.filter((model) => !model.available);
      unavailable.forEach((model) => {
        const option = [...modelSelect.options].find((item) => item.value === model.id);
        if (option) { option.disabled = true; option.textContent += ' · unavailable'; }
      });
      renderMetricCards();
      drawCharts(dataset);
      confusionSelect.innerHTML = confusionData.map((item) => `<option value="${item.name}">${item.name}</option>`).join('');
      const best = confusionData.find((item) => item.name.toLowerCase() === 'linear svm') || confusionData[0];
      if (best) confusionSelect.value = best.name;
      renderConfusionMatrix(confusionSelect.value);
    } catch (error) {
      $('#metric-grid').innerHTML = `<div class="error-message" style="grid-column:1/-1">Dashboard data could not be loaded: ${error.message}</div>`;
      $('#metrics-table').innerHTML = '<tr><td colspan="5" class="table-loading">Report data unavailable.</td></tr>';
    }
  }
  confusionSelect.addEventListener('change', () => renderConfusionMatrix(confusionSelect.value));
  initializeDashboard();
})();
