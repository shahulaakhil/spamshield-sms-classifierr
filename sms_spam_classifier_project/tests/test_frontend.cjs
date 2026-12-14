const assert = require('node:assert/strict');
const fs = require('node:fs');

const html = fs.readFileSync('templates/index.html', 'utf8');
const script = fs.readFileSync('static/script.js', 'utf8');
const smsSamples = [...html.matchAll(/<button\b[^>]*data-sample="sms"[^>]*>/g)];

assert.equal(smsSamples.length, 2, 'dashboard should provide two SMS examples');
assert.match(script, /\.sample-button\[data-sample="sms"\][\s\S]*?button\.addEventListener\('click'/,
  'SMS sample buttons should be wired to click handlers');
assert.match(script, /\$\('#message'\)\.value = button\.dataset\.text \|\| ''/,
  'clicking a sample should populate the SMS field');
assert.match(script, /\$\('#message'\)\.dispatchEvent\(new Event\('input'\)\)/,
  'populating a sample should refresh the character count and clear input errors');
assert.match(script, /\$\('#sms-result'\)\.hidden = true/,
  'loading a sample should hide an outdated prediction');

process.stdout.write('SMS sample interaction wiring checks passed.\n');
