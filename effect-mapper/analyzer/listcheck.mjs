// compares found tool lists with the real tools/list answers in work/lists; usage: listcheck.mjs results.jsonl [-v]
import fs from 'node:fs';
import { WORK } from './work.mjs';
const R = fs.readFileSync(process.argv[2], 'utf8').trim().split('\n').map(JSON.parse);
const v = process.argv.includes('-v');
let n = 0,
  ex = 0,
  mt = 0,
  rt = 0,
  xt = 0,
  flag = 0,
  unk = 0,
  silent = [];
for (const r of R) {
  const f = WORK + '/lists/' + r.package.replaceAll('/', '__') + '.json';
  if (!fs.existsSync(f)) continue;
  let l;
  try {
    l = JSON.parse(fs.readFileSync(f));
  } catch {
    continue;
  }
  if (!l.tools?.length || l.version !== r.version) continue;
  n++;
  const a = new Set(l.tools.map((t) => t.name)),
    b = new Set(r.tools.map((t) => t.name));
  const miss = [...a].filter((x) => !b.has(x)),
    extra = [...b].filter((x) => !a.has(x));
  rt += a.size;
  mt += miss.length;
  xt += extra.length;
  if (r.status !== 'mapped') {
    unk++;
    if (v)
      console.log('UNK', r.package, a.size, 'real |', r.reason.slice(0, 110), '[' + r.entry + ']');
    continue;
  }
  if (!miss.length && !extra.length) ex++;
  else {
    if (miss.length && !r.reason) silent.push(r.package);
    if (v)
      console.log(
        'DIFF',
        r.package,
        'real',
        a.size,
        'missing',
        miss.length,
        'extra',
        extra.length,
        r.reason ? '(flagged)' : '(SILENT)',
        miss.slice(0, 5).join(','),
        '|',
        extra.slice(0, 5).join(','),
      );
  }
}
console.log(
  `servers with a real list ${n}: exact ${ex}, differ ${n - ex - unk}, unknown ${unk}; real tools ${rt}, found ${rt - mt} (${((100 * (rt - mt)) / rt).toFixed(1)}%), extra ${xt}; missing tools without a warning: ${silent.length}`,
);
