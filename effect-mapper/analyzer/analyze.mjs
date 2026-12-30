#!/usr/bin/env node
// usage: analyze.mjs <package dir> [--slices DIR] [--deps DIR] [--meta JSON] [--debug]
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Worker, isMainThread, workerData, parentPort } from 'node:worker_threads';
import { Interp, now, C, D, O, UNDEF, DATA, flat, isStr, partsAlts, Budget } from './interp.mjs';

const HARD = +(process.env.HARD_MS || 240000),
  SOFT = +(process.env.SOFT_MS || 14000);
const INJ = { t: 'd', k: 'gap', n: null, w: 'value passed in by code that was not seen' };
export function analyze(dir, opts = {}) {
  const root = fs.realpathSync(dir);
  const pj = JSON.parse(fs.readFileSync(root + '/package.json', 'utf8'));
  const t0 = now();
  const rec = {
    ecosystem: 'npm',
    package: pj.name,
    version: pj.version,
    integrity: opts.integrity ?? null,
    weekly_downloads: opts.weekly ?? null,
    status: 'unknown',
    reason: null,
    startup: [],
    tools: [],
  };
  const entries = pickEntries(root, pj);
  if (!entries.length) {
    rec.reason = 'no JavaScript entry point in the package';
    return { rec };
  }
  let best = null;
  const end = t0 + SOFT;
  const tried = [];
  const tryOne = (file, argv, label, seed) => {
    if (now() > end - 1500 && best && !seed) return;
    const I = new Interp(root, {
      deadline: Math.min(end, now() + (best ? (end - now()) * 0.6 : SOFT * 0.5)),
      argv,
      entry: '$PKG/' + path.relative(root, file),
      depsDir: opts.deps ? path.resolve(opts.deps) : null,
      topLimit: seed ? 250000 : 0,
    });
    I.label = label;
    tried.push(label);
    try {
      I.load(file);
    } catch (e) {
      if (!(e instanceof Budget)) {
        if (opts.debug) console.error(e);
        I.errors.push('analyzer error: ' + e.message);
      } else I.timedOut = true;
    }
    I.stack = [];
    I.cond = 0;
    I.depth = 0;
    I.cur = I.startup;
    I.nodeCount = new Map();
    if (seed) {
      I.phase = 'seeds';
      I.deadline = Math.max(I.deadline, now() + 2500);
      try {
        I.runSeeds();
      } catch (e) {
        if (!(e instanceof Budget)) I.errors.push(e.message);
      }
      I.stack = [];
      I.cond = 0;
      I.depth = 0;
      I.nodeCount = new Map();
      I.dynamicTools = 'start-up was not followed; tools taken from the registering functions';
    }
    I.phase = 'tools';
    let tools = [];
    I.costMul = 15;
    try {
      tools = collect(I);
    } catch (e) {
      if (!(e instanceof Budget)) {
        I.errors.push('analyzer error: ' + e.message);
        if (opts.debug) console.error(e);
      }
    }
    if (opts.debug)
      console.error(
        label,
        'steps',
        I.steps,
        'ms',
        now() - t0,
        'regs',
        I.regs.length,
        'handlers',
        I.handlers.map((h) => h.kind).join(),
        'tools',
        tools.length,
        'objs',
        I.toolObjs.length,
        I.timedOut ? 'TIMEOUT' : '',
        I.errors.join(';'),
        'gaps',
        [...I.startup.gaps.keys()].slice(0, opts.debug > 1 ? 80 : 12),
      );
    const score =
      tools.filter((t) => t.handler || t.call).length * 2 +
      tools.length +
      (I.handlers.some((h) => h.kind === 'list') ? 0.5 : 0);
    if (
      !best ||
      score > best.score ||
      (score === best.score && score === 0 && !label.startsWith('direct') && I.steps > best.I.steps)
    )
      best = { I, tools, score, file, label };
  };
  const text = (f) => {
    try {
      return fs.readFileSync(f, 'utf8');
    } catch {
      return '';
    }
  };
  for (const e of entries) {
    tryOne(e, [], path.relative(root, e));
    if (best?.tools.length) break;
  }
  if (!best.tools.length)
    for (const e of entries.slice(0, 3)) {
      const subs = ['mcp', 'serve', 'server', 'start', 'stdio', 'run', 'mcp-server'];
      const all = subs.filter((s) =>
        [...best.I.mods.values()].some(
          (m) =>
            m.src &&
            (m.src.includes(`"${s}"`) || m.src.includes(`'${s}'`) || m.src.includes(`"${s} `)),
        ),
      );
      for (const s of all) {
        tryOne(e, [s], path.relative(root, e) + ' ' + s);
        if (best.tools.length) break;
      }
      if (best.tools.length) break;
      if (best.I.mods.size && [...best.I.mods.values()].some((m) => m.src?.includes('argv')))
        tryOne(e, null, path.relative(root, e) + ' <args>');
      if (best.tools.length) break;
    }
  if (!best.tools.length) {
    for (const e of entries.slice(0, 2))
      if (
        [...best.I.mods.values()].some((m) =>
          /setRequestHandler\(|registerTool\(|\.tool\(|addTool\(/.test(m.src || ''),
        )
      ) {
        tryOne(e, [], path.relative(root, e), true);
        if (best.tools.length) break;
      }
  }
  if (!best.tools.length && !best.I.timedOut) {
    const c = scanFiles(root)
      .filter((f) =>
        /registerTool|\.tool\(|tools\/call|CallToolRequestSchema|addTool\(/.test(text(f)),
      )
      .filter(
        (f) =>
          !/node_modules|\.test\.|\.spec\.|\.min\.js$|(^|\/)(tests?|__tests__|fixtures?|examples?|docs?|mocks?|benchmarks?|evals?|templates?|skills)\//.test(
            path.relative(root, f),
          ),
      )
      .sort((a, b) => score(b) - score(a))
      .slice(0, 6);
    for (const f of c) {
      tryOne(f, null, 'direct ' + path.relative(root, f));
      if (best.tools.length) {
        best.direct = true;
        break;
      }
    }
  }
  const { I, tools } = best;
  rec.entry = best.label;
  const st = clean(I.startup.effects);
  rec.startup =
    best.direct ||
    (/ <args>$/.test(best.label) &&
      [...I.mods.values()].some((m) => /\.command\(/.test(m.src || '')))
      ? []
      : st;
  const noise = [...I.startup.gaps.keys()];
  rec.startup_gaps = noise.slice(0, 8);
  if (!tools.length && !(opts.real?.length && I.handlers.some((h) => h.kind === 'call'))) {
    rec.reason = why(I, pj, root);
    return { rec, I };
  }
  if (opts.real?.length) {
    const have = new Set(tools.map((t) => t.name));
    const calls = I.handlers.filter((h) => h.kind === 'call');
    const miss = opts.real.filter((t) => !have.has(t.name));
    const extra = [...have].filter((x) => !opts.real.some((t) => t.name === x));
    const byShape = new Map();
    for (const { o, h } of I.toolObjs)
      for (const nm of nameOf(I.get(o, 'name'))) if (!byShape.has(nm)) byShape.set(nm, { o, h });
    for (const t of [...miss]) {
      const s = byShape.get(t.name);
      if (s && !calls.length) {
        tools.push({
          name: t.name,
          desc: t.description,
          handler: I.get(s.o, s.h),
          self: s.o,
          byShape: true,
          real: t,
        });
        miss.splice(miss.indexOf(t), 1);
      }
    }
    if (calls.length)
      for (const t of miss)
        tools.push({ name: t.name, desc: t.description, call: calls, handler: null, real: t });
    else rec.missing = miss;
    if (miss.length || extra.length)
      I.listNote =
        `the running server lists ${opts.real.length} tools; code reading found ${have.size}` +
        (miss.length ? `, ${miss.length} listed ones not seen as registrations` : '') +
        (extra.length ? `, ${extra.length} not listed (may need settings)` : '');
    rec.not_listed = extra.length ? extra : undefined;
  }
  const n = tools.length;
  const names = new Set();
  const slices = [];
  const budgetEnd = Math.max(end, now() + Math.max(1500, n > 60 ? Math.min(n * 100, 22000) : 0));
  // two rounds: the first fills state that tools share (open page, connection, workspace), the second is the result
  const slice = (left, k) => Math.max(20, Math.min(3000, (left / k) * 3));
  const first = new Map();
  I.costMul = n > 100 ? 0.12 : n > 60 ? 0.4 : 1;
  I.finalDeadline = budgetEnd + 4000;
  const r1End = now() + (budgetEnd - now()) * 0.4;
  let warmDone = true;
  tools.forEach((t, i) => {
    if ((now() > r1End || (n > 100 && i > 30)) && i > 0) {
      warmDone = false;
      return;
    }
    I.deadline = now() + slice(r1End - now(), n - i);
    first.set(t, runTool(I, t));
    I.age();
  });
  const order = tools
    .map((t, i) => i)
    .sort((p, q) => !!first.get(tools[p]) - !!first.get(tools[q]));
  const res = new Map();
  let k = n;
  for (const i of order) {
    const t = tools[i];
    const prev = first.get(t);
    const left = budgetEnd - now();
    if (left < 0 && prev) {
      res.set(t, prev);
      k--;
      continue;
    }
    I.deadline = now() + slice(left, k--);
    let r = runTool(I, t);
    I.age();
    if (
      prev &&
      r.out.gaps.some((g) => /budget/.test(g)) &&
      !prev.out.gaps.some((g) => /budget/.test(g))
    )
      r = prev;
    res.set(t, r);
  }
  for (const t of tools) {
    const r = res.get(t);
    const prev = rec.tools.find((x) => x.name === t.name);
    if (prev) {
      for (const e of r.out.effects)
        if (
          !prev.effects.some(
            (q) => q.kind === e.kind && q.target === e.target && q.param === e.param,
          )
        )
          prev.effects.push(e);
      if (r.out.coverage === 'partial') {
        prev.coverage = 'partial';
        prev.gaps = [...new Set([...prev.gaps, ...r.out.gaps])].slice(0, 20);
      }
      continue;
    }
    rec.tools.push(r.out);
    slices.push({ t, col: r.col });
  }
  for (const t of rec.missing || [])
    rec.tools.push({
      name: t.name,
      coverage: 'unknown',
      gaps: ['listed by the running server, handler not found in the code'],
      effects: [],
    });
  delete rec.missing;
  rec.status = 'mapped';
  if (I.listNote) rec.reason = 'tool list incomplete: ' + I.listNote;
  else if (opts.real?.length) rec.reason = null;
  else if (I.dynamicTools) rec.reason = 'tool list may be incomplete: ' + I.dynamicTools;
  if (I.timedOut && !rec.reason) rec.reason = 'tool list may be incomplete: time budget';
  if (rec.tools.every((t) => t.coverage === 'unknown')) {
    rec.status = 'unknown';
    rec.reason = 'no tool handler could be found' + (rec.reason ? '; ' + rec.reason : '');
  }
  return { rec, I, slices, ms: now() - t0 };
  function score(f) {
    const r = path.relative(root, f);
    return (
      (/server/i.test(r) ? 3 : 0) +
      (/mcp/i.test(r) ? 2 : 0) +
      (/index/.test(r) ? 1 : 0) -
      r.split('/').length * 0.2 -
      (/src\//.test(r) ? 0.5 : 0)
    );
  }
}
function why(I, pj, root) {
  const libs = [...I.usedLibs].filter((l) => !l.startsWith('node:'));
  const miss = [...I.unresolvedImports];
  const deps = Object.keys({ ...pj.dependencies, ...pj.optionalDependencies });
  const cand = deps.filter(
    (d) => /mcp|server/i.test(d) && !/^@modelcontextprotocol\/(sdk|server|ext)/.test(d),
  );
  if (I.timedOut) return 'analysis time limit reached before any tool was found';
  if (I.errors.length) return 'code could not be analysed: ' + I.errors[0];
  const bin = scanAny(root).filter((f) =>
    /(\.(node|exe|dll|so|dylib|wasm|jar|py|pyz)$)|(\/bin\/[^.]+$)/.test(f),
  );
  if (cand.some((c) => libs.some((l) => l.startsWith(c))))
    return (
      'tools are defined in a dependency not shipped in the package: ' +
      cand.filter((c) => libs.some((l) => l.startsWith(c))).join(', ')
    );
  if (I.handlers.some((h) => h.kind === 'list' || h.kind === 'call'))
    return 'the tool list is built at run time (for example fetched from another server)';
  if (cand.length)
    return 'no tools found; they may be defined in dependency ' + cand.slice(0, 3).join(', ');
  if (
    (Object.keys(pj.optionalDependencies || {}).length || bin.length) &&
    ![...I.mods.values()].some((m) =>
      /tools\/call|registerTool|CallToolRequestSchema/.test(m.src || ''),
    ) &&
    !scanFiles(root).some(
      (f) =>
        !/node_modules/.test(f) &&
        /tools\/call|registerTool\(|CallToolRequestSchema/.test(fs.readFileSync(f, 'utf8')),
    )
  )
    return 'program is a native or non-JavaScript binary';
  if (miss.length) return 'missing files: ' + miss.slice(0, 3).join(', ');
  return 'no MCP tool registration found';
}
function clean(m) {
  // merge, drop side detail (metadata probes, temp and lock files, other systems' folders) and fold many files of one folder
  let L = [...m.values()].map((e) => ({
    kind: e.kind,
    target: e.target,
    param: e.param === '*' ? null : (e.param ?? null),
    evidence: e.evidence,
    how: 'static',
    note: e.note ?? null,
  }));
  const isF = (e) => /^file_/.test(e.kind),
    fixed = (e) => isF(e) && /^[~$/]/.test(e.target);
  L = L.filter(
    (e) =>
      !(
        e.note?.includes('metadata only') &&
        (fixed(e) || L.some((q) => q !== e && q.target === e.target && isF(q)))
      ),
  );
  L = L.filter(
    (e, i) =>
      !(
        e.param === null &&
        L.some(
          (q, j) => j !== i && q.kind === e.kind && q.target === e.target && (q.param || j < i),
        )
      ) &&
      !(
        e.target === '<configured>' &&
        L.some((q) => q.kind === e.kind && q.evidence === e.evidence && !/[*<{]/.test(q.target))
      ),
  );
  const os = (e) => /^~\/(Library|AppData)\/|^[A-Za-z]:|\\/.test(e.target);
  L = L.filter(
    (e) =>
      !(
        fixed(e) &&
        os(e) &&
        L.some((q) => q.kind === e.kind && q.evidence === e.evidence && !os(q))
      ),
  );
  const base = (t) =>
    t.replace(/([.\-_]?(tmp|temp|lock|bak|backup|old|new|corrupt|stale|partial)\b.*|\.\*.*)$/i, '');
  L = L.filter(
    (e) =>
      !(
        fixed(e) &&
        /[.\-_](tmp|temp|lock|bak|backup|corrupt|stale|partial)\b|\.\*/i.test(e.target) &&
        L.some((q) => q !== e && q.kind === 'file_write' && q.target === base(e.target))
      ),
  );
  L = L.filter(
    (e) =>
      !(
        e.kind === 'file_write' &&
        fixed(e) &&
        L.some(
          (q) =>
            q.kind === 'file_write' &&
            q !== e &&
            q.target.startsWith(e.target.replace(/\/$/, '') + '/'),
        )
      ),
  );
  const dir = (t) => t.replace(/\/[^/]*$/, '');
  const groups = new Map();
  for (const e of L)
    if (fixed(e) && !e.param && /^(~|\$TMPDIR|\/tmp)\/./.test(dir(e.target) + '/x')) {
      const k = e.kind + ' ' + dir(e.target);
      if (dir(e.target) === '~') continue;
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(e);
    }
  for (const [k, g] of groups)
    if (g.length > 3) {
      L = L.filter((e) => !g.includes(e));
      L.push({
        ...g[0],
        target: dir(g[0].target) + '/*',
        note: `${g.length} files: ${g
          .slice(0, 5)
          .map((e) => e.target.split('/').pop())
          .join(', ')}`,
      });
    }
  L = L.filter(
    (e) =>
      !(
        (e.target === '/' || e.target === '/*' || e.target === '~' || e.target === '~/*') &&
        isF(e) &&
        L.some((q) => q.kind === e.kind && q.target !== e.target)
      ),
  );
  return L.sort((x, y) => (x.kind === 'env_read') - (y.kind === 'env_read'));
}
function scanFiles(root) {
  const out = [];
  (function w(d, k) {
    if (k > 7) return;
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      const q = path.join(d, e.name);
      if (e.isDirectory()) {
        if (e.name !== 'node_modules') w(q, k + 1);
      } else if (
        /\.[mc]?[jt]s$/.test(e.name) &&
        !/\.d\.[mc]?ts$/.test(e.name) &&
        fs.statSync(q).size < 2e7
      )
        out.push(q);
    }
  })(root, 0);
  return out.slice(0, 4000);
}
function scanAny(root) {
  const out = [];
  (function w(d, k) {
    if (k > 5 || out.length > 4000) return;
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      const q = path.join(d, e.name);
      if (e.isDirectory()) {
        if (e.name !== 'node_modules') w(q, k + 1);
      } else out.push('/' + path.relative(root, q));
    }
  })(root, 0);
  return out;
}
export function pickEntries(root, pj) {
  const js = (p) => {
    if (typeof p !== 'string') return null;
    const f = path.resolve(root, p);
    for (const q of [f, f + '.js', f + '.mjs', f + '.cjs', f + '/index.js']) {
      try {
        if (fs.statSync(q).isFile()) {
          if (/\.[mc]?[jt]s$/.test(q)) return q;
          const h = fs.readFileSync(q, 'utf8').slice(0, 200);
          return /^#!.*(node|bun|deno|tsx)/.test(h) || /require\(|import /.test(h) ? q : null;
        }
      } catch {}
    }
    return null;
  };
  const base = (pj.name || '').split('/').pop();
  let bins = typeof pj.bin === 'string' ? [[base, pj.bin]] : Object.entries(pj.bin || {});
  const sc = ([n, f]) =>
    (/mcp/i.test(n) || /mcp/i.test(f) ? 4 : 0) +
    (n === base ? 2 : 0) +
    (/server/i.test(n + f) ? 1 : 0) -
    (/setup|install|init|auth|login|http|sse/i.test(n) ? 3 : 0);
  bins = bins
    .map((b, i) => [b, sc(b) - i * 0.01])
    .sort((a, b) => b[1] - a[1])
    .map((x) => x[0]);
  const out = [];
  const add = (f) => {
    if (f && !out.includes(f)) out.push(f);
  };
  for (const [, f] of bins) add(js(f));
  if (out.length > 5) out.length = 5;
  add(js(pj.main));
  add(js(pj.module));
  const ex = pj.exports;
  const pick = (v) =>
    typeof v === 'string'
      ? v
      : v && typeof v === 'object' && !Array.isArray(v)
        ? pick(v.node ?? v.import ?? v.default ?? v.require ?? v['.'])
        : null;
  add(js(pick(ex)));
  if (!out.length)
    for (const f of ['index.js', 'dist/index.js', 'build/index.js', 'src/index.js', 'server.js'])
      add(js(f));
  return out;
}
const str = (v) => {
  if (!v) return null;
  for (const x of flat(v)) {
    if (isStr(x)) return x.v;
    if (x.t === 's') return x.p.map((q) => (typeof q === 'string' ? q : '{…}')).join('');
  }
  return null;
};
const BADNAME =
  /^(true|false|default|undefined|null|none|unknown|error|string|object)$|\$PKG|\$CWD|^_|[_-]$/i;
const nameOf = (v) => {
  const r = new Set(),
    soft = new Set();
  for (const p of partsAlts(v || UNDEF)) {
    if (p.length === 1 && typeof p[0] === 'string') {
      if (p[0] && !BADNAME.test(p[0])) r.add(p[0]);
    } else if (
      typeof p[0] === 'object' &&
      p[0].k === 'cfg' &&
      p[0].n !== 'file' &&
      p.slice(1).every((x) => typeof x === 'string')
    ) {
      const s = p
        .slice(1)
        .join('')
        .replace(/^[_\-.:/]+/, '');
      if (s.length > 2 && !BADNAME.test(s)) soft.add(s);
    }
  }
  return r.size ? [...r] : [...soft];
};
function params(I, s) {
  try {
    const seen = new Set();
    const f = (v, d) => {
      if (!v || d > 4) return [];
      for (const x of flat(v)) {
        if (x.t === 'l' && x.d?.shape) return f0(x.d.shape);
        if (x.t === 'o') {
          if (x.props.has('properties')) {
            const q = I.get(x, 'properties');
            if (q.t === 'o') return I.keys(q);
          }
          if (x.cls) {
            for (const k of ['shape', '_def', 'def', '_zod']) {
              const q = I.get(x, k);
              if (q.t === 'o' && !seen.has(q)) {
                seen.add(q);
                if (k === 'shape') return f0(q);
                const r = f(q, d + 1);
                if (r.length) return r;
              }
              if (k === 'shape' && q.t === 'f') return f0(I.call(q, []));
            }
            return [];
          }
          return f0(x).filter(
            (k) => !['type', 'required', 'additionalProperties', '$schema'].includes(k),
          );
        }
      }
      return [];
    };
    const f0 = (o) => (o?.t === 'f' ? f0(I.call(o, [])) : o?.t === 'o' ? I.keys(o) : []);
    return f(s, 0).slice(0, 40);
  } catch (e) {
    if (e instanceof Budget) throw e;
    return [];
  }
}
function collect(I) {
  const tools = [];
  const seen = new Set();
  const add = (t) => {
    const k = t.name + '|' + (t.handler?.id ?? t.handler?.t ?? '');
    if (seen.has(k)) return;
    seen.add(k);
    tools.push(t);
  };
  for (const r of I.regs) {
    const ns = nameOf(r.name);
    if (!ns.length) {
      I.dynamicTools =
        'a tool name is computed at ' + (r.site ? I.loc(r.site.node, r.site.mod) : '?');
      continue;
    }
    if (ns.length > 40) {
      I.dynamicTools = 'computed names';
      continue;
    }
    for (const n of ns) {
      if (!/^[\w.\-/:@ ]{1,128}$/.test(n)) continue;
      add({
        name: n,
        desc: str(r.desc),
        schema: r.schema,
        handler: r.handler,
        self: r.self,
        reg: r,
      });
    }
  }
  const calls = I.handlers.filter((h) => h.kind === 'call'),
    lists = I.handlers.filter((h) => h.kind === 'list');
  if (!calls.length && !lists.length && I.handlers.length)
    for (const h of I.handlers)
      if (h.kind === null) {
        const r = I.scratch(() => I.callU(h.handler, [O({ params: DATA }), DATA]));
        if (flat(r).some((x) => x.t === 'o' && x.props.has('tools'))) {
          h.kind = 'list';
          lists.push(h);
        } else if (flat(r).some((x) => x.t === 'o' && x.props.has('content'))) {
          h.kind = 'call';
          calls.push(h);
        }
      }
  const have = new Set(tools.map((t) => t.name));
  for (const l of lists) {
    const r = I.scratch(() =>
      I.callU(l.handler, [O({ params: O(), method: C('tools/list') }), DATA]),
    );
    for (const x of flat(r)) {
      let ts = I.get(x, 'tools');
      const it = I.iter(ts);
      if (it.rest) I.dynamicTools = 'the list of tools is partly computed at run time';
      for (const e of [...it.els, it.rest].filter(Boolean))
        for (const q of flat(e)) {
          if (q.t !== 'o') continue;
          const ns = nameOf(I.get(q, 'name'));
          if (!ns.length) {
            I.dynamicTools = 'a tool name is computed at run time';
            continue;
          }
          for (const n of ns)
            if (!have.has(n))
              add({
                name: n,
                desc: str(I.get(q, 'description')),
                schema: I.get(q, 'inputSchema'),
                call: calls,
                handler: calls.length
                  ? null
                  : ['handler', 'execute', 'run']
                      .map((k) => I.get(q, k))
                      .find((f) => f.t === 'f') || null,
                obj: q,
              });
        }
    }
  }
  if (!tools.length && I.toolObjs.length && (I.handlers.length || I.usedLibs.size)) {
    const g = I.toolObjs.filter(
      ({ o, h, cls }) =>
        nameOf(I.get(o, 'name')).some((n) => /^[\w.\-/]{2,80}$/.test(n)) &&
        (I.get(o, 'description').t !== 'c' || isStr(I.get(o, 'description'))),
    );
    if (
      g.length &&
      [...I.mods.values()].some((m) => /tools\/call|registerTool|mcp/i.test(m.src || ''))
    )
      for (const { o, h } of g)
        for (const n of nameOf(I.get(o, 'name'))) {
          add({
            name: n,
            desc: str(I.get(o, 'description')),
            schema: ['inputSchema', 'parameters', 'schema', 'input', 'args']
              .map((k) => I.get(o, k))
              .find((x) => x.t !== 'c'),
            handler: I.get(o, h),
            self: o,
            byShape: true,
          });
          I.dynamicTools ??= 'tools found by shape, registration not seen';
        }
  }
  return tools;
}
function runTool(I, t) {
  const col = I.newCol();
  I.cur = col;
  I.cond = 0;
  I.stack = [];
  I.depth = 0;
  I.nodeCount = new Map();
  I.exited = false;
  I.guards = [];
  I.liveD = 0;
  I.stmtLimit = I.steps + 3000000;
  I.softMaps = false;
  I.site = t.reg?.site;
  const args = D('param', null);
  let found = false;
  try {
    if (t.handler) {
      found = true;
      for (const f of flat(t.handler))
        if (f.t === 'f' || f.t === 'n') {
          I.branch(() =>
            I.call(f, t.byShape ? [args, INJ, INJ] : [args, DATA, DATA], t.self || null),
          );
        } else if (f.t === 'l') I.call(f, [args, DATA]);
        else if (f.t === 'd') {
          I.gap('handler not resolved' + (f.w ? ' (' + f.w + ')' : ''));
          found = flat(t.handler).length > 1;
        }
    } else if (t.call?.length) {
      found = true;
      const req = () =>
        O({
          method: C('tools/call'),
          params: O({
            name: C(t.name),
            arguments: args,
            _meta: { t: 'c', v: undefined, soft: true },
          }),
        });
      for (const c of t.call) I.branch(() => I.callU(c.handler, [req(), DATA]));
    }
  } catch (e) {
    if (e instanceof Budget) col.gaps.set('analysis budget reached', 1);
    else if (e instanceof RangeError) {
      col.gaps.set('recursion limit reached', 1);
      if (process.env.DEBUG && !I.shown) {
        I.shown = 1;
        console.error(
          e.stack.split('\n').slice(0, 14).join('\n'),
          I.stack.length,
          I.stack.slice(-8).map((f) => f.name + ' ' + I.loc(f.node, f.mod)),
        );
      }
    } else {
      col.gaps.set('analyzer error: ' + e.message, 1);
      if (process.env.DEBUG) console.error(e);
    }
  }
  I.stmtLimit = Infinity;
  const gaps = [...col.gaps.keys()];
  const out = {
    name: t.name,
    coverage: !found ? 'unknown' : gaps.length ? 'partial' : 'complete',
    gaps: gaps.slice(0, 20),
    effects: found || col.effects.size ? clean(col.effects) : [],
  };
  if (!found && !out.gaps.length) out.gaps = ['handler not found'];
  I.deadline += 200;
  try {
    out.params = undefined;
    t.params = t.real ? Object.keys(t.real.inputSchema?.properties || {}) : params(I, t.schema);
  } catch {
    t.params = [];
  }
  delete out.params;
  return { out, col };
}
export function sliceText(rec, I, slices) {
  const L_ = [
    `# ${rec.package}@${rec.version}  entry: ${rec.entry}  tools: ${rec.tools.length}`,
    rec.reason ? 'note: ' + rec.reason : '',
    '## startup',
    ...rec.startup.map(fmt),
    ...(rec.startup_gaps || []).map((g) => '  gap: ' + g),
    '',
  ];
  const seenFn = new Map();
  for (const { t, col } of slices || []) {
    const o = rec.tools.find((x) => x.name === t.name);
    L_.push(
      `## tool ${t.name}`,
      'description: ' + (t.desc || '').replace(/\s+/g, ' ').slice(0, 400),
      'params: ' + (t.params || []).join(', '),
      'coverage: ' + o.coverage,
      ...o.effects.map(fmt),
      ...o.gaps.map((g) => '  unresolved: ' + g),
    );
    let left = 6000;
    const fns = [...col.fns.entries()].sort(
      (a, b) =>
        (b[1].order === 0) - (a[1].order === 0) ||
        col.hot.has(b[0]) - col.hot.has(a[0]) ||
        a[1].order - b[1].order,
    );
    const dup = [];
    for (const [node, { f }] of fns) {
      if (left < 200) {
        L_.push(`  … ${fns.length} functions reached, rest omitted`);
        break;
      }
      const loc = I.loc(node, f.mod);
      if (seenFn.has(node) && node.end - node.start > 300) {
        dup.push(`${f.name || 'fn'} (${loc}, shown under ${seenFn.get(node)})`);
        continue;
      }
      if (!col.hot.has(node) && node.end - node.start < 80) continue;
      seenFn.set(node, t.name);
      const [file, ln] = loc.split(':');
      let src = f.mod.src.slice(node.start, node.end);
      const cap = Math.min(left, 2600);
      if (src.length > cap) src = src.slice(0, cap) + ' …';
      left -= src.length + 40;
      L_.push(`--- ${f.name || 'handler'} ${loc}`);
      src.split('\n').forEach((x, i) => {
        if (x.trim())
          L_.push(
            `${+ln + i}: ${x.replace(/^\s{4,}/, (m) => ' '.repeat(Math.ceil(m.length / 2)))}`,
          );
      });
    }
    if (dup.length) L_.push('also reaches: ' + dup.slice(0, 15).join('; '));
    L_.push('');
  }
  return L_.filter((x, i) => x !== '' || L_[i - 1] !== '').join('\n');
  function fmt(e) {
    return `  ${e.kind} ${e.target}${e.param ? ' (param ' + e.param + ')' : ''} ${e.evidence}${e.note ? ' — ' + e.note : ''}`;
  }
}
const me = fileURLToPath(import.meta.url);
if (!isMainThread && workerData?.analyze) {
  const { dir, opts } = workerData;
  let msg;
  try {
    const r = analyze(dir, opts);
    msg = { rec: r.rec, slice: opts.slices ? sliceText(r.rec, r.I, r.slices) : null };
  } catch (e) {
    msg = { err: e.stack || String(e) };
  }
  parentPort.postMessage(msg);
}
export function analyzeSafe(dir, opts = {}) {
  // in a thread, with a hard timeout and memory cap
  return new Promise((res) => {
    let pj = {};
    try {
      pj = JSON.parse(fs.readFileSync(dir + '/package.json', 'utf8'));
    } catch {}
    const unk = (reason) => ({
      rec: {
        ecosystem: 'npm',
        package: pj.name ?? null,
        version: pj.version ?? null,
        integrity: opts.integrity ?? null,
        weekly_downloads: opts.weekly ?? null,
        status: 'unknown',
        reason,
        startup: [],
        tools: [],
      },
    });
    let done = false;
    const fin = (r) => {
      if (done) return;
      done = true;
      clearTimeout(tm);
      w.terminate();
      res(r);
    };
    const w = new Worker(me, {
      workerData: { analyze: true, dir, opts },
      resourceLimits: { maxOldGenerationSizeMb: 1500, stackSizeMb: +(process.env.SS || 256) },
    });
    const tm = setTimeout(() => fin(unk('analysis hard time limit reached')), HARD);
    w.on('message', (m) =>
      fin(m.err ? unk('analyzer error: ' + m.err.split('\n').slice(0, 2).join(' ')) : m),
    );
    w.on('error', (e) =>
      fin(
        unk(
          /memory|heap/i.test(e.message)
            ? 'analysis ran out of memory'
            : 'analyzer error: ' + e.message,
        ),
      ),
    );
    w.on('exit', () => fin(unk('analyzer stopped')));
  });
}
if (isMainThread && process.argv[1] && fs.realpathSync(process.argv[1]) === me) {
  const a = process.argv.slice(2);
  const opt = (k) => {
    const i = a.indexOf(k);
    return i >= 0 ? a.splice(i, 2)[1] : null;
  };
  const slices = opt('--slices'),
    deps = opt('--deps'),
    list = opt('--list');
  const debug = a.includes('--debug') ? 1 : a.includes('--debug2') ? 2 : 0;
  const dir = a.find((x) => !x.startsWith('--'));
  const opts = {
    slices: !!slices,
    deps,
    debug,
    real: list ? JSON.parse(fs.readFileSync(list)).tools : null,
  };
  const r = await analyzeSafe(path.resolve(dir), opts);
  if (slices && r.slice) {
    fs.mkdirSync(slices, { recursive: true });
    fs.writeFileSync(path.join(slices, r.rec.package.replaceAll('/', '__') + '.txt'), r.slice);
  }
  // exit only once everything is written: a pipe takes 64 KB at a time, and exiting early cuts the record
  const text = JSON.stringify(r.rec, null, a.includes('--compact') ? 0 : 1) + '\n';
  process.stdout.write(text, () => process.exit(0));
}
