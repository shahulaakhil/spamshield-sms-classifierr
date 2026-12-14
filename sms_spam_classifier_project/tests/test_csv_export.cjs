const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const context = {window: {}};
vm.runInNewContext(fs.readFileSync('static/csv-export.js', 'utf8'), context);
const csv = context.window.SpamShieldCsvExport.stringify(
  ['filename', 'details'],
  [
    {filename: '=HYPERLINK("https://bad.test")', details: '+1+1'},
    {filename: 'normal, "quoted".txt', details: '@SUM(1,1)'},
  ],
);
assert.match(csv, /^\uFEFF/);
assert.match(csv, /'=HYPERLINK/);
assert.match(csv, /'\+1\+1/);
assert.match(csv, /'@SUM/);
assert.match(csv, /normal, ""quoted""\.txt/);
process.stdout.write('CSV export formula-escape checks passed.\n');
