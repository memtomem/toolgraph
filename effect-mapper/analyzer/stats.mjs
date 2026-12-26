// usage: stats.mjs [static.jsonl] [-v]   totals, reasons for unknown servers, commonest gaps
import fs from 'node:fs';
import { WORK } from './work.mjs';
const R = fs
  .readFileSync(
    process.argv.slice(2).find((x) => x !== '-v') || WORK + '/maps/static.jsonl',
    'utf8',
  )
  .trim()
  .split('\n')
  .map(JSON.parse);
const v = process.argv.includes('-v');
if (v)
  for (const r of R)
    console.log(
      r.package,
      r.status,
      (r.ms / 1000).toFixed(1) + 's',
      'tools',
      r.tools.length,
      'c' + r.tools.filter((t) => t.coverage == 'complete').length,
      r.reason || '',
      '[' + r.entry + ']',
    );
const s = {},
  re = {};
let T = 0,
  c = 0,
  p = 0,
  u = 0,
  fc = 0;
for (const r of R) {
  s[r.status] = (s[r.status] || 0) + 1;
  if (r.status == 'unknown') {
    const k = (r.reason || '').split(':')[0].slice(0, 80);
    re[k] = (re[k] || 0) + 1;
  }
  T += r.tools.length;
  for (const t of r.tools) {
    t.coverage == 'complete' ? c++ : t.coverage == 'partial' ? p++ : u++;
  }
}
console.log(R.length, s, 'tools', T, 'complete', c, 'partial', p, 'unknown', u);
console.log(
  Object.entries(re)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 15),
);
const g = new Map();
for (const r of R) {
  const seen = new Set();
  for (const t of r.tools)
    for (const q of t.gaps) {
      const k = q
        .replace(/ at \S+$/, '')
        .replace(/\(value of.*|\(computed.*/, '')
        .replace(/(library not modelled: (@[^\/]+\/)?[^.()\/]+).*/, '$1')
        .slice(0, 70);
      if (!seen.has(k)) {
        seen.add(k);
        g.set(k, (g.get(k) || 0) + 1);
      }
    }
}
console.log(
  [...g]
    .sort((a, b) => b[1] - a[1])
    .slice(0, 45)
    .map((x) => x[1] + ' ' + x[0])
    .join('\n'),
);
