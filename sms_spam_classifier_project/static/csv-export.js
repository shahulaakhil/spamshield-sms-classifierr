(() => {
  function safeCell(value) {
    let text = String(value ?? '');
    if (/^[\s\u0000-\u001f]*[=+\-@]/.test(text)) text = `'${text}`;
    return `"${text.replaceAll('"', '""')}"`;
  }

  function stringify(headers, records) {
    const rows = [headers.map(safeCell).join(',')];
    records.forEach((record) => rows.push(headers.map((header) => safeCell(record[header])).join(',')));
    return `\uFEFF${rows.join('\r\n')}`;
  }

  window.SpamShieldCsvExport = {safeCell, stringify};
})();
