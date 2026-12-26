#!/usr/bin/env node
// usage: score.mjs [-v] [--hard]   compares the analyzer with labels/*.json per tool effect (kind+target; param reported separately)
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { analyzeSafe } from './analyze.mjs';
import { WORK } from './work.mjs';
const LD = process.argv.includes('--hard') ? 'labels_hard' : 'labels';
const real = process.argv.includes('--real');
const H = path.dirname(fileURLToPath(import.meta.url)),
  v = process.argv.includes('-v');
let TP = 0,
  FP = 0,
  FN = 0,
  cFP = 0,
  cFN = 0,
  cTP = 0,
  tl = 0,
  tf = 0,
  pok = 0,
  pn = 0;
const key = (e) => e.kind + ' ' + e.target;
const ign = (e) => e.kind === 'env_read' || e.kind === 'local_state';
const cover = (a, b) =>
  a === b ||
  (() => {
    const [k, t] = a.split(/ (.*)/s),
      [k2, t2] = b.split(/ (.*)/s);
    return (
      k === k2 &&
      /^[~$/]/.test(t) &&
      (t2.startsWith(t.replace(/\*.*$/, '')) || t.startsWith(t2.replace(/\*.*$/, ''))) &&
      path.posix.dirname(t).startsWith(path.posix.dirname(t2).slice(0, 6))
    );
  })(); // a parent directory or wildcard of the same fixed path counts as the same entry
for (const f of fs
  .readdirSync(H + '/' + LD)
  .filter(
    (x) => x.endsWith('.json') && (!process.env.ONLY || new RegExp(process.env.ONLY).test(x)),
  )) {
  const lab = JSON.parse(fs.readFileSync(H + '/' + LD + '/' + f));
  const may = (lab.maybe || []).map((x) => new RegExp('^(' + x + ')$'));
  const { rec } = await analyzeSafe(path.join(WORK, 'pkgs', f.slice(0, -5), 'package'));
  const star = lab.tools.find((t) => t.name === '*');
  let tp = 0,
    fp = 0,
    fn = 0;
  const bad = [];
  const names = new Set([
    ...lab.tools.map((t) => t.name).filter((n) => n !== '*'),
    ...(star ? rec.tools.map((t) => t.name) : []),
  ]);
  for (const n of names) {
    const l = lab.tools.find((t) => t.name === n) || star;
    if (l.skip) continue;
    tl++;
    const t = rec.tools.find((x) => x.name === n);
    if (!t) {
      fn += l.effects.length;
      bad.push('missing tool ' + n);
      continue;
    }
    tf++;
    const le = l.effects,
      te = t.effects.filter(
        (e) =>
          !ign(e) && (l.effects.some((x) => key(x) === key(e)) || !may.some((r) => r.test(key(e)))),
      );
    const comp = t.coverage === 'complete';
    for (const e of te) {
      const m = le.find((x) => cover(key(x), key(e)));
      if (m) {
        tp++;
        if (comp) cTP++;
        if (m.param) {
          pn++;
          if (le.some((x) => key(x) === key(e) && x.param === e.param)) pok++;
          else bad.push(`${n}: param ${e.param} should be ${m.param}`);
        }
      } else {
        fp++;
        if (comp) cFP++;
        bad.push(`${n}: extra ${key(e)} ${e.evidence}`);
      }
    }
    for (const e of le)
      if (!te.some((x) => cover(key(e), key(x)))) {
        fn++;
        if (comp) cFN++;
        bad.push(`${n}: missed ${key(e)}${comp ? ' (called complete)' : ''}`);
      }
  }
  for (const t of rec.tools)
    if (!names.has(t.name) && !lab.partial_list) bad.push('tool not in labels: ' + t.name);
  TP += tp;
  FP += fp;
  FN += fn;
  console.log(`${f.slice(0, -5).padEnd(42)} right ${tp} extra ${fp} missed ${fn}`);
  if (v) for (const b of bad.slice(0, 30)) console.log('    ' + b);
}
const pc = (a, b) => (b ? ((100 * a) / b).toFixed(1) + '%' : '-');
console.log(
  `\ntools found ${tf}/${tl}\nprecision ${pc(TP, TP + FP)} (${TP}/${TP + FP})  recall ${pc(TP, TP + FN)} (${TP}/${TP + FN})\non tools marked complete: precision ${pc(cTP, cTP + cFP)}, missed ${cFN}\nparameter name right ${pok}/${pn}`,
);
process.exit(0);
