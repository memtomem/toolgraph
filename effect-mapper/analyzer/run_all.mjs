#!/usr/bin/env node
// usage: run_all.mjs [--list FILE|-] [--out maps/static.jsonl] [--slices DIR] [--force] [--limit N] [--deps]
// Analyses every unpacked package (or a list of package names) with 2 worker processes. Resumable: versions already in the output are skipped.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { fork } from 'node:child_process';
import { WORK as J } from './work.mjs';
const me = fileURLToPath(import.meta.url);
if (process.env.TG_WORKER) {
  const { analyzeSafe } = await import('./analyze.mjs');
  const { installDeps, dropDeps } = await import('./deps.mjs');
  const useDeps = process.env.TG_DEPS === '1';
  const good = (r) =>
    r.tools.length * 1 +
    r.tools.filter((t) => t.coverage === 'complete').length +
    r.tools.filter((t) => t.effects.some((e) => e.kind !== 'env_read')).length;
  const wants = (r) =>
    /dependency/.test(r.reason || '') ||
    r.tools.some((t) => t.gaps.some((g) => /library not modelled/.test(g))) ||
    (r.status === 'unknown' && /no MCP tool registration/.test(r.reason || ''));
  const both = async (dir, meta) => {
    let real = null;
    try {
      const l = JSON.parse(
        fs.readFileSync(path.join(J, 'lists', path.basename(path.dirname(dir)) + '.json'), 'utf8'),
      );
      if (l.version === meta.version && l.tools?.length) real = l.tools;
    } catch {}
    const r = await analyzeSafe(dir, { slices: true, ...meta, real });
    if (!useDeps || !wants(r.rec)) return r;
    const d = await installDeps(meta.name, meta.version);
    if (!d) return r;
    try {
      const q = await analyzeSafe(dir, { slices: true, ...meta, real, deps: d });
      if (good(q.rec) > good(r.rec)) {
        q.rec.with_dependencies = true;
        return q;
      }
    } finally {
      dropDeps(d);
    }
    return r;
  };
  process.on('message', async ({ dir, meta, slices }) => {
    const t = Date.now();
    let r;
    try {
      r = await both(dir, meta);
    } catch (e) {
      r = {
        rec: {
          ecosystem: 'npm',
          package: meta.name,
          version: meta.version,
          status: 'unknown',
          reason: 'analyzer error: ' + e.message,
          startup: [],
          tools: [],
        },
      };
    }
    if (r.slice) {
      fs.mkdirSync(slices, { recursive: true });
      fs.writeFileSync(path.join(slices, path.basename(path.dirname(dir)) + '.txt'), r.slice);
    }
    r.rec.ms = Date.now() - t;
    process.send(r.rec);
  });
  process.send('ready');
} else {
  const a = process.argv.slice(2);
  const opt = (k, d) => {
    const i = a.indexOf(k);
    return i >= 0 ? a[i + 1] : d;
  };
  const out = path.resolve(opt('--out', J + '/maps/static.jsonl')),
    slices = path.resolve(opt('--slices', J + '/slices'));
  fs.mkdirSync(path.dirname(out), { recursive: true });
  const meta = {};
  if (fs.existsSync(J + '/corpus.json'))
    for (const r of JSON.parse(fs.readFileSync(J + '/corpus.json', 'utf8'))) meta[r.name] = r;
  const done = new Set();
  if (fs.existsSync(out) && !a.includes('--force'))
    for (const l of fs.readFileSync(out, 'utf8').split('\n'))
      if (l) {
        try {
          const r = JSON.parse(l);
          done.add(r.package + '@' + r.version);
        } catch {}
      }
  if (a.includes('--force')) fs.rmSync(out, { force: true });
  const list = opt('--list');
  let names = list
    ? fs
        .readFileSync(list === '-' ? 0 : list, 'utf8')
        .split('\n')
        .map((x) => x.trim().replaceAll('/', '__'))
        .filter(Boolean)
    : fs.readdirSync(J + '/pkgs').filter((x) => !x.endsWith('.part'));
  names = names
    .map((n) => ({ n, dir: J + '/pkgs/' + n + '/package' }))
    .filter((x) => fs.existsSync(x.dir + '/package.json'));
  const q = [];
  for (const x of names) {
    let pj;
    try {
      pj = JSON.parse(fs.readFileSync(x.dir + '/package.json', 'utf8'));
    } catch {
      continue;
    }
    if (done.has(pj.name + '@' + pj.version)) continue;
    const m = meta[pj.name] || {};
    q.push({
      ...x,
      w: m.weekly ?? m.weekly_downloads ?? 0,
      meta: {
        name: pj.name,
        version: pj.version,
        integrity: m.integrity ?? null,
        weekly: m.weekly ?? m.weekly_downloads ?? null,
      },
    });
  }
  q.sort((p, r) => r.w - p.w);
  const lim = +opt('--limit', q.length);
  q.length = Math.min(q.length, lim);
  console.log(`${done.size} done, ${q.length} to do`);
  let i = 0,
    n = 0;
  const tally = {};
  const go = () =>
    new Promise((res) => {
      let w, tm, cur;
      const start = () => {
        w = fork(me, [], {
          env: { ...process.env, TG_WORKER: '1', TG_DEPS: a.includes('--deps') ? '1' : '' },
          stdio: ['ignore', 'ignore', 'inherit', 'ipc'],
          execArgv: ['--max-old-space-size=1800'],
        });
        w.on('message', (m) => {
          if (m !== 'ready') {
            clearTimeout(tm);
            put(m);
            cur = null;
          }
          next();
        });
        w.on('exit', (c) => {
          clearTimeout(tm);
          if (cur) {
            put({
              ecosystem: 'npm',
              package: cur.meta.name,
              version: cur.meta.version,
              integrity: cur.meta.integrity,
              weekly_downloads: cur.meta.weekly,
              status: 'unknown',
              reason: 'analyzer process stopped',
              startup: [],
              tools: [],
            });
            cur = null;
            start();
          } else if (i >= q.length) res();
        });
      };
      const next = () => {
        if (i >= q.length) {
          w.kill();
          return;
        }
        cur = q[i++];
        tm = setTimeout(() => w.kill('SIGKILL'), 700000);
        w.send({ dir: cur.dir, meta: cur.meta, slices });
      };
      start();
    });
  const put = (r) => {
    fs.appendFileSync(out, JSON.stringify(r) + '\n');
    n++;
    tally[r.status] = (tally[r.status] || 0) + 1;
    if (n % 25 === 0) console.log(n, JSON.stringify(tally));
  };
  await Promise.all([go(), go()]);
  console.log('finished', n, JSON.stringify(tally));
  process.exit(0);
}
