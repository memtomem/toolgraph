// Abstract interpreter for JS: executes modules and tool handlers over symbolic values, both branches when a test is unknown.
import fs from 'node:fs';
import path from 'node:path';
import { parseSync } from 'oxc-parser';
import {
  callLib,
  newLib,
  libGet,
  libSet,
  callGlobal,
  newGlobal,
  isPureLib,
  isHttpLib,
  isModelled,
  libFn,
  PURE_METHODS,
} from './libs.mjs';

let ID = 1;
// budgets use this thread's own CPU time, so a busy machine does not change the result
let clockOk = true;
const T0 = Date.now();
export function now() {
  if (clockOk) {
    try {
      return (
        Number(fs.readFileSync('/proc/thread-self/schedstat', 'latin1').split(' ', 1)[0]) / 1e6
      );
    } catch {
      clockOk = false;
    }
  }
  return Date.now() - T0;
}
export const C = (v) => ({ t: 'c', v });
export const UNDEF = C(undefined),
  NULL = C(null),
  TRUE = C(true),
  FALSE = C(false);
export const D = (k, n = null, w = null) => ({ t: 'd', k, n, w });
export const DATA = D('data'),
  REPORTED = { t: 'd', k: 'gap', n: null, w: null, rep: true };
export const GAP = (w) => ({ t: 'd', k: 'gap', n: null, w });
export const L = (root, p, d = null, inst = false) => ({ t: 'l', root, p, d, inst });
export const N = (name, fn) => ({ t: 'n', name, fn, props: null });
export const O = (props = {}, cls = null) => ({
  t: 'o',
  props: new Map(Object.entries(props)),
  cls,
  id: ID++,
  rest: null,
  get: null,
  dep: 0,
});
export const A = (els = [], rest = null) => ({ t: 'a', els, rest, id: ID++ });
const same = (a, b) =>
  a === b ||
  (a.t === b.t &&
    ((a.t === 'c' && Object.is(a.v, b.v)) ||
      (a.t === 'd' && a.k === b.k && a.n === b.n && a.old === b.old) ||
      (a.t === 'l' && a.p === b.p && a.d === b.d && a.root === b.root) ||
      (a.t === 's' &&
        a.p.length === b.p.length &&
        a.p.every(
          (x, i) =>
            x === b.p[i] ||
            (typeof x === 'object' && typeof b.p[i] === 'object' && same(x, b.p[i])),
        ))));
const dk = (x) =>
  x.t === 'c'
    ? (x.soft ? '~' : '') +
      typeof x.v +
      ':' +
      (typeof x.v === 'object' && x.v ? 're' + x.v : String(x.v))
    : x.t === 'd'
      ? x.k + (x.old ? '!' : ':') + x.n
      : x.t === 'l'
        ? x.d
          ? x
          : 'L' + x.root + '|' + x.p
        : x.t === 's'
          ? x.p
              .map((y) => (typeof y === 'string' ? y : '\u0002' + y.k + ':' + y.n))
              .join('\u0001') + 's'
          : x;
export function U(...vs) {
  vs = vs.filter(Boolean);
  if (vs.length === 1) return vs[0];
  if (vs.length === 2 && vs[0].t === 'u' && vs[0].vs.length >= 80) return vs[0];
  if (vs.length === 2 && vs[0] === vs[1]) return vs[0];
  if (vs.length === 2 && vs[0].t === 'u' && vs[1].t !== 'u') {
    const u = vs[0];
    u.ks ??= new Set(u.vs.map(dk));
    if (u.ks.has(dk(vs[1]))) return u;
  }
  const out = [],
    ks = new Set();
  for (const v of vs)
    for (const x of v.t === 'u' ? v.vs : [v]) {
      if (out.length >= 80) break;
      const k = dk(x);
      if (!ks.has(k)) {
        ks.add(k);
        out.push(x);
      }
    }
  if (!out.length) return UNDEF;
  if (out.length === 1) return out[0];
  if (out.length > 3) {
    const by = new Map();
    let drop = false;
    for (let i = out.length - 1; i >= 0; i--) {
      const s = siteOf(out[i]);
      if (!s) continue;
      const n = (by.get(s) || 0) + 1;
      by.set(s, n);
      if (n > 3) {
        out[i] = null;
        drop = true;
      }
    }
    if (drop) {
      const r = out.filter(Boolean);
      return r.length === 1 ? r[0] : { t: 'u', vs: r };
    }
  }
  if (out.filter((x) => x.t === 'a').length > 4) {
    const as = out.filter((x) => x.t === 'a');
    let big = as[0];
    for (const a of as) if (a.els.length > big.els.length) big = a;
    const seen = new Set(big.els),
      els = [];
    for (const a of as)
      for (const e of a === big ? [a.rest] : [...a.els.slice(0, 40), a.rest])
        if (e && e.t !== 'a' && !seen.has(e) && els.length < 60) {
          seen.add(e);
          els.push(e);
        }
    const m = A([...big.els], els.length ? U(...els) : null);
    m.maybe = true;
    m.dep = big.dep;
    const r = [...out.filter((x) => x.t !== 'a'), m];
    return r.length === 1 ? m : { t: 'u', vs: r };
  }
  const strs = out.filter((x) => x.t === 's' || (x.t === 'c' && typeof x.v === 'string'));
  if (strs.length > 24) {
    const keep = new Set(strs.slice(0, 24));
    return { t: 'u', vs: out.filter((x) => !strs.includes(x) || keep.has(x)) };
  }
  return { t: 'u', vs: out };
}
const siteOf = (v) =>
  v.t === 'f'
    ? v.node
    : v.t === 'o'
      ? v.cls && typeof v.cls === 'object'
        ? v.site || v.cls
        : v.site || null
      : v.t === 'l' && v.inst
        ? v.root + v.p
        : null;
function pushAll(a, xs) {
  for (const x of xs) {
    if (a.els.length >= 3000) {
      a.maybe = true;
      if (!a.rest) a.rest = x;
      return;
    }
    a.els.push(x);
  }
}
export const flat = (v) => (!v ? [] : v.t === 'u' ? v.vs : [v]);
export const isNil = (v) => v.t === 'c' && v.v == null;
export const isStr = (v) => v.t === 'c' && typeof v.v === 'string';
export function truth(v) {
  switch (v.t) {
    case 'c':
      return v.soft ? undefined : !!v.v;
    case 'd':
      return undefined;
    case 's':
      return v.p.some((x) => typeof x === 'string' && x) ? true : undefined;
    case 'u': {
      let r;
      for (const [i, x] of v.vs.entries()) {
        const q = truth(x);
        if (q === undefined) return undefined;
        if (i && q !== r) return undefined;
        r = q;
      }
      return r;
    }
    case 'l':
      return (v.d && (v.d.maybe || v.d.pure)) || (v.inst && v.root === 'zod') ? undefined : true;
    default:
      return true;
  }
}
const MAXALT = 10;
let PAD = 0;
export function partsAlts(v) {
  // alternatives, each a parts list
  const out = [];
  for (const x of flat(v)) {
    if (x.t === 'c') out.push([x.v === undefined || x.v === null ? '' + x.v : String(x.v)]);
    else if (x.t === 's') out.push(x.p);
    else if (x.t === 'd') out.push([x]);
    else if (x.t === 'o' && x.url) out.push(...partsAlts(x.url));
    else if (x.t === 'o' && x.cls === 'URLSearchParams') out.push([DATA]);
    else if (x.t === 'l' && x.d?.pure) out.push([DATA]);
    else if (x.t === 'l' && x.root === 'path' && x.p.endsWith('sep')) out.push(['/']);
    else if (x.t === 'a' && !x.rest && x.els.length && x.els.length < 30 && PAD < 2) {
      PAD++;
      try {
        out.push(...partsAlts(concat(x.els.flatMap((e, i) => (i ? [C(','), e] : [e])))));
      } finally {
        PAD--;
      }
    } else if (x.t === 'a')
      out.push([
        x.els.map((e) => flat(e).find((z) => z.t === 'd' && z.k === 'param')).find(Boolean) ||
          (x.rest && x.rest.t === 'd' ? x.rest : DATA),
      ]);
    else out.push([x.t === 'l' ? GAP('value of ' + x.p) : DATA]);
    if (out.length > 40) break;
  }
  return out;
}
export function mk(parts) {
  const p = [];
  for (const x of parts) {
    if (typeof x === 'string') {
      if (x === '') continue;
      if (typeof p[p.length - 1] === 'string') p[p.length - 1] += x;
      else p.push(x);
    } else p.push(x);
  }
  if (p.length > 0 && typeof p[p.length - 1] === 'string' && p[p.length - 1].length > 40000)
    p[p.length - 1] = p[p.length - 1].slice(0, 40000);
  if (!p.length) return C('');
  if (p.length === 1) return typeof p[0] === 'string' ? C(p[0]) : p[0];
  if (p.length > 24) {
    return { t: 's', p: [...p.slice(0, 23), DATA] };
  }
  return { t: 's', p };
}
export function concat(vals) {
  let alts = [[]];
  for (const v of vals) {
    let a = partsAlts(v);
    if (a.length > 1) {
      const nz = a.filter((q) => !(q.length === 1 && (q[0] === 'undefined' || q[0] === 'null')));
      if (nz.length) a = nz;
    }
    if (alts.length * a.length > MAXALT) {
      if (alts.length >= MAXALT) a = a.slice(0, 1);
      else a = a.slice(0, Math.max(1, Math.floor(MAXALT / alts.length)));
    }
    const n = [];
    for (const x of alts) for (const y of a) n.push([...x, ...y]);
    alts = n;
  }
  return U(...alts.map(mk));
}
let TV = 0;
export const taintOf = (v, dp = 0) => {
  if (dp === 0) TV = 0;
  if (dp > 4 || ++TV > 400) return null;
  for (const x of flat(v)) {
    if (x.t === 'd' && x.k === 'param') return x;
    if (x.t === 's') {
      const q =
        x.p.find((y) => typeof y === 'object' && y.k === 'param' && !y.old) ||
        x.p.find((y) => typeof y === 'object' && y.k === 'param');
      if (q) return q;
    }
    if (x.t === 'o' && x.url) {
      const q = taintOf(x.url, dp + 1);
      if (q) return q;
    }
    if (x.t === 'a') {
      for (const e of x.els.length > 40 ? x.els.slice(0, 40) : x.els) {
        const q = taintOf(e, dp + 1);
        if (q) return q;
      }
      if (x.rest) {
        const q = taintOf(x.rest, dp + 1);
        if (q) return q;
      }
    }
  }
  return null;
};
export const derive = (v) => {
  const t = taintOf(v);
  if (t) return t;
  for (const x of flat(v)) {
    if (x.t === 'd') return x;
    if (x.t === 's') {
      const q = x.p.find((y) => typeof y === 'object');
      if (q) return q;
    }
  }
  return DATA;
};

export class Budget extends Error {}
const TESTM = new Set([
  'startsWith',
  'endsWith',
  'includes',
  'test',
  'has',
  'isArray',
  'isAbsolute',
  'trim',
  'toLowerCase',
  'toUpperCase',
  'isInteger',
  'match',
]);
function testVar(n) {
  // the single variable a side-effect-free test looks at
  let id = null,
    ok = true;
  (function w(x) {
    if (!ok || !x) return;
    switch (x.type) {
      case 'Identifier':
        if (x.name === 'undefined') return;
        if (id && id !== x.name) ok = false;
        id = x.name;
        return;
      case 'Literal':
        return;
      case 'UnaryExpression':
        return w(x.argument);
      case 'BinaryExpression':
      case 'LogicalExpression':
        w(x.left);
        return w(x.right);
      case 'ParenthesizedExpression':
      case 'ChainExpression':
        return w(x.expression);
      case 'MemberExpression':
        if (x.computed) ok = false;
        return w(x.object);
      case 'CallExpression':
        if (x.callee.type !== 'MemberExpression' || !TESTM.has(x.callee.property.name)) {
          ok = false;
          return;
        }
        if (!/^(Array|path|Number)$/.test(x.callee.object.name || '')) w(x.callee.object);
        x.arguments.forEach(w);
        return;
      default:
        ok = false;
    }
  })(n);
  return ok ? id : null;
}
class Scope {
  constructor(parent, inv) {
    this.vars = new Map();
    this.parent = parent;
    this.inv = inv;
  }
  find(n) {
    let s = this;
    while (s) {
      const c = s.vars.get(n);
      if (c) return c;
      s = s.parent;
    }
    return null;
  }
}

const TS_WRAP = new Set([
  'TSAsExpression',
  'TSNonNullExpression',
  'TSSatisfiesExpression',
  'TSTypeAssertion',
  'ParenthesizedExpression',
  'ChainExpression',
  'TSInstantiationExpression',
]);
const keyName = (k, computed) =>
  !computed
    ? k.type === 'Identifier'
      ? k.name
      : k.type === 'PrivateIdentifier' || k.type === 'PrivateName'
        ? '#' + (k.name || k.id?.name)
        : String(k.value)
    : null;

const AST = new Map();
// entry modules of heavy libraries inside bundles, recognised by strings that survive minification
const FACTORY = [
  [
    'ajv',
    (t) =>
      /META_SUPPORT_DATA|\.addVocabulary\(/.test(t) &&
      /\$data\.json#|draft-0?7|discriminator/.test(t) &&
      /defaultMeta/.test(t),
  ],
  [
    'ajv-formats',
    (t) =>
      /fullFormats/.test(t) &&
      /fastFormats/.test(t) &&
      /formatNames/.test(t) &&
      !/date-time/.test(t),
  ],
  ['express', (t) => /\.urlencoded=/.test(t) && /\.Router=/.test(t) && /\.static=/.test(t)],
  [
    'express',
    (t) => /\.urlencoded\s*=/.test(t) && /\.Router\s*=/.test(t) && /\.static\s*=/.test(t),
  ],
  [
    'axios',
    (t) =>
      /isAxiosError/.test(t) &&
      /interceptors/.test(t) &&
      /XSRF-TOKEN|xsrfCookieName/.test(t) &&
      t.length > 20000,
  ],
  ['undici', (t) => /setGlobalDispatcher/.test(t) && /MockAgent/.test(t) && /EventSource/.test(t)],
  ['ws', (t) => /\.WebSocketServer\s*=/.test(t) && /createWebSocketStream/.test(t)],
  ['cross-spawn', (t) => /\.spawn\s*=/.test(t) && /\._enoent\s*=/.test(t)],
  ['winston', (t) => /winston/i.test(t) && /createLogger/.test(t) && /exitOnError/.test(t)],
  ['typescript', (t) => /createSourceFile/.test(t) && t.length > 3e6],
  ['form-data', (t) => /multipart\/form-data; boundary=/.test(t) && /getHeaders/.test(t)],
  ['iconv-lite', (t) => /encodingExists/.test(t) && /decodeStream/.test(t)],
  ['js-yaml', (t) => /safeLoad/.test(t) && /CORE_SCHEMA/.test(t)],
  ['pino', (t) => /pino/.test(t) && /stdSerializers/.test(t) && /multistream/.test(t)],
  ['jsdom', (t) => /JSDOM/.test(t) && /VirtualConsole/.test(t) && /fragment/.test(t)],
  ['better-sqlite3', (t) => /better_sqlite3\.node/.test(t) && /\.pragma/.test(t)],
  ['nodemailer', (t) => /createTransport/.test(t) && /createTestAccount/.test(t)],
  ['execa', (t) => /execaCommand/.test(t) && /execaSync/.test(t)],
  ['simple-git', (t) => /simpleGit/.test(t) && /gitP/.test(t) && /esModuleFactory/.test(t)],
  ['pg', (t) => /Client/.test(t) && /poolFactory|Pool/.test(t) && /NODE_PG_FORCE_NATIVE/.test(t)],
  [
    'mongodb',
    (t) =>
      /\.MongoClient\s*=|"MongoClient"/.test(t) &&
      /\.ObjectId\s*=|"ObjectId"/.test(t) &&
      /ReadPreference/.test(t),
  ],
  ['mysql2', (t) => /createPoolCluster/.test(t) && /createConnectionPromise/.test(t)],
  ['ssh2', (t) => /\.Client\s*=|Client:/.test(t) && /sftp/i.test(t) && /createAgent/.test(t)],
  ['graphql', (t) => /buildClientSchema/.test(t) && /specifiedRules/.test(t)],
];
export class Interp {
  constructor(root, opts = {}) {
    this.root = root;
    this.mods = new Map();
    this.steps = 0;
    this.stmtLimit = Infinity;
    this.deadline = opts.deadline || Infinity;
    this.cond = 0;
    this.inv = 0;
    this.depth = 0;
    this.stack = [];
    this.nodeCount = new Map();
    this.startup = this.newCol();
    this.cur = this.startup;
    this.regs = [];
    this.handlers = [];
    this.toolObjs = [];
    this.argv = opts.argv ?? null;
    this.entry = opts.entry || '$PKG/cli.js';
    this.sub = opts.sub ?? null;
    this.fileBytes = 0;
    this.errors = [];
    this.phase = 'startup';
    this.depsDir = opts.depsDir;
    this.topLimit = opts.topLimit;
    try {
      this.rootName = JSON.parse(fs.readFileSync(root + '/package.json')).name;
    } catch {}
    this.unresolvedImports = new Set();
    this.usedLibs = new Set();
  }
  newCol() {
    return {
      effects: new Map(),
      gaps: new Map(),
      fns: new Map(),
      hot: new Set(),
      memo: new Map(),
      n: 0,
      cost: new Map(),
    };
  }
  tick() {
    if (++this.steps > this.stmtLimit) throw new Budget('step budget');
    if ((this.steps & 1023) === 0 && now() > this.deadline) throw new Budget('time budget');
  }
  loc(node, mod) {
    if (!node || !mod) return '?';
    const st = mod.lines;
    let lo = 0,
      hi = st.length - 1;
    while (lo < hi) {
      const m = (lo + hi + 1) >> 1;
      if (st[m] <= node.start) lo = m;
      else hi = m - 1;
    }
    const len = (st[lo + 1] ?? mod.src.length) - st[lo];
    return `${mod.rel}:${lo + 1}` + (len > 1000 ? `:${node.start - st[lo] + 1}` : '');
  }
  here() {
    const s = this.site;
    return s ? this.loc(s.node, s.mod) : '?';
  }
  effect(kind, target, param = null, note = null) {
    const k = kind + '|' + target + '|' + (param || '');
    const e = this.cur.effects.get(k);
    for (const f of this.stack) this.cur.hot.add(f.node);
    if (!e)
      this.cur.effects.set(k, { kind, target, param, evidence: this.here(), how: 'static', note });
    else if (e.note === 'metadata only' && note !== e.note) {
      e.note = note;
      e.evidence = this.here();
    }
  }
  gap(why) {
    const s = `${why} at ${this.here()}`;
    for (const f of this.stack) this.cur.hot.add(f.node);
    if (this.cur.gaps.size < 60) this.cur.gaps.set(s, 1);
    return REPORTED;
  }
  // ---------- modules
  resolve(spec, from) {
    if (spec.startsWith('node:')) return { lib: spec.slice(5) };
    if (spec.startsWith('.') || spec.startsWith('/') || spec.startsWith('file:')) {
      if (spec.startsWith('file:')) spec = spec.slice(7);
      const b = path.resolve(path.dirname(from), spec);
      return this.file(b) || { missing: spec };
    }
    const pj = this.pkgOf(from);
    if (spec.startsWith('#') && pj?.json.imports) {
      const t = this.cond_(pj.json.imports, spec);
      if (t)
        return t.startsWith('.')
          ? this.file(path.resolve(pj.dir, t)) || { missing: spec }
          : { lib: t };
    }
    const parts = spec.split('/');
    const name = spec[0] === '@' ? parts.slice(0, 2).join('/') : parts[0];
    const sub = spec.slice(name.length);
    if (pj && pj.json.name === name) {
      const r = this.pkgFile(pj.dir, pj.json, sub);
      if (r) return r;
    }
    if (
      isModelled(name, sub) &&
      !(this.depsDir && /^\/(lib|dist|build)\//.test(sub) && !isPureLib(name))
    )
      return { lib: spec, name, sub };
    let d = path.dirname(from);
    while (d.startsWith(this.root)) {
      const q = path.join(d, 'node_modules', name);
      if (fs.existsSync(q + '/package.json')) {
        try {
          const r = this.pkgFile(q, JSON.parse(fs.readFileSync(q + '/package.json')), sub);
          if (r) return r;
        } catch {}
      }
      if (d === this.root) break;
      d = path.dirname(d);
    }
    if (this.depsDir) {
      const c = [
        path.join(this.depsDir, 'node_modules', name),
        path.join(this.depsDir, 'node_modules', this.rootName || '-', 'node_modules', name),
      ];
      let e = path.dirname(from);
      while (e.startsWith(this.depsDir) && e !== this.depsDir) {
        c.unshift(path.join(e, 'node_modules', name));
        e = path.dirname(e);
      }
      for (const q of c)
        if (fs.existsSync(q + '/package.json')) {
          try {
            const r = this.pkgFile(q, JSON.parse(fs.readFileSync(q + '/package.json')), sub);
            if (r) return r;
          } catch {}
        }
    }
    return { lib: spec, name, sub };
  }
  cond_(map, spec) {
    const pick = (v) =>
      typeof v === 'string'
        ? v
        : Array.isArray(v)
          ? pick(v[0])
          : v
            ? pick(v.node ?? v.import ?? v.default ?? v.require ?? Object.values(v).find((x) => x))
            : null;
    if (map[spec]) return pick(map[spec]);
    for (const k of Object.keys(map))
      if (k.includes('*')) {
        const [a, b] = k.split('*');
        if (spec.startsWith(a) && spec.endsWith(b)) {
          const t = pick(map[k]);
          if (t) return t.replaceAll('*', spec.slice(a.length, spec.length - b.length));
        }
      }
    return null;
  }
  pkgFile(dir, j, sub) {
    let t;
    if (j.exports) {
      const ex =
        typeof j.exports === 'string' || !Object.keys(j.exports).some((k) => k[0] === '.')
          ? { '.': j.exports }
          : j.exports;
      t = this.cond_(ex, '.' + sub);
    }
    if (!t) t = sub ? '.' + sub : j.module || j.main || 'index.js';
    return this.file(path.resolve(dir, t));
  }
  pkgOf(f) {
    this.pjc ??= new Map();
    let d = path.dirname(f);
    while (d.length > 1) {
      if (this.pjc.has(d)) return this.pjc.get(d);
      const q = d + '/package.json';
      if (fs.existsSync(q)) {
        let json = {};
        try {
          json = JSON.parse(fs.readFileSync(q));
        } catch {}
        const r = { dir: d, json };
        this.pjc.set(d, r);
        if (json.name || d === this.root) return r;
      }
      if (d === this.root) break;
      d = path.dirname(d);
    }
    return null;
  }
  file(b) {
    const ok = (p) => {
      try {
        return fs.statSync(p).isFile();
      } catch {
        return false;
      }
    };
    if (ok(b)) return { file: b };
    for (const e of [
      '.js',
      '.mjs',
      '.cjs',
      '.ts',
      '.mts',
      '.json',
      '/index.js',
      '/index.mjs',
      '/index.cjs',
      '/index.ts',
    ])
      if (ok(b + e)) return { file: b + e };
    if (/\.[mc]?js$/.test(b)) {
      const q = b.replace(/\.([mc]?)js$/, '.$1ts');
      if (ok(q)) return { file: q };
    }
    return null;
  }
  load(file) {
    let m = this.mods.get(file);
    if (m) return m;
    const inDeps = this.depsDir && file.startsWith(this.depsDir + '/');
    m = {
      file,
      rel: inDeps ? path.relative(this.depsDir, file) : path.relative(this.root, file),
      exports: O(),
      cjs: null,
      stars: [],
      state: 0,
      scope: null,
    };
    this.mods.set(file, m);
    if (!inDeps && !path.resolve(file).startsWith(this.root)) {
      m.state = 2;
      return m;
    }
    let src;
    try {
      if (fs.statSync(file).size > 25e6) {
        m.state = 2;
        m.exports.rest = GAP('file too large ' + m.rel);
        return m;
      }
      src = fs.readFileSync(file, 'utf8');
    } catch {
      m.state = 2;
      m.exports.rest = GAP('unreadable ' + m.rel);
      return m;
    }
    if (file.endsWith('.json')) {
      let v;
      try {
        v = this.fromJS(JSON.parse(src));
      } catch {
        v = DATA;
      }
      m.cjs = O({ exports: v });
      m.state = 2;
      return m;
    }
    if (src.startsWith('#!')) src = '//' + src.slice(2);
    this.fileBytes += src.length;
    m.src = src;
    m.lines = [0];
    for (let i = src.indexOf('\n'); i >= 0; i = src.indexOf('\n', i + 1)) m.lines.push(i + 1);
    const ac = AST.get(file);
    let ast = ac;
    const ts = /\.[mc]?ts$/.test(file);
    if (!ac)
      try {
        const r = parseSync(ts ? file : 'x.' + (file.endsWith('.jsx') ? 'jsx' : 'js'), src, {
          sourceType: 'unambiguous',
        });
        ast = r.program;
        if (!ast.body.length && r.errors.length) throw new Error(r.errors[0].message);
      } catch (e) {
        try {
          ast = parseSync('x.cjs', src, { sourceType: 'script' }).program;
        } catch {}
        if (!ast?.body?.length) {
          m.state = 2;
          m.exports.rest = GAP('parse error in ' + m.rel);
          this.errors.push('parse error in ' + m.rel);
          return m;
        }
      }
    AST.set(file, ast);
    m.ast = ast;
    m.reass = new Set();
    m.reprop = this.reprop ??= new Set();
    for (const x of src.matchAll(/(?<![.\w$#])([A-Za-z_$][\w$]*)\s*(?:=(?![=>])|\|\|=|\?\?=)/g)) {
      const b = src.slice(Math.max(0, x.index - 7), x.index);
      if (!/\b(let|const|var)\s+$/.test(b)) m.reass.add(x[1]);
    }
    for (const x of src.matchAll(/\.(#?[A-Za-z_$][\w$]*)\s*(?:=(?![=>])|\|\|=|\?\?=)/g))
      m.reprop.add(x[1]);
    this.regions(m);
    if (this.phase !== 'tools') {
      this.run(m);
      return m;
    }
    // a module first reached from a tool must be executed whole, or it stays half-defined for every later tool
    const s = [
        this.deadline,
        this.stmtLimit,
        this.cur,
        this.stack,
        this.cond,
        this.depth,
        this.nodeCount,
        this.dq,
        this.site,
      ],
      t0 = now();
    this.deadline = Math.max(s[0], Math.min(t0 + 4000, this.finalDeadline || Infinity));
    this.stmtLimit = this.steps + 3e6;
    this.cur = this.startup;
    this.stack = [];
    this.cond = 0;
    this.depth = 0;
    this.nodeCount = new Map();
    this.dq = null;
    const st0 = this.steps;
    try {
      this.run(m);
    } finally {
      [
        this.deadline,
        this.stmtLimit,
        this.cur,
        this.stack,
        this.cond,
        this.depth,
        this.nodeCount,
        this.dq,
        this.site,
      ] = s;
      this.deadline += now() - t0;
      this.stmtLimit += this.steps - st0;
    }
    return m;
  }
  regions(m) {
    // bundler comments naming the source package of each part
    m.regs = null;
    if (m.src.length < 20000) return;
    const r = [];
    const re = /^(?:\/\/#region |\/\/ |\/\/#endregion|\/\*\*\* )(.*)$/gm;
    let x;
    const t = m.src;
    while ((x = re.exec(t))) {
      const s = x[1] || '';
      if (x[0].startsWith('//#endregion')) {
        r.push([x.index, null]);
        continue;
      }
      const i = s.lastIndexOf('node_modules/');
      if (
        i >= 0 &&
        (/^\S+\.[\w]+( \(.*\))?:?$/.test(s.trim()) ||
          (/^\S+$/.test(s.trim()) && x[0].startsWith('//#region'))) &&
        !/^\S*node_modules\/\.bin/.test(s)
      ) {
        const p = s
          .slice(i + 13)
          .trim()
          .split('/');
        r.push([x.index, p[0][0] === '@' ? p.slice(0, 2).join('/') : p[0], p[p.length - 1]]);
      } else if (/^\S+\.[mc]?[jt]sx?( .*)?$/.test(s.trim()) || /^\S+:\S+$/.test(s.trim()))
        r.push([x.index, null]);
    }
    if (r.some((q) => q[1])) {
      m.regs = r;
      const txt = new Map();
      r.forEach((q, i) => {
        if (q[1]) {
          const seg = t.slice(q[0], r[i + 1]?.[0]);
          if (
            /child_process|["'](node:)?(fs|net|http|https|tls|dgram|fs\/promises)["']|\bfetch\(|import_(node_)?(fs|http|https|net|child_process)|XMLHttpRequest|WebSocket/.test(
              seg,
            )
          )
            txt.set(q[1], 1);
        }
      });
      m.sinky = txt;
    }
  }
  regionOf(m, pos) {
    const r = m.regs;
    if (!r) return null;
    let lo = 0,
      hi = r.length - 1;
    if (pos < r[0][0]) return null;
    while (lo < hi) {
      const k = (lo + hi + 1) >> 1;
      if (r[k][0] <= pos) lo = k;
      else hi = k - 1;
    }
    return r[lo][1] ? r[lo] : null;
  }
  libForRegion(m, pos) {
    const r = this.regionOf(m, pos);
    if (!r) return null;
    const n = r[1];
    if (isModelled(n, '') || isPureLib(n) || !m.sinky.has(n))
      return { name: n, pure: !isModelled(n, '') };
    return null;
  }
  fromJS(j) {
    if (Array.isArray(j)) return A(j.slice(0, 2000).map((x) => this.fromJS(x)));
    if (j && typeof j === 'object') {
      const o = O();
      for (const k of Object.keys(j)) o.props.set(k, this.fromJS(j[k]));
      return o;
    }
    return C(j);
  }
  libVal(spec, name = null) {
    const s = spec.replace(/^node:/, '');
    this.usedLibs.add(s);
    return L(s, s);
  }
  importVal(spec, from) {
    const r = this.resolve(spec, from);
    if (r.file) return this.ns(this.load(r.file));
    if (r.missing) {
      this.unresolvedImports.add(spec);
      return GAP('missing file ' + spec);
    }
    return this.libVal(r.lib);
  }
  requireVal(spec, from) {
    const r = this.resolve(spec, from);
    if (r.file) {
      const m = this.load(r.file);
      return m.cjs ? this.get(m.cjs, 'exports') : m.exports;
    }
    if (r.missing) {
      this.unresolvedImports.add(spec);
      return GAP('missing file ' + spec);
    }
    return this.libVal(r.lib);
  }
  ns(m) {
    if (m.cjs) {
      const e = this.get(m.cjs, 'exports');
      if (m.nsv && m.nsvE === e) return m.nsv;
      const isLib = e.t === 'l';
      if (isLib) return e;
      const o = O();
      o.nsOf = e;
      m.nsvE = e;
      return (m.nsv = o);
    }
    return m.exports;
  }
  nsGet(o, key) {
    // namespace of a CJS module
    const e = o.nsOf;
    if (key === 'default') {
      if (e.t === 'o' && e.props.has('__esModule') && e.props.has('default')) return e;
      return e;
    }
    return this.get(e, key);
  }
  run(m) {
    const scope = new Scope(null, 0);
    m.scope = scope;
    const body = m.ast.body;
    const isESM = body.some((n) => /^(Import|Export)/.test(n.type));
    const dir = '$PKG' + (path.dirname(m.rel) === '.' ? '' : '/' + path.dirname(m.rel));
    const cell = (n, v) => scope.vars.set(n, { v, inv: 0, dep: 0 });
    m.esm = isESM || /\.mjs$/.test(m.file);
    m.dirv = C(dir);
    m.filev = C('$PKG/' + m.rel);
    if (!isESM) {
      m.cjs = O({ exports: O() });
      cell('module', m.cjs);
      m.expCell = {
        get v() {
          return m.cjs0;
        },
        set v(x) {},
      };
      cell('exports', m.cjs.props.get('exports'));
      cell('__dirname', m.dirv);
      cell('__filename', m.filev);
    }
    cell('require', L('%', 'require', { mod: m }));
    const ctx = {
      mod: m,
      scope,
      fscope: scope,
      thisV: isESM ? UNDEF : m.cjs.props.get('exports'),
      home: null,
      ret: [],
      inv: 0,
    };
    for (const n of body) {
      const d = n.type.startsWith('Export') && n.declaration ? n.declaration : n;
      if (d.type === 'VariableDeclaration')
        for (const q of d.declarations)
          this.names(q.id, (x) => {
            if (!scope.vars.has(x)) cell(x, { t: 'c', v: undefined, soft: true });
          });
      if (d.type === 'ClassDeclaration' && d.id)
        cell(d.id.name, { t: 'c', v: undefined, soft: true });
    }
    for (const n of body)
      if (n.type === 'ImportDeclaration' && n.importKind !== 'type') {
        const spec = n.source.value;
        for (const s of n.specifiers) {
          const nm = s.local.name;
          const imp =
            s.type === 'ImportNamespaceSpecifier'
              ? '*'
              : s.type === 'ImportDefaultSpecifier'
                ? 'default'
                : (s.imported.name ?? s.imported.value);
          scope.vars.set(nm, {
            live: () => {
              const v = this.importVal(spec, m.file);
              return imp === '*' ? v : this.get(v, imp);
            },
            inv: 0,
            dep: 0,
          });
        }
      }
    for (const n of body)
      if (n.type === 'ExportNamedDeclaration' && !n.declaration)
        for (const s of n.specifiers) {
          const ex = s.exported.name ?? s.exported.value,
            lo = s.local.name ?? s.local.value;
          m.exports.props.set(ex, {
            t: 'live',
            get: n.source
              ? () => {
                  const v = this.importVal(n.source.value, m.file);
                  return this.get(v, lo);
                }
              : () => {
                  const c = scope.vars.get(lo);
                  return c ? this.cellVal(c) : UNDEF;
                },
          });
        }
      else if (n.type === 'ExportAllDeclaration') {
        if (n.exported)
          m.exports.props.set(n.exported.name, {
            t: 'live',
            get: () => this.importVal(n.source.value, m.file),
          });
        else m.stars.push(n.source.value);
      }
    if (m.stars.length)
      m.exports.star = (key) => {
        for (const s of m.stars) {
          const v = this.importVal(s, m.file);
          const r = v.t === 'l' ? null : this.get(v, key);
          if (r && !(r.t === 'c' && r.v === undefined)) return r;
        }
        for (const s of m.stars) {
          const v = this.importVal(s, m.file);
          if (v.t === 'l') return this.get(v, key);
        }
        return UNDEF;
      };
    m.exports.keysOf = () => {
      const ks = new Set(m.exports.props.keys());
      for (const s of m.stars) {
        const v = this.importVal(s, m.file);
        if (v.t === 'o') for (const k of this.keys(v)) ks.add(k);
      }
      return [...ks];
    };
    for (const n of body)
      if (n.type === 'ExportNamedDeclaration' && n.declaration) {
        const d = n.declaration;
        const ex = (x) =>
          m.exports.props.set(x, {
            t: 'live',
            get: () => {
              const c = scope.vars.get(x);
              return c ? this.cellVal(c) : UNDEF;
            },
          });
        if (d.type === 'VariableDeclaration') for (const q of d.declarations) this.names(q.id, ex);
        else if (d.id) ex(d.id.name);
      }
    this.hoist(body, ctx, m);
    for (const n of body)
      if (n.type === 'ImportDeclaration' && n.importKind !== 'type') {
        const r = this.resolve(n.source.value, m.file);
        if (r.file) this.guard(() => this.load(r.file), m);
        else if (r.missing) this.unresolvedImports.add(r.missing);
        else this.usedLibs.add(r.lib);
      } else if (
        (n.type === 'ExportAllDeclaration' || n.type === 'ExportNamedDeclaration') &&
        n.source
      ) {
        const r = this.resolve(n.source.value, m.file);
        if (r.file) this.guard(() => this.load(r.file), m);
      }
    m.state = 1;
    const big = m.src.length > 150000;
    for (const n of body) {
      if (n.type === 'ImportDeclaration' || n.type === 'ExportAllDeclaration') continue;
      const reg = m.regs && this.libForRegion(m, n.start);
      if (reg) {
        this.bindRegion(n, reg, scope, m);
        continue;
      }
      if (big && n.type === 'VariableDeclaration') {
        this.lazyDecl(n, ctx, m);
        continue;
      }
      const old = this.stmtLimit;
      this.stmtLimit = Math.min(old, this.steps + (this.topLimit || 5000000));
      let r;
      try {
        r = this.guard(() => this.exec(n, ctx), m);
      } finally {
        this.stmtLimit = old;
      }
      if (r === 1) {
        if (process.env.DEBUG) console.error('module stopped', m.rel, this.loc(n, m));
        break;
      }
    }
    m.state = 2;
  }
  guard(f, m) {
    const s = this.snap();
    try {
      return f();
    } catch (e) {
      if (
        e instanceof Budget &&
        now() <= this.deadline &&
        this.steps <= (this.hardLimit ?? Infinity)
      ) {
        this.restore(s);
        this.cur.gaps.set('analysis budget hit in ' + m.rel, 1);
        if (process.env.DEBUG) console.error('budget', m.rel, this.site && this.here());
        return 0;
      }
      if (e instanceof RangeError) {
        this.restore(s);
        this.cur.gaps.set('recursion limit in ' + m.rel, 1);
        return 0;
      }
      throw e;
    }
  }
  snap() {
    return {
      c: this.cond,
      st: this.stack.length,
      site: this.site,
      cur: this.cur,
      d: this.depth,
      nc: new Map(this.nodeCount),
    };
  }
  restore(s) {
    this.cond = s.c;
    this.stack.length = s.st;
    this.site = s.site;
    this.cur = s.cur;
    this.depth = s.d;
    this.nodeCount = s.nc;
  }
  bindRegion(n, reg, scope, m) {
    const d = n.type.startsWith('Export') && n.declaration ? n.declaration : n;
    const bind = (x) => {
      const e = x.replace(/(_default)?\d*$/, (a, b) => (b ? '_default' : ''));
      const base = reg.name;
      const nm = e === '' ? x : e;
      const v = reg.pure
        ? L(base, base + '.' + nm, { pure: true })
        : /_default$|^(import_|require_)/.test(nm)
          ? L(base, base)
          : libFn(base, nm, L);
      scope.vars.set(x, { v, inv: 0, dep: 0, fixed: true });
      return v;
    };
    if (d.type === 'VariableDeclaration')
      for (const q of d.declarations) {
        if (q.id.type === 'Identifier' && q.init && /^require_|^init_/.test(q.id.name))
          scope.vars.set(q.id.name, {
            v: N(q.id.name, () => L(reg.name, reg.name, reg.pure ? { pure: true } : null)),
            inv: 0,
            dep: 0,
            fixed: true,
          });
        else if (
          q.id.type === 'Identifier' &&
          q.init?.type === 'CallExpression' &&
          q.init.arguments[0]?.type === 'ObjectExpression' &&
          /commonJS|esm/i.test(m.src.slice(q.init.start, q.init.start + 20))
        )
          scope.vars.set(q.id.name, {
            v: N(q.id.name, () => L(reg.name, reg.name, reg.pure ? { pure: true } : null)),
            inv: 0,
            dep: 0,
            fixed: true,
          });
        else this.names(q.id, bind);
      }
    else if ((d.type === 'FunctionDeclaration' || d.type === 'ClassDeclaration') && d.id)
      bind(d.id.name);
  }
  lazyDecl(n, ctx, m) {
    for (const d of n.declarations) {
      if (
        d.id.type === 'Identifier' &&
        d.init &&
        d.init.type !== 'Literal' &&
        !/registerTool|\.tool\(|addTool|setRequestHandler|connect\(|listen\(|\bawait /.test(
          m.src.slice(d.init.start, Math.min(d.init.end, d.init.start + 3000)),
        )
      ) {
        const c = { v: null, inv: 0, dep: 0, soft: m.reass.has(d.id.name) };
        c.thunk = () => {
          c.thunk = null;
          c.v = UNDEF;
          const s = [
            this.cur,
            this.cond,
            this.stack,
            this.site,
            this.depth,
            this.nodeCount,
            this.stmtLimit,
          ];
          this.cur = this.startup;
          this.cond = 0;
          this.stack = [];
          this.nodeCount = new Map();
          this.stmtLimit = Math.min(s[6], this.steps + 800000);
          let v;
          try {
            v = this.eval(d.init, ctx, d.id.name);
          } catch (e) {
            if (e instanceof Budget && now() <= this.deadline)
              v = GAP('budget evaluating ' + d.id.name);
            else if (e instanceof RangeError) v = GAP('recursion evaluating ' + d.id.name);
            else throw e;
          } finally {
            [
              this.cur,
              this.cond,
              this.stack,
              this.site,
              this.depth,
              this.nodeCount,
              this.stmtLimit,
            ] = s;
          }
          c.v = c.v === UNDEF ? v : U(c.v, v);
        };
        ctx.scope.vars.set(d.id.name, c);
        if (
          /^(new |process\.|JSON\.parse|\w+\()/.test(
            m.src.slice(d.init.start, d.init.start + 20),
          ) &&
          /readFile|mkdir|spawn|exec\w*\(|fetch\(/.test(
            m.src.slice(d.init.start, Math.min(d.init.end, d.init.start + 400)),
          )
        )
          this.cellVal(c);
      } else {
        const old = this.stmtLimit;
        this.stmtLimit = Math.min(old, this.steps + (this.topLimit || 5000000));
        try {
          this.guard(
            () =>
              this.exec(
                {
                  type: 'VariableDeclaration',
                  kind: n.kind,
                  declarations: [d],
                  start: d.start,
                  end: d.end,
                },
                ctx,
              ),
            m,
          );
        } finally {
          this.stmtLimit = old;
        }
      }
    }
  }
  cellVal(c) {
    if (c.live) return c.live();
    if (c.thunk) c.thunk();
    return c.v;
  }
  names(p, f) {
    if (!p) return;
    switch (p.type) {
      case 'Identifier':
        f(p.name);
        break;
      case 'ObjectPattern':
        for (const q of p.properties)
          this.names(q.type === 'RestElement' ? q.argument : q.value, f);
        break;
      case 'ArrayPattern':
        for (const q of p.elements) this.names(q, f);
        break;
      case 'AssignmentPattern':
        this.names(p.left, f);
        break;
      case 'RestElement':
        this.names(p.argument, f);
    }
  }
  hoist(body, ctx, m) {
    for (const n of body) {
      const d =
        (n.type === 'ExportNamedDeclaration' || n.type === 'ExportDefaultDeclaration') &&
        n.declaration
          ? n.declaration
          : n;
      if (d.type === 'FunctionDeclaration' && d.id && d.body) {
        if (m?.regs && this.libForRegion(m, d.start)) continue;
        const f = this.closure(d, ctx, d.id.name);
        ctx.scope.vars.set(d.id.name, { v: f, inv: ctx.inv, dep: this.cond });
      }
    }
  }
  closure(node, ctx, name) {
    return {
      t: 'f',
      node,
      scope: ctx.scope,
      mod: ctx.mod,
      thisV: node.type === 'ArrowFunctionExpression' ? ctx.thisV : null,
      home: ctx.home,
      props: null,
      name: name || node.id?.name || '',
      id: ID++,
      cargs: node.type === 'ArrowFunctionExpression' ? ctx.args : null,
    };
  }
  // ---------- statements: 0 normal, 1 return/throw, 2 break/continue
  block(body, ctx) {
    this.hoist(body, ctx);
    for (const n of body) {
      const r = this.exec(n, ctx);
      if (r) return r;
    }
    return 0;
  }
  branch(f) {
    this.cond++;
    try {
      return f();
    } finally {
      this.cond--;
    }
  }
  sub_(ctx) {
    return { ...ctx, scope: new Scope(ctx.scope, ctx.inv) };
  }
  exec(n, ctx) {
    this.tick();
    switch (n.type) {
      case 'ExpressionStatement': {
        this.eval(n.expression, ctx);
        return this.exited ? ((this.exited = false), this.cond === 0 || true ? 1 : 0) : 0;
      }
      case 'VariableDeclaration':
        for (const d of n.declarations) {
          let v = d.init ? this.eval(d.init, ctx, d.id.name) : null;
          if (!v) {
            if (n.kind === 'var' && ctx.fscope.vars.has(d.id.name) && ctx.fscope !== ctx.mod.scope)
              continue;
            v = UNDEF;
          }
          if (
            d.id.type === 'Identifier' &&
            n.kind !== 'const' &&
            v.t === 'c' &&
            (v.v == null || typeof v.v === 'boolean') &&
            ctx.mod.reass.has(d.id.name)
          )
            v = { t: 'c', v: v.v, soft: true };
          this.bind(d.id, v, n.kind === 'var' ? { ...ctx, scope: ctx.fscope } : ctx, true);
        }
        return 0;
      case 'FunctionDeclaration':
      case 'EmptyStatement':
      case 'DebuggerStatement':
      case 'ImportDeclaration':
        return 0;
      case 'ReturnStatement': {
        const v = n.argument ? this.eval(n.argument, ctx) : UNDEF;
        ctx.ret.push(v);
        this.exited = false;
        return 1;
      }
      case 'ThrowStatement':
        this.eval(n.argument, ctx);
        return 1;
      case 'IfStatement': {
        const t = truth(this.eval(n.test, ctx));
        if (t === true) {
          const r = this.exec(n.consequent, ctx);
          if (r === 1 && this.phase === 'tools' && this.stack.length) {
            const c = n.consequent;
            const l = c.type === 'BlockStatement' ? c.body[c.body.length - 1] : c;
            if (
              l?.type === 'ThrowStatement' ||
              (l?.type === 'ReturnStatement' &&
                /isError['"]?:\s*(true|!0)/.test(
                  ctx.mod.src.slice(l.start, Math.min(l.end, l.start + 600)),
                ) &&
                !/toolName|name\s*[!=]==?|tool\s*[!=]==?/.test(
                  ctx.mod.src.slice(n.test.start, n.test.end),
                ))
            ) {
              this.site = { node: n, mod: ctx.mod };
              this.gap('a check that always fails when read statically');
            }
          }
          return r;
        }
        if (t === false) return n.alternate ? this.exec(n.alternate, ctx) : 0;
        const w = this.split(n.test, ctx);
        if (w) w.c.v = w.T;
        const a = this.guarded(n.test, ctx, () => this.branch(() => this.exec(n.consequent, ctx)));
        const vT = w && w.c.v;
        if (w) w.c.v = w.F;
        const b = n.alternate ? this.branch(() => this.exec(n.alternate, ctx)) : 0;
        if (w) w.c.v = a && !b ? w.c.v : b && !a ? vT : U(vT, w.c.v);
        return a && b ? Math.max(a, b) : 0;
      }
      case 'BlockStatement':
      case 'StaticBlock':
        return this.block(n.body, this.sub_(ctx));
      case 'ForOfStatement': {
        const it = this.eval(n.right, ctx);
        const els = this.iter(it);
        let nn = 0,
          last = 0;
        const run = (v) => {
          const c = this.sub_(ctx);
          if (n.left.type === 'VariableDeclaration')
            this.bind(n.left.declarations[0].id, v, c, true);
          else this.assign(n.left, v, ctx);
          return this.exec(n.body, c);
        };
        const det = !els.rest && !flat(it).some((x) => x.t !== 'a' && x.t !== 'o') && it.t !== 'u';
        for (const v of els.els) {
          if (nn++ > 600) break;
          const s0 = this.steps;
          last = det ? run(v) : this.branch(() => run(v));
          if (det && last === 1) return 1;
          if (det && last === 2 && this.brk) {
            this.brk = false;
            break;
          }
          this.brk = false;
        }
        if (els.rest) this.branch(() => run(els.rest));
        this.brk = false;
        return 0;
      }
      case 'ForInStatement': {
        const o = this.eval(n.right, ctx);
        const run = (v) => {
          const c = this.sub_(ctx);
          if (n.left.type === 'VariableDeclaration')
            this.bind(n.left.declarations[0].id, v, c, true);
          else this.assign(n.left, v, ctx);
          this.exec(n.body, c);
        };
        const ks = this.keysV(o);
        let i = 0;
        for (const k of ks.els) {
          if (i++ > 400) break;
          run(k);
        }
        if (ks.rest) this.branch(() => run(ks.rest));
        this.brk = false;
        return 0;
      }
      case 'ForStatement': {
        const c = this.sub_(ctx);
        if (n.init)
          n.init.type === 'VariableDeclaration' ? this.exec(n.init, c) : this.eval(n.init, c);
        if (n.init?.type === 'VariableDeclaration')
          for (const d of n.init.declarations)
            if (d.id.type === 'Identifier') {
              const cc = c.scope.find(d.id.name);
              if (cc && cc.v?.t === 'c' && typeof cc.v.v === 'number') cc.v = DATA;
            }
        if (n.test) this.eval(n.test, c);
        this.branch(() => {
          this.exec(n.body, c);
          if (n.update) this.eval(n.update, c);
        });
        this.brk = false;
        return 0;
      }
      case 'WhileStatement': {
        const t = truth(this.eval(n.test, ctx));
        if (t === false) return 0;
        const w = t === undefined ? this.split(n.test, ctx) : null;
        if (w) w.c.v = w.T;
        const r = this.branch(() => this.exec(n.body, ctx));
        if (w) w.c.v = U(w.F, ...flat(w.c.v).filter((x) => !flat(w.T).includes(x)));
        this.brk = false;
        return t === true && r === 1 ? 1 : 0;
      }
      case 'DoWhileStatement': {
        const r = this.exec(n.body, ctx);
        this.eval(n.test, ctx);
        this.brk = false;
        return r === 1 ? 1 : 0;
      }
      case 'BreakStatement':
        this.brk = true;
        return 2;
      case 'ContinueStatement':
        return 2;
      case 'LabeledStatement': {
        const r = this.exec(n.body, ctx);
        return r === 2 ? 0 : r;
      }
      case 'SwitchStatement': {
        const d = this.eval(n.discriminant, ctx);
        const c = this.sub_(ctx);
        let start = -1,
          maybe = [],
          def = -1;
        for (const [i, k] of n.cases.entries()) {
          if (!k.test) {
            def = i;
            continue;
          }
          const e = this.strictEq(d, this.eval(k.test, c));
          if (e === true) {
            start = i;
            break;
          }
          if (e === undefined) maybe.push(i);
        }
        const from = (i, sure) => {
          let r = 0;
          for (let j = i; j < n.cases.length; j++) {
            r = this.block(n.cases[j].consequent, c);
            if (r) break;
          }
          this.brk = false;
          return r === 2 ? 0 : r;
        };
        if (!maybe.length) {
          if (start >= 0) return from(start);
          return def >= 0 ? from(def) : 0;
        }
        let all = true;
        const done = new Set();
        for (const i of [...maybe, start >= 0 ? start : def]) {
          if (i < 0 || done.has(i)) {
            if (i < 0) all = false;
            continue;
          }
          done.add(i);
          const v = d;
          const r = this.branch(() =>
            this.narrow(n.discriminant, n.cases[i].test, ctx, () => from(i)),
          );
          if (r !== 1) all = false;
        }
        return all ? 1 : 0;
      }
      case 'TryStatement': {
        const depth = this.cond;
        const a = this.exec(n.block, ctx);
        this.exited = false;
        let b = 1;
        if (n.handler) {
          const c = this.sub_(ctx);
          if (n.handler.param) this.bind(n.handler.param, DATA, c, true);
          b = this.branch(() => this.exec(n.handler.body, c));
        }
        const f = n.finalizer ? this.exec(n.finalizer, ctx) : 0;
        return f || (a && b ? Math.max(a, b) : 0);
      }
      case 'ClassDeclaration': {
        const k = this.mkClass(n, ctx);
        if (n.id) this.setCell(ctx.scope, n.id.name, k, ctx);
        return 0;
      }
      case 'ExportNamedDeclaration':
        if (n.declaration) {
          this.exec(n.declaration, ctx);
          const d = n.declaration;
          const ex = (x) =>
            ctx.mod.exports.props.set(x, {
              t: 'live',
              get: () => {
                const c = ctx.mod.scope.vars.get(x);
                return c ? this.cellVal(c) : UNDEF;
              },
            });
          if (d.type === 'VariableDeclaration')
            for (const q of d.declarations) this.names(q.id, ex);
          else if (d.id) ex(d.id.name);
        }
        return 0;
      case 'ExportDefaultDeclaration': {
        const d = n.declaration;
        let v;
        if (d.type === 'FunctionDeclaration')
          v = d.id ? this.cellVal(ctx.scope.vars.get(d.id.name)) : this.closure(d, ctx, 'default');
        else if (d.type === 'ClassDeclaration') {
          v = this.mkClass(d, ctx);
          if (d.id) this.setCell(ctx.scope, d.id.name, v, ctx);
        } else v = this.eval(d, ctx, 'default');
        ctx.mod.exports.props.set('default', v);
        return 0;
      }
      case 'TSEnumDeclaration': {
        const o = O();
        let i = 0;
        for (const e of n.body?.members || n.members) {
          const v = e.initializer ? this.eval(e.initializer, ctx) : C(i++);
          o.props.set(e.id.name ?? e.id.value, v);
        }
        this.setCell(ctx.scope, n.id.name, o, ctx);
        return 0;
      }
      default:
        return 0;
    }
  }
  guarded(test, ctx, f) {
    // run f knowing these expressions are set: calls on a value only ever seen empty are then dead code
    const g = (this.guards ??= []);
    const n0 = g.length;
    const src = ctx.mod.src;
    (function w(x) {
      if (!x) return;
      if (x.type === 'LogicalExpression' && x.operator === '&&') {
        w(x.left);
        w(x.right);
      } else if (
        x.type === 'Identifier' ||
        x.type === 'MemberExpression' ||
        x.type === 'ChainExpression'
      )
        g.push(src.slice(x.start, x.end));
      else if (x.type === 'CallExpression' && x.callee.type === 'MemberExpression')
        g.push(src.slice(x.callee.object.start, x.callee.object.end));
      else if (x.type === 'BinaryExpression' && /^!==?$/.test(x.operator))
        g.push(src.slice(x.left.start, x.left.end));
      else if (x.type === 'BinaryExpression' && x.left.type === 'UnaryExpression')
        g.push(src.slice(x.left.argument.start, x.left.argument.end));
    })(test);
    try {
      return f();
    } finally {
      g.length = n0;
    }
  }
  isGuarded(n, ctx) {
    if (!n || !ctx || !this.guards?.length || n.type !== 'CallExpression') return false;
    const o = n.callee.type === 'MemberExpression' ? n.callee.object : n.callee;
    const t = ctx.mod.src.slice(o.start, o.end);
    return (
      this.guards.includes(t) ||
      this.guards.includes(ctx.mod.src.slice(n.callee.start, n.callee.end))
    );
  }
  split(test, ctx) {
    // which alternatives of the tested variable can take each branch
    const id = testVar(test);
    if (!id) return null;
    const c = ctx.scope.find(id);
    if (!c || c.live || c.thunk || c.fixed || c.v?.t !== 'u' || c.v.vs.length > 16) return null;
    const o = c.v,
      T = [],
      F = [];
    const cur = this.cur;
    this.cur = this.newCol();
    try {
      for (const x of o.vs) {
        c.v = x;
        const t = truth(this.eval(test, ctx));
        if (t !== false) T.push(x);
        if (t !== true) F.push(x);
      }
    } finally {
      c.v = o;
      this.cur = cur;
    }
    if (!T.length || !F.length || (T.length === o.vs.length && F.length === o.vs.length))
      return null;
    return { c, T: U(...T), F: U(...F) };
  }
  narrow(disc, test, ctx, f) {
    // inside a case, the discriminant variable has the case value
    if (disc.type !== 'Identifier' || !test || test.type !== 'Literal') return f();
    const c = ctx.scope.find(disc.name);
    if (!c || c.live || c.thunk) return f();
    const o = c.v;
    if (o.t === 'd' && o.k === 'param') {
      c.v = C(test.value);
      try {
        return f();
      } finally {
        if (c.v.t === 'c' && c.v.v === test.value) c.v = o;
      }
    }
    return f();
  }
  setCell(scope, name, v, ctx) {
    scope.vars.set(name, { v, inv: ctx.inv, dep: this.cond });
  }
  bind(p, v, ctx, decl) {
    switch (p.type) {
      case 'Identifier':
        if (decl) {
          const old = ctx.scope.vars.get(p.name);
          if (
            old &&
            this.cond > old.dep &&
            old.v &&
            old.inv === ctx.inv &&
            ctx.scope === ctx.fscope &&
            !(old.v.t === 'c' && old.v.v === undefined)
          )
            old.v = U(old.v, v);
          else ctx.scope.vars.set(p.name, { v, inv: ctx.inv, dep: this.cond });
        } else this.assign(p, v, ctx);
        break;
      case 'AssignmentPattern': {
        const w =
          v.t === 'c' && v.v === undefined && !v.soft
            ? this.eval(p.right, ctx)
            : v.t === 'd' || v.t === 'u'
              ? v.t === 'u' && !v.vs.some((x) => x.t === 'd' || (x.t === 'c' && x.v === undefined))
                ? v
                : U(
                    ...flat(v).filter((x) => !(x.t === 'c' && x.v === undefined)),
                    this.branch(() => this.eval(p.right, ctx)),
                  )
              : v;
        this.bind(p.left, w, ctx, decl);
        break;
      }
      case 'ObjectPattern': {
        const used = [];
        for (const q of p.properties) {
          if (q.type === 'RestElement') {
            this.bind(q.argument, this.omit(v, used), ctx, decl);
            continue;
          }
          let k = q.computed ? this.eval(q.key, ctx) : C(keyName(q.key, false));
          if (k.t === 'c') used.push(String(k.v));
          this.bind(q.value, this.getV(v, k), ctx, decl);
        }
        break;
      }
      case 'ArrayPattern': {
        const it = this.iter(v);
        p.elements.forEach((e, i) => {
          if (!e) return;
          if (e.type === 'RestElement')
            this.bind(e.argument, A(it.els.slice(i), it.rest), ctx, decl);
          else this.bind(e, it.els[i] ?? it.rest ?? UNDEF, ctx, decl);
        });
        break;
      }
      case 'RestElement':
        this.bind(p.argument, v, ctx, decl);
        break;
      case 'TSParameterProperty':
        this.bind(p.parameter, v, ctx, decl);
        {
          const q = p.parameter.type === 'AssignmentPattern' ? p.parameter.left : p.parameter;
          this.set(ctx.thisV, C(q.name), ctx.scope.vars.get(q.name)?.v ?? v);
        }
        break;
      default:
        this.assign(p, v, ctx);
    }
  }
  omit(v, used) {
    if (v.t === 'u') return U(...v.vs.map((x) => this.omit(x, used)));
    if (v.t === 'o') {
      const o = O();
      for (const k of this.keys(v)) if (!used.includes(k)) o.props.set(k, this.get(v, k));
      o.rest = v.rest;
      return o;
    }
    return v;
  }
  assign(p, v, ctx) {
    if (TS_WRAP.has(p.type)) p = p.expression;
    if (p.type === 'Identifier') {
      const c = ctx.scope.find(p.name);
      if (!c) {
        ctx.mod.scope.vars.set(p.name, { v, inv: ctx.inv, dep: this.cond });
        return;
      }
      if (c.fixed) return;
      if (c.thunk) ((c.thunk = null), (c.v = c.v || UNDEF));
      if (c.live) return;
      if (c.inv === ctx.inv && this.cond <= c.dep) c.v = v;
      else c.v = U(c.v?.t === 'c' && c.v.v === undefined && !c.v.soft ? null : c.v, v);
    } else if (p.type === 'MemberExpression') {
      const o = this.eval(p.object, ctx);
      this.set(o, p.computed ? this.eval(p.property, ctx) : C(keyName(p.property, false)), v, ctx);
    } else this.bind(p, v, ctx, false);
  }
  set(o, k, v, ctx) {
    if (
      v.t === 'c' &&
      (v.v == null || v.v === false || v.v === true) &&
      k.t === 'c' &&
      this.reprop?.has(String(k.v))
    )
      v = { t: 'c', v: v.v, soft: true };
    for (const x of flat(o)) {
      if (x.t === 'o') {
        if (x.nsOf) {
          this.set(x.nsOf, k, v);
          continue;
        }
        if (k.t !== 'c') {
          x.rest = U(x.rest, v);
          continue;
        }
        const key = String(k.v);
        if (x.url && key === 'search') continue;
        if (x.url) {
          if (['pathname', 'hash'].includes(key)) continue;
          if (key === 'href') x.url = v;
          continue;
        }
        const old = x.props.get(key);
        if (!old) {
          const s = x.cls && typeof x.cls === 'object' ? this.findProto(x.cls, key, true) : null;
          if (s?.set) {
            this.callFn(s.set, [v], x);
            continue;
          }
        }
        if (old?.t === 'acc') {
          if (old.set) this.call(old.set, [v], x);
          continue;
        }
        if (
          old &&
          old.t !== 'live' &&
          (this.cond > x.dep || x.shared) &&
          !(old.t === 'c' && old.v === undefined)
        )
          x.props.set(key, U(old, v));
        else x.props.set(key, v);
      } else if (x.t === 'a') {
        if (k.t === 'c' && typeof k.v === 'number' && k.v < 5000) {
          while (x.els.length < k.v) x.els.push(UNDEF);
          x.els[k.v] = v;
        } else if (k.t === 'c' && k.v === 'length') {
          if (v.t === 'c' && v.v === 0 && !this.cond) {
            x.els = [];
            x.rest = null;
          }
        } else x.rest = U(x.rest, v);
      } else if (x.t === 'f' || x.t === 'k' || x.t === 'n') {
        x.props ??= new Map();
        if (k.t === 'c') {
          if (k.v === 'prototype' && x.t === 'f') x.proto = v;
          else x.props.set(String(k.v), v);
        }
      } else if (x.t === 'l') libSet(this, x, k.t === 'c' ? String(k.v) : null, v);
    }
  }
  // ---------- expressions
  eval(n, ctx, name) {
    this.tick();
    switch (n.type) {
      case 'Literal':
        if (n.regex) {
          let re;
          try {
            re = new RegExp(n.regex.pattern, n.regex.flags);
          } catch {
            return DATA;
          }
          return C(re);
        }
        return C(typeof n.value === 'bigint' ? Number(n.value) : n.value);
      case 'Identifier': {
        if (n.name === 'undefined') return UNDEF;
        const c = ctx.scope.find(n.name);
        if (c) return this.cellVal(c);
        if (n.name === 'arguments') return ctx.args || DATA;
        return L('%', n.name);
      }
      case 'ThisExpression':
        return ctx.thisV || UNDEF;
      case 'TemplateLiteral': {
        const vs = [];
        n.quasis.forEach((q, i) => {
          vs.push(C(q.value.cooked ?? q.value.raw));
          if (n.expressions[i]) vs.push(this.eval(n.expressions[i], ctx));
        });
        return concat(vs);
      }
      case 'TaggedTemplateExpression': {
        const tag = this.eval(n.tag, ctx);
        const vs = [];
        n.quasi.quasis.forEach((q, i) => {
          vs.push(C(q.value.cooked ?? ''));
          if (n.quasi.expressions[i]) vs.push(this.eval(n.quasi.expressions[i], ctx));
        });
        if (tag.t === 'l' && tag.root !== '%') {
          this.site = { node: n, mod: ctx.mod };
          return this.call(tag, [concat(vs)], null, n, ctx);
        }
        if (tag.t === 'f') {
          this.site = { node: n, mod: ctx.mod };
          return this.call(
            tag,
            [A(n.quasi.quasis.map((q) => C(q.value.cooked ?? ''))), ...vs.filter((_, i) => i % 2)],
            null,
            n,
            ctx,
          );
        }
        return concat(vs);
      }
      case 'ObjectExpression':
        return this.object(n, ctx);
      case 'ArrayExpression': {
        const a = A();
        a.dep = this.cond;
        for (const e of n.elements) {
          if (!e) {
            a.els.push(UNDEF);
            continue;
          }
          if (e.type === 'SpreadElement') {
            const it = this.iter(this.eval(e.argument, ctx));
            pushAll(a, it.els);
            if (it.rest) a.rest = U(a.rest, it.rest);
          } else a.els.push(this.eval(e, ctx));
        }
        return a;
      }
      case 'ArrowFunctionExpression':
      case 'FunctionExpression': {
        const f = this.closure(n, ctx, name);
        if (n.type === 'FunctionExpression' && n.id) {
          const s = new Scope(ctx.scope, ctx.inv);
          f.scope = s;
          s.vars.set(n.id.name, { v: f, inv: ctx.inv, dep: this.cond });
        }
        return f;
      }
      case 'ClassExpression': {
        const s = new Scope(ctx.scope, ctx.inv);
        const c2 = { ...ctx, scope: s };
        const k = this.mkClass(n, c2);
        if (n.id) s.vars.set(n.id.name, { v: k, inv: ctx.inv, dep: this.cond });
        return k;
      }
      case 'AwaitExpression':
        return this.eval(n.argument, ctx);
      case 'YieldExpression': {
        const v = n.argument ? this.eval(n.argument, ctx) : UNDEF;
        if (ctx.aw) return v;
        (ctx.yields ||= []).push(v);
        return DATA;
      }
      case 'SequenceExpression': {
        let v;
        for (const e of n.expressions) v = this.eval(e, ctx);
        return v;
      }
      case 'ConditionalExpression': {
        const t = truth(this.eval(n.test, ctx));
        if (t === true) return this.eval(n.consequent, ctx, name);
        if (t === false) return this.eval(n.alternate, ctx, name);
        const w = this.split(n.test, ctx),
          o = w && w.c.v;
        if (w) w.c.v = w.T;
        const a = this.guarded(n.test, ctx, () =>
          this.branch(() => this.eval(n.consequent, ctx, name)),
        );
        if (w) w.c.v = w.F;
        const b = this.branch(() => this.eval(n.alternate, ctx, name));
        if (w) w.c.v = o;
        this.exited = false;
        return U(a, b);
      }
      case 'LogicalExpression': {
        const a = this.eval(n.left, ctx);
        return this.logical(
          n.operator,
          a,
          n.operator === '&&'
            ? () => this.guarded(n.left, ctx, () => this.eval(n.right, ctx, name))
            : () => this.eval(n.right, ctx, name),
        );
      }
      case 'UnaryExpression': {
        if (n.operator === 'typeof') {
          const v = this.eval(n.argument, ctx);
          const ts = new Set(
            flat(v).map((x) =>
              x.t === 'c'
                ? x.soft
                  ? null
                  : typeof x.v
                : x.t === 's'
                  ? 'string'
                  : x.t === 'o' || x.t === 'a'
                    ? 'object'
                    : x.t === 'f' || x.t === 'k' || x.t === 'n'
                      ? 'function'
                      : x.t === 'l' &&
                          x.root === '%' &&
                          /^(fetch|process|require|Object|Symbol|Promise|globalThis|Buffer)$/.test(
                            x.p,
                          )
                        ? /^(process|globalThis)$/.test(x.p)
                          ? 'object'
                          : 'function'
                        : x.t === 'l' &&
                            x.root === '%' &&
                            /^(window|document|Bun|Deno|self|EdgeRuntime|importScripts|navigator)$/.test(
                              x.p,
                            )
                          ? 'undefined'
                          : null,
            ),
          );
          return ts.size === 1 && !ts.has(null) ? C([...ts][0]) : DATA;
        }
        const v = this.eval(n.argument, ctx);
        if (n.operator === '!') {
          const t = truth(v);
          return t === undefined ? DATA : C(!t);
        }
        if (n.operator === 'void') return UNDEF;
        if (n.operator === 'delete') return TRUE;
        if (v.t === 'c' && !v.soft && typeof v.v !== 'object') {
          try {
            return C(n.operator === '-' ? -v.v : n.operator === '+' ? +v.v : ~v.v);
          } catch {}
        }
        return derive(v);
      }
      case 'BinaryExpression':
        return this.binary(n, ctx);
      case 'AssignmentExpression': {
        if (n.operator === '=') {
          const v = this.eval(n.right, ctx, n.left.name);
          this.assign(n.left, v, ctx);
          return v;
        }
        const cur = this.eval(n.left, ctx);
        if (['||=', '&&=', '??='].includes(n.operator)) {
          const v = this.logical(n.operator.slice(0, -1), cur, () => this.eval(n.right, ctx));
          this.assign(n.left, v, ctx);
          return v;
        }
        const r = this.eval(n.right, ctx);
        let v =
          n.operator === '+='
            ? this.plus(cur, r)
            : cur.t === 'c' && r.t === 'c'
              ? DATA
              : derive(cur);
        this.assign(n.left, v, ctx);
        return v;
      }
      case 'UpdateExpression': {
        const v = this.eval(n.argument, ctx);
        this.assign(n.argument, DATA, ctx);
        return v.t === 'c' ? DATA : derive(v);
      }
      case 'MemberExpression': {
        if (n.object.type === 'Super') {
          const s = this.superOf(ctx);
          return this.protoGet(s, keyName(n.property, n.computed), ctx.thisV) || UNDEF;
        }
        const o = this.eval(n.object, ctx);
        this.site = { node: n, mod: ctx.mod };
        return n.computed
          ? this.getV(o, this.eval(n.property, ctx))
          : this.get(o, keyName(n.property, false));
      }
      case 'CallExpression':
        return this.callExpr(n, ctx);
      case 'NewExpression': {
        const f = this.eval(n.callee, ctx);
        const args = this.args(n.arguments, ctx);
        this.site = { node: n, mod: ctx.mod };
        return this.construct(f, args, n, ctx);
      }
      case 'ImportExpression': {
        const s = this.eval(n.source, ctx);
        if (isStr(s)) {
          try {
            return this.importVal(
              s.v.replace(/^\$PKG/, () => this.root),
              ctx.mod.file,
            );
          } catch (e) {
            if (e instanceof Budget) throw e;
            return GAP('import ' + s.v);
          }
        }
        this.site = { node: n, mod: ctx.mod };
        const alts = flat(s).filter(isStr);
        if (alts.length && alts.length === flat(s).length)
          return U(...alts.map((a) => this.importVal(a.v, ctx.mod.file)));
        return this.gap('dynamic import');
      }
      case 'MetaProperty':
        return n.meta.name === 'import'
          ? O({
              url: C('$PKG/' + ctx.mod.rel),
              dirname: ctx.mod.dirv,
              filename: ctx.mod.filev,
              main: TRUE,
            })
          : DATA;
      case 'SpreadElement':
        return this.eval(n.argument, ctx);
      default:
        if (TS_WRAP.has(n.type)) return this.eval(n.expression, ctx, name);
        return DATA;
    }
  }
  logical(op, a, right) {
    if (op === '??') {
      const fs_ = flat(a);
      if (fs_.every(isNil) && !fs_.some((x) => x.soft)) return right();
      const nn = fs_.filter((x) => !isNil(x));
      if (nn.length === fs_.length && !nn.some((x) => x.t === 'd')) return a;
      const b = this.branch(right);
      return U(...nn, b);
    }
    const t = truth(a);
    if (op === '||') {
      if (t === true) return a;
      if (t === false) return right();
      const b = this.branch(right);
      this.exited = false;
      return U(...flat(a).filter((x) => truth(x) !== false && !(x.t === 'c' && !x.v)), b);
    }
    if (t === false) return a;
    if (t === true) return right();
    const b = this.branch(right);
    this.exited = false;
    return U(
      ...flat(a)
        .filter((x) => x.t === 'c' && !x.v)
        .map((x) => (x.soft ? { t: 'c', v: x.v } : x)),
      flat(a).some((x) => x.t === 'd') ? { t: 'c', v: false, soft: true } : null,
      b,
    );
  }
  plus(a, b) {
    if (a.t === 'c' && b.t === 'c' && typeof a.v === 'number' && typeof b.v === 'number')
      return C(a.v + b.v);
    const num = (v) =>
      flat(v).some((x) => x.t === 'c' && typeof x.v === 'number') &&
      !flat(v).some((x) => x.t === 's' || isStr(x) || x.t === 'o' || x.t === 'a');
    if (
      (num(a) && num(b)) ||
      (num(b) &&
        flat(a).every(
          (x) => (x.t === 'd' && x.k !== 'param') || (x.t === 'c' && typeof x.v === 'number'),
        ))
    )
      return DATA;
    if (
      num(b) &&
      (a.t === 'u' || a.t === 'd') &&
      !flat(a).every((x) => isStr(x) || x.t === 's' || (x.t === 'd' && x.k === 'param'))
    )
      return DATA;
    return concat([a, b]);
  }
  strictEq(a, b) {
    const fa = flat(a),
      fb = flat(b);
    let res;
    let first = true;
    for (const x of fa)
      for (const y of fb) {
        let r;
        if (x.soft || y.soft) r = undefined;
        else if (x.t === 'c' && y.t === 'c')
          r =
            x.v === y.v ||
            (typeof x.v === 'string' &&
              typeof y.v === 'string' &&
              x.v.includes('$PKG/') &&
              y.v.includes('$PKG/') &&
              x.v.replace(/^file:\/\//, '') === y.v.replace(/^file:\/\//, ''));
        else if (x.t === 'd' || y.t === 'd')
          r =
            this.argv &&
            ((x.k === 'cfg' && x.n === 'argv' && isStr(y)) ||
              (y.k === 'cfg' && y.n === 'argv' && isStr(x)))
              ? false
              : undefined;
        else if (x.t === 's' || y.t === 's') {
          const s = x.t === 's' ? x : y,
            o = x.t === 's' ? y : x;
          if (o.t === 'c' && typeof o.v !== 'string') r = false;
          else if (o.t === 'c' && typeof s.p[0] === 'string' && !o.v.startsWith(s.p[0])) r = false;
          else r = undefined;
        } else if (x.t === 'c' || y.t === 'c') {
          const l = x.t === 'l' || y.t === 'l';
          r =
            l && (x.d?.pure || y.d?.pure)
              ? undefined
              : l
                ? (x.t === 'c' ? x : y).v == null
                  ? false
                  : undefined
                : false;
        } else
          r =
            x === y
              ? true
              : x.t === 'l' || y.t === 'l'
                ? undefined
                : x.id && y.id
                  ? false
                  : undefined;
        if (first) ((res = r), (first = false));
        else if (r !== res) return undefined;
        if (res === undefined) return undefined;
      }
    return res;
  }
  binary(n, ctx) {
    const a = this.eval(n.left, ctx);
    if (n.left.type === 'PrivateIdentifier') return DATA;
    const b = this.eval(n.right, ctx);
    const op = n.operator;
    if (op === '+') return this.plus(a, b);
    if (op === '===' || op === '!==') {
      const r = this.strictEq(a, b);
      return r === undefined ? DATA : C(op === '===' ? r : !r);
    }
    if (op === '==' || op === '!=') {
      let r;
      if (isNil(b) || isNil(a)) {
        const o = isNil(b) ? a : b;
        const qs = flat(o).map((x) => (x.soft || x.t === 'd' ? undefined : isNil(x)));
        r = qs.every((q) => q === qs[0]) ? qs[0] : undefined;
      } else r = this.strictEq(a, b);
      return r === undefined ? DATA : C(op === '==' ? r : !r);
    }
    if (op === 'in') {
      if (a.t === 'c' && b.t === 'o' && !b.rest)
        return C(b.props.has(String(a.v)) || !!(b.cls && this.protoGet(b.cls, String(a.v), b)));
      return DATA;
    }
    if (op === 'instanceof') {
      if (a.t === 'c' || a.t === 's') return FALSE;
      if (a.t === 'o' && typeof a.cls === 'object' && a.cls && b.t === 'k') {
        let k = a.cls,
          i = 0;
        while (k && k.t === 'k' && i++ < 20) {
          if (k === b || k.node === b.node) return TRUE;
          k = k.sup;
        }
        if (!k) return FALSE;
      }
      return DATA;
    }
    if (op === '|' && [a, b].some((x) => isStr(x) && x.v.startsWith('flags:')))
      return C('flags:' + [a, b].map((x) => (isStr(x) ? x.v.replace('flags:', '') : '')).join('|'));
    if (
      a.t === 'c' &&
      b.t === 'c' &&
      !a.soft &&
      !b.soft &&
      typeof a.v !== 'object' &&
      typeof b.v !== 'object'
    ) {
      const x = a.v,
        y = b.v;
      try {
        switch (op) {
          case '<':
            return C(x < y);
          case '>':
            return C(x > y);
          case '<=':
            return C(x <= y);
          case '>=':
            return C(x >= y);
          case '-':
            return C(x - y);
          case '*':
            return C(x * y);
          case '/':
            return C(x / y);
          case '%':
            return C(x % y);
          case '|':
            return C(x | y);
          case '&':
            return C(x & y);
          case '<<':
            return C(x << y);
          case '>>':
            return C(x >> y);
          case '**':
            return C(x ** y);
        }
      } catch {}
    }
    return DATA;
  }
  object(n, ctx) {
    const o = O();
    o.node = n;
    o.mod = ctx.mod;
    o.dep = this.cond;
    for (const p of n.properties) {
      if (p.type === 'SpreadElement') {
        const v = this.eval(p.argument, ctx);
        this.spread(o, v);
        continue;
      }
      const kv = p.computed ? this.eval(p.key, ctx) : null;
      const k = p.computed ? (kv.t === 'c' ? String(kv.v) : null) : keyName(p.key, false);
      if (p.kind === 'get' || p.kind === 'set') {
        const f = this.closure(p.value, ctx, k);
        const old = o.props.get(k);
        o.props.set(k, {
          t: 'acc',
          get: p.kind === 'get' ? f : old?.get,
          set: p.kind === 'set' ? f : old?.set,
        });
        continue;
      }
      let v = this.eval(p.value, ctx, k);
      if (v.t === 'c' && (v.v == null || typeof v.v === 'boolean') && k && this.reprop?.has(k))
        v = { t: 'c', v: v.v, soft: true };
      if (k === null) {
        if (kv.t === 'u' && kv.vs.every(isStr)) for (const q of kv.vs) o.props.set(q.v, v);
        else o.rest = U(o.rest, v);
      } else {
        o.props.delete(k);
        o.props.set(k, v);
      }
    }
    if (this.phase !== 'tools' && o.props.has('name') && this.toolObjs.length < 3000) {
      for (const h of [
        'handler',
        'execute',
        'run',
        'callback',
        'call',
        'handle',
        'cb',
        'invoke',
        'func',
        'fn',
        'action',
        'handleRequest',
      ])
        if (['f', 'n'].includes(o.props.get(h)?.t)) {
          if (
            ['description', 'inputSchema', 'parameters', 'schema', 'input', 'args'].some((q) =>
              o.props.has(q),
            )
          )
            this.toolObjs.push({ o, h });
          break;
        }
    }
    return o;
  }
  spread(o, v) {
    for (const x of flat(v)) {
      if (x.t === 'o' && !x.url) {
        const multi = v.t === 'u';
        for (const k of this.keys(x)) {
          const q = this.get(x, k);
          o.props.set(k, multi && o.props.has(k) ? U(o.props.get(k), q) : q);
        }
        if (x.rest) o.rest = U(o.rest, x.rest);
      } else if (x.t === 'd') o.rest = U(o.rest, x);
      else if (x.t === 'a') x.els.forEach((e, i) => o.props.set(String(i), e));
      else if (x.t === 'l') {
        o.libs = [...(o.libs || []), x];
      }
    }
  }
  mkClass(n, ctx) {
    {
      const len = n.end - n.start;
      if (len > 900 && len < 40000) {
        const t = ctx.mod.src.slice(n.start, n.end);
        if (/launchPersistentContext/.test(t) && /connectOverCDP/.test(t) && /_channel/.test(t))
          return L('playwright', 'playwright.BrowserType');
        if (/trimCache/.test(t) && /defaultArgs/.test(t) && /launch\s*\(/.test(t))
          return L('puppeteer', 'puppeteer.PuppeteerNode');
        if (/_parseSync|_parseAsync/.test(t) && /superRefine|_refinement/.test(t) && !n.superClass)
          return L('zod', 'zod.ZodType', { ctor: 1 });
        if (/interceptors/.test(t) && /getUri\s*\(/.test(t) && /_request\s*\(/.test(t))
          return L('axios', 'axios.Axios');
      }
    }
    const s = new Scope(ctx.scope, ctx.inv);
    const c = { ...ctx, scope: s };
    const k = {
      t: 'k',
      node: n,
      scope: s,
      mod: ctx.mod,
      sup: null,
      props: new Map(),
      id: ID++,
      methods: new Map(),
      fields: [],
      name: n.id?.name || '',
      ctor: null,
    };
    if (n.superClass) {
      let v = this.eval(n.superClass, ctx);
      if (v.t === 'u') v = v.vs.find((x) => x.t === 'k') || v.vs[0];
      if (v.t === 'c') v = null;
      k.sup = v;
    }
    if (n.id) s.vars.set(n.id.name, { v: k, inv: ctx.inv, dep: this.cond });
    const kc = { ...c, home: k, thisV: k };
    for (const m of n.body.body) {
      if (m.type === 'StaticBlock') {
        this.block(m.body, { ...kc, scope: new Scope(s, ctx.inv) });
        continue;
      }
      const kv = m.computed ? this.eval(m.key, c) : null;
      const key = m.computed
        ? kv.t === 'c'
          ? String(kv.v)
          : null
        : m.key && keyName(m.key, false);
      if (key == null) continue;
      if (m.type === 'MethodDefinition') {
        if (!m.value.body) continue;
        const f = this.closure(m.value, kc, key);
        f.thisV = null;
        if (m.kind === 'constructor') {
          k.ctor = f;
          continue;
        }
        if (m.kind === 'get' || m.kind === 'set') {
          const t = m.static ? k.props : k.methods;
          const old = t.get(key);
          t.set(key, {
            t: 'acc',
            get: m.kind === 'get' ? f : old?.get,
            set: m.kind === 'set' ? f : old?.set,
          });
        } else (m.static ? k.props : k.methods).set(key, f);
      } else if (m.type === 'PropertyDefinition' || m.type === 'AccessorProperty') {
        if (m.static) k.props.set(key, m.value ? this.eval(m.value, kc, key) : UNDEF);
        else k.fields.push([key, m.value]);
      }
    }
    return k;
  }
  superOf(ctx) {
    const h = ctx.home;
    return h?.t === 'k' ? h.sup : null;
  }
  findProto(k, key) {
    let i = 0;
    while (k && i++ < 30) {
      if (k.t === 'k') {
        const m = k.methods.get(key);
        if (m) return m;
        const pr = k.props.get('prototype');
        if (pr?.t === 'o' && pr.props.has(key)) return pr.props.get(key);
        k = k.sup;
      } else if (k.t === 'f') {
        const pr = k.proto;
        if (pr?.t === 'o') {
          if (pr.props.has(key)) return pr.props.get(key);
          k = pr.cls;
        } else return null;
      } else if (k.t === 'o') {
        if (k.props.has(key)) return k.props.get(key);
        k = k.cls;
      } else return null;
    }
    return null;
  }
  libBase(k) {
    let i = 0;
    while (k && i++ < 30) {
      if (k.t === 'l') return k;
      if (k.t === 'k') k = k.sup;
      else return k.t === 'd' ? k : null;
    }
    return null;
  }
  protoGet(k, key, self) {
    const m = this.findProto(k, key);
    if (m) {
      if (m.t === 'acc') return m.get ? this.call(m.get, [], self) : UNDEF;
      return m;
    }
    const b = this.libBase(k);
    if (b?.t === 'l') {
      return this.get(self?.t === 'o' ? (self.lib ??= newLib(this, b, [], null)) : b, key);
    }
    if (b?.t === 'd') return GAP('member of unresolved base class');
    return null;
  }
  get(o, key) {
    switch (o.t) {
      case 'u': {
        const r = [];
        for (const x of o.vs) if (!isNil(x)) r.push(this.get(x, key));
        return U(...r);
      }
      case 'o': {
        if (o.nsOf) return this.nsGet(o, key);
        if (o.url) return this.urlGet(o, key);
        const v = o.props.get(key);
        if (v) {
          if (v.t === 'live') {
            if ((this.liveD ??= 0) > 200) return DATA;
            this.liveD++;
            try {
              return v.get();
            } finally {
              this.liveD--;
            }
          }
          if (v.t === 'acc') return v.get ? this.call(v.get, [], o) : UNDEF;
          return v;
        }
        if (o.star) {
          const r = o.star(key);
          if (!(r.t === 'c' && r.v === undefined)) return r;
        }
        if (o.cls && typeof o.cls === 'object') {
          if (key === 'constructor') return o.cls;
          const m = this.protoGet(o.cls, key, o);
          if (m) return m;
        }
        if (o.libs) return this.get(o.libs[0], key);
        if (o.rest)
          return o.rest.t === 'u'
            ? U(...o.rest.vs, UNDEF)
            : o.rest.t === 'd'
              ? this.get(o.rest, key)
              : o.rest;
        if (o.cls === 'Map' && key === 'size') return DATA;
        return UNDEF;
      }
      case 'a':
        if (key === 'length' || key === 'size') return o.rest || o.maybe ? DATA : C(o.els.length);
        if (/^\d+$/.test(key)) return o.els[+key] ?? o.rest ?? UNDEF;
        return PURE_METHODS.has(key) ? N(key, (args) => this.method(o, key, args)) : UNDEF;
      case 'c':
        if (typeof o.v === 'string') {
          if ((key === 'href' || key === 'pathname') && o.v.includes('$PKG'))
            return C(o.v.replace(/^file:\/\//, ''));
          if (key === 'length') return C(o.v.length);
          if (/^\d+$/.test(key)) return C(o.v[+key]);
          return PURE_METHODS.has(key) ? N(key, (args) => this.method(o, key, args)) : UNDEF;
        }
        return o.v == null ? UNDEF : DATA;
      case 's':
        return key === 'length' ? DATA : DATA;
      case 'd':
        if (o.old) return o;
        if (o.k === 'param' && o.n === null) return this.param(key);
        if (o.k === 'gap') return o;
        if (o.k === 'cfg' && o.dflt) return DATA;
        if (key === 'length') return DATA;
        return o;
      case 'l': {
        const own = o.d?.own?.get(key);
        if (own) return own;
        const r = libGet(this, o, key);
        if (r.t === 'l' && r.root !== '%') this.usedLibs.add(r.root);
        return r;
      }
      case 'f':
      case 'k':
      case 'n': {
        if (o.t === 'k') {
          let k = o,
            i = 0;
          while (k && i++ < 30) {
            const v = k.props?.get(key);
            if (v) return v.t === 'acc' ? (v.get ? this.call(v.get, [], o) : UNDEF) : v;
            if (k.t === 'l') return this.get(k, key);
            k = k.sup;
          }
          if (key === 'prototype') {
            o.protoObj ??= Object.assign(O(), { props: o.methods });
            return o.protoObj;
          }
        } else {
          const v = o.props?.get(key);
          if (v) return v.t === 'acc' ? this.call(v.get, [], o) : v;
          if (key === 'prototype' && o.t === 'f') return (o.proto ??= O());
        }
        if (key === 'name') return C(o.name);
        if (key === 'bind' || key === 'call' || key === 'apply')
          return N(key, (a) => this.method(o, key, a));
        return UNDEF;
      }
    }
    return DATA;
  }
  urlGet(o, key) {
    switch (key) {
      case 'searchParams':
        return O({}, 'URLSearchParams');
      case 'href':
      case 'toString':
        return key === 'href' ? o.url : N('toString', () => o.url);
      case 'hostname':
      case 'host':
        return U(
          ...partsAlts(o.url).map((p) => {
            const m = typeof p[0] === 'string' && /^\w+:\/\/([^/?#:]+)/.exec(p[0]);
            return m && (p.length === 1 || p[0].length > m[0].length)
              ? C(m[1])
              : p.find((x) => typeof x === 'object') || DATA;
          }),
        );
      case 'protocol':
      case 'origin':
        return key === 'origin' ? o.url : DATA;
      case 'pathname': {
        const p = partsAlts(o.url);
        if (p.length === 1 && p[0].length === 1 && typeof p[0][0] === 'string') {
          const s = p[0][0];
          if (s.startsWith('$PKG')) return C(s);
          return DATA;
        }
        return derive(o.url);
      }
    }
    return DATA;
  }
  getV(o, k) {
    if (k.t === 'c' && k.v !== undefined)
      return this.get(o, typeof k.v === 'symbol' ? '@@' : String(k.v));
    if (k.t === 'u') {
      const ks = k.vs.filter((x) => x.t === 'c');
      if (ks.length === k.vs.length && ks.length < 80)
        return U(...ks.map((x) => this.get(o, String(x.v))));
    }
    const r = [];
    for (const x of flat(o)) {
      if (x.t === 'o' && !x.url && !x.nsOf) {
        let ks = this.keys(x);
        const pre = k.t === 's' && typeof k.p[0] === 'string' ? k.p[0] : '';
        if (pre) ks = ks.filter((q) => q.startsWith(pre));
        for (const q of ks.slice(0, 80)) {
          r.push(this.get(x, q));
        }
        if (x.rest) r.push(x.rest);
        r.push({ t: 'c', v: undefined, soft: true });
      } else if (x.t === 'a') r.push(...x.els.slice(0, 80), x.rest);
      else if (x.t === 'd') r.push(x.k === 'param' && x.n === null && !x.old ? this.param('*') : x);
      else if (x.t === 's') r.push(derive(x));
      else if (x.t === 'l')
        r.push(
          x.root === 'openapi-client-axios'
            ? L(x.root, x.p + '.*', x.d, true)
            : x.root === '%' && x.p === 'process.env'
              ? D('cfg', 'env')
              : x.d?.pure
                ? x
                : GAP('computed member of ' + x.p),
        );
      else r.push(DATA);
    }
    return U(...r);
  }
  keys(o) {
    if (o.nsOf) return this.keys(o.nsOf);
    if (o.keysOf) return o.keysOf();
    if (o.t === 'o') return [...o.props.keys()];
    if (o.props) return [...o.props.keys()];
    return [];
  }
  keysV(o) {
    const a = A();
    for (const x of flat(o)) {
      if (x.t === 'o') {
        for (const k of this.keys(x)) a.els.push(C(k));
        if (x.rest) a.rest = U(a.rest, derive(x.rest));
      } else if (x.t === 'a') {
        x.els.forEach((_, i) => a.els.push(C(String(i))));
        if (x.rest) a.rest = DATA;
      } else if (x.t === 'd') a.rest = U(a.rest, x);
      else if (x.t === 'l' || x.t === 's') a.rest = U(a.rest, DATA);
      else if (x.props) for (const k of x.props.keys()) a.els.push(C(k));
    }
    return a;
  }
  iter(v) {
    const a = A();
    const fl = flat(v);
    for (const x of fl) {
      if (x.t === 'a') {
        pushAll(a, x.els);
        if (x.rest) a.rest = U(a.rest, x.rest);
      } else if (x.t === 'o' && x.cls === 'Map') {
        for (const [k, q] of x.props) a.els.push(A([C(k), q]));
        if (x.rest) a.rest = U(a.rest, A([DATA, x.rest]));
      } else if (x.t === 'o' && x.cls === 'URLSearchParams') a.rest = U(a.rest, DATA);
      else if (x.t === 'o') {
        const it = this.get(x, '@@iterator');
        a.rest = U(a.rest, x.rest || DATA);
      } else if (isStr(x)) {
        if (x.v.length < 50) pushAll(a, [...x.v].map(C));
        else a.rest = DATA;
      } else if (x.t === 'd') a.rest = U(a.rest, x);
      else if (!isNil(x)) a.rest = U(a.rest, x.t === 'l' ? x : DATA);
    }
    return a;
  }
  args(ns, ctx) {
    const out = [];
    for (const a of ns) {
      if (a.type === 'SpreadElement') {
        const it = this.iter(this.eval(a.argument, ctx));
        out.push(...it.els);
        if (it.rest) {
          out.push(it.rest);
          out.rest = it.rest;
        }
      } else out.push(this.eval(a, ctx));
    }
    return out;
  }
  callExpr(n, ctx) {
    let c = n.callee;
    while (TS_WRAP.has(c.type)) c = c.expression;
    if (c.type === 'Super') {
      const s = this.superOf(ctx);
      const args = this.args(n.arguments, ctx);
      if (s?.t === 'k') this.initInst(s, ctx.thisV, args, n);
      else if (s?.t === 'f') this.callFn(s, args, ctx.thisV);
      else if (s?.t === 'l' && ctx.thisV?.t === 'o') {
        this.site = { node: n, mod: ctx.mod };
        ctx.thisV.lib = newLib(this, s, args, n);
      }
      if (ctx.home?.t === 'k') this.initFields(ctx.home, ctx.thisV);
      return UNDEF;
    }
    if (c.type === 'MemberExpression' && c.object.type !== 'Super') {
      const o = this.eval(c.object, ctx);
      const kv = c.computed ? this.eval(c.property, ctx) : C(keyName(c.property, false));
      if ((n.optional || c.optional) && o.t === 'c' && o.v == null) return UNDEF;
      const args = this.args(n.arguments, ctx);
      this.site = { node: n, mod: ctx.mod };
      if (kv.t === 'c') return this.method(o, String(kv.v), args, n, ctx, n.optional);
      if (kv.t === 'u' && kv.vs.length <= 24 && kv.vs.every((x) => x.t === 'c' && x.v != null)) {
        const site = this.site;
        return this.branch(() =>
          U(
            ...kv.vs.map((x) => {
              this.site = site;
              return this.method(o, String(x.v), args, n, ctx, n.optional);
            }),
          ),
        );
      }
      if (flat(o).some((x) => x.t === 'l' && isHttpLib(x))) {
        for (const x of flat(o))
          if (x.t === 'l' && isHttpLib(x)) {
            this.site = { node: n, mod: ctx.mod };
            callLib(this, L(x.root, x.p + '.get', x.d, x.inst), args, n, ctx, x, 'get');
            callLib(this, L(x.root, x.p + '.post', x.d, x.inst), args, n, ctx, x, 'post');
          }
        return DATA;
      }
      const f = this.getV(o, kv);
      return this.callU(f, args, o, n, ctx, 'dynamic method');
    }
    let f,
      self = null;
    if (c.type === 'MemberExpression') {
      const s = this.superOf(ctx);
      const k = keyName(c.property, c.computed);
      f = (s && this.protoGet(s, k, ctx.thisV)) || UNDEF;
      self = ctx.thisV;
      const args = this.args(n.arguments, ctx);
      this.site = { node: n, mod: ctx.mod };
      if (f.t === 'c') return DATA;
      return this.call(f, args, self, n, ctx);
    }
    f = this.eval(c, ctx);
    if (n.optional && f.t === 'c' && f.v == null) return UNDEF;
    const args = this.args(n.arguments, ctx);
    this.site = { node: n, mod: ctx.mod };
    if (f.t === 'c' && f.soft) return this.softCall(this.txt(c, ctx), n, ctx);
    if (f.t === 'c') {
      if (f.v == null) return this.gap('unresolved function ' + this.txt(c, ctx));
      return DATA;
    }
    return this.callU(f, args, self, n, ctx, this.txt(c, ctx));
  }
  txt(n, ctx) {
    return ctx.mod.src.slice(n.start, Math.min(n.end, n.start + 50)).replace(/\s+/g, ' ');
  }
  param(n) {
    this.params ??= new Map();
    let p = this.params.get(n);
    if (!p) this.params.set(n, (p = D('param', n)));
    return p;
  }
  age() {
    for (const p of this.params?.values() || []) {
      p.k = 'param';
      p.old = true;
      p.n = null;
    }
    this.params = new Map();
  } // values a finished call left in shared state no longer name a parameter
  softCall(what, n, ctx) {
    return this.phase !== 'tools' ||
      this.isGuarded(n, ctx) ||
      /(^|\.)_?(on[A-Z]\w*|\w*([cC]allback|[lL]istener|[hH]ook|[lL]og|[lL]ogger|cb|[rR]esolve|[rR]eject|[cC]lean\w*|dispose|debug|warn|error|info))$/.test(
        what || '',
      )
      ? DATA
      : this.gap('call with no known target: ' + (what || 'function'));
  }
  callU(f, args, self, n, ctx, what) {
    if (f.t !== 'u') return this.call(f, args, self, n, ctx, what);
    const fs_ = f.vs.filter((x) => x.t !== 'c');
    if (!fs_.length) return this.softCall(what, n, ctx);
    if (fs_.length === 1) return this.call(fs_[0], args, self, n, ctx, what);
    if (fs_.length > 60) return this.gap('dispatch over ' + fs_.length + ' functions');
    const site = this.site;
    return this.branch(() =>
      U(
        ...fs_.map((x) => {
          this.site = site;
          return this.call(x, args, self, n, ctx, what);
        }),
      ),
    );
  }
  call(f, args, self = null, n = null, ctx = null, what = '') {
    switch (f.t) {
      case 'f':
        return this.callFn(f, args, self);
      case 'n':
        return f.fn(args, self, n) || UNDEF;
      case 'l':
        return f.root === '%' ? callGlobal(this, f, args, n, ctx) : callLib(this, f, args, n, ctx);
      case 'u':
        return this.callU(f, args, self, n, ctx, what);
      case 'd':
        if (f.k === 'gap') {
          if (!f.rep)
            this.gap('unresolved call' + (f.w ? ' (' + f.w + ')' : what ? ' ' + what : ''));
          this.callbacks(args, GAP_SILENT);
          return REPORTED;
        }
        this.callbacks(args, DATA);
        return DATA;
      case 'k':
        return this.construct(f, args, n, ctx);
      case 'c':
        return f.v == null
          ? f.soft
            ? this.softCall(what, n, ctx)
            : this.gap('unresolved call ' + what)
          : DATA;
    }
    return DATA;
  }
  callbacks(args, v = DATA) {
    const r = [];
    for (const a of args)
      for (const x of flat(a))
        if (x.t === 'f' || (x.t === 'n' && x.name !== 'resolve'))
          r.push(this.branch(() => this.call(x, [v, v, v])));
    return r;
  }
  later(f) {
    if (this.dq) this.dq.push({ f, site: this.site });
    else this.branch(f);
  } // timers and event callbacks run once the current function is done
  scratch(f) {
    const c = this.cur;
    this.cur = this.newCol();
    try {
      return f();
    } finally {
      this.cur = c;
    }
  }
  key(v) {
    switch (v.t) {
      case 'c':
        return (v.soft ? '~' : '') + (typeof v.v === 'string' ? '"' + v.v : String(v.v));
      case 'd':
        return v.k + (v.old ? '!' : ':') + v.n;
      case 's':
        return v.p.map((x) => (typeof x === 'string' ? x : this.key(x))).join('\u0001');
      case 'u':
        return '(' + v.vs.map((x) => this.key(x)).join('|') + ')';
      case 'l':
        return 'L' + v.p + (v.d ? (v.d.id ??= ID++) : '');
      case 'n':
        return 'N' + (v.id ??= ID++);
      case 'o':
        if (v.props.size <= 8 && !v.cls && !v.rest && !v.libs && (this.kd ??= 0) < 2) {
          this.kd++;
          try {
            let s = '{';
            for (const [k, x] of v.props)
              s += k + ':' + (x.t === 'acc' || x.t === 'live' ? '?' + v.id : this.key(x)) + ',';
            return s;
          } finally {
            this.kd--;
          }
        }
        return '#' + v.id;
      default:
        return '#' + v.id;
    }
  }
  sig(f) {
    // recognise library functions inside minified bundles by unmistakable source text
    if (f.node.sig !== undefined) return f.node.sig;
    const s = f.node;
    if (f.name === '__addDisposableResource') return (s.sig = 'using');
    if (
      s.params.length === 3 &&
      s.end - s.start < 1500 &&
      /Object expected\./.test(f.mod.src.slice(s.start, s.end)) &&
      /ispose/.test(f.mod.src.slice(s.start, s.end))
    )
      return (s.sig = 'using');
    const len = s.end - s.start;
    let r = null;
    if (s.params.length >= 2 && len > 400 && len < 3500) {
      const t = f.mod.src.slice(s.start, s.end);
      if (/_zod\.traits|\.traits\.has\(/.test(t) && /Symbol\.hasInstance/.test(t))
        return (s.sig = 'zodctor');
      if (/x-goog-api-client/.test(t) || /gl-node\//.test(t)) r = 'gapi';
    }
    if (len < 2500 && len >= 700) {
      const t = f.mod.src.slice(s.start, s.end);
      if (/sent:/.test(t) && /label:/.test(t) && /trys:/.test(t)) r = 'generator';
    }
    if (len < 1400) {
      const t = f.mod.src.slice(s.start, s.end).replace(/^\s*\/\/.*$/gm, '');
      if (
        /__esModule/.test(t) &&
        /default/.test(t) &&
        s.params.length <= 3 &&
        !/require\(/.test(t) &&
        t.length < 500
      )
        r = 'toESM';
      else if (/\.prototype\.request/.test(t) && /\.create\s*=\s*function/.test(t)) r = 'axios';
      else if (/^function __exportStar|__exportStar/.test(t.slice(0, 30))) r = 'exportStar';
      else if (
        /\.next\(/.test(t) &&
        /\.throw\(|"throw"/.test(t) &&
        /\.done/.test(t) &&
        /Promise/.test(t)
      )
        r = 'awaiter';
      else if (/sent:/.test(t) && /label:/.test(t) && /trys:/.test(t)) r = 'generator';
    }
    if (!r && len > 8000 && len < 80000) {
      const t = f.mod.src.slice(s.start, s.end);
      if (/camel-case-expansion/.test(t) && /dot-notation/.test(t) && /coerc/.test(t))
        return (s.sig = 'argv');
    }
    if (!r && len > 1500 && len < 30000) {
      const t = f.mod.src.slice(s.start, s.start + 30000);
      if (
        /Only HTTP\(S\) protocols are supported|only absolute urls are supported|URL scheme "\$\{?.{0,20}is not supported/i.test(
          t,
        ) &&
        /redirect/.test(t)
      )
        r = 'fetch';
    }
    return (s.sig = r);
  }
  factory(f, args) {
    // module wrapper call: replace a known library's entry module by its model
    const n = f.node;
    if (n.fac === undefined) {
      const len = n.end - n.start;
      n.fac = null;
      if (len > 400) {
        const t = f.mod.src.slice(n.start, n.end);
        for (const [lib, test] of FACTORY)
          if (test(t)) {
            n.fac = lib;
            break;
          }
      }
    }
    if (!n.fac) return false;
    const m = args.find((a) => a.t === 'o' && a.props.has('exports'));
    if (!m) return false;
    m.props.set(
      'exports',
      L(n.fac, n.fac, isModelled(n.fac, '') && !isPureLib(n.fac) ? null : { pure: true }),
    );
    this.usedLibs.add(n.fac);
    return true;
  }
  callFn(f, args, self) {
    this.tick();
    const node = f.node;
    if (!node.body) return UNDEF;
    if (
      args.length &&
      args.length < 4 &&
      args.some((a) => a.t === 'o' && a.props.has('exports')) &&
      this.factory(f, args)
    )
      return UNDEF;
    const sig = this.sig(f);
    if (sig) {
      if (sig === 'toESM') {
        const a = args[0] || UNDEF;
        if (a.t === 'o' && !a.props.has('__esModule')) {
          const o = O();
          o.nsOf = a;
          return o;
        }
        if (a.t === 'f' || a.t === 'k' || a.t === 'n') {
          const o = O({ default: a });
          return o;
        }
        return a;
      }
      if (sig === 'using') return args[1] || UNDEF;
      if (sig === 'argv') {
        const o = O({ argv: D('cfg', 'argv') });
        o.rest = D('cfg', 'argv');
        return o;
      }
      if (sig === 'zodctor')
        return L('zod', 'zod.' + (isStr(args[0] || UNDEF) ? args[0].v : 'ctor'), { ctor: 1 });
      if (sig === 'gapi' && args[0]?.t === 'o') {
        const o = this.get(args[0], 'options');
        return callLib(this, L('gaxios', 'gaxios'), [o], null, null);
      }
      if (sig === 'axios')
        return L('axios', 'axios', { base: args[0] ? this.get(args[0], 'baseURL') : null });
      if (sig === 'fetch') return callLib(this, L('node-fetch', 'node-fetch'), args, null, null);
      if (sig === 'awaiter') {
        const g = args[args.length - 1];
        if (g && flat(g).some((x) => x.t === 'f')) {
          const it = args[1] ? this.iter(args[1]) : A();
          this.awaiting = true;
          const r = this.callU(g, [...it.els, ...(it.rest ? [it.rest] : [])], args[0]);
          this.awaiting = false;
          return r;
        }
      }
      if (sig === 'generator') {
        const g = args[1];
        if (g) {
          const st = O({ label: DATA, sent: N('sent', () => DATA), trys: A() });
          const r = this.callU(g, [st]);
          const o = [];
          for (const x of flat(r))
            if (x.t === 'a' && x.els[0]?.t === 'c' && x.els[0].v === 2) o.push(x.els[1] || UNDEF);
          return o.length ? U(...o) : DATA;
        }
      }
      if (sig === 'exportStar') {
        if (args[1]?.t === 'o') {
          this.spread(args[0], args[1]);
        }
        return UNDEF;
      }
    }
    const k =
      f.id + '|' + (self ? this.key(self) : '') + '|' + args.map((a) => this.key(a)).join(',');
    const memo = this.cur.memo;
    const m = memo.get(k);
    if (m !== undefined) return m === 0 ? DATA : m;
    const nc = this.nodeCount.get(node) || 0;
    if (
      nc >= 3 &&
      !(
        nc < 60 &&
        (node.loader ??=
          node.end - node.start < 900 &&
          /exports|\(\w+ ?= ?0\)/.test(f.mod.src.slice(node.start, node.end)))
      )
    )
      return DATA;
    if (this.depth > 130) return this.gap('call depth limit');
    const cost = this.cur.cost,
      c0 = cost.get(node);
    if (
      c0 &&
      (c0.self > (this.phase === 'tools' ? 60000 : 400000) * (this.costMul || 1) ||
        (c0.n > 25 &&
          c0.all > (this.phase === 'tools' ? 120000 : 400000) * (this.costMul || 1) &&
          !c0.good))
    ) {
      if (this.phase === 'tools') {
        if (!c0.told) {
          c0.told = true;
          (this.heavy ??= new Map()).set(node, (this.heavy.get(node) || 0) + 1);
        }
        return this.gap('function too costly to follow: ' + (f.name || 'anonymous'));
      }
      return DATA;
    }
    if (
      this.phase === 'tools' &&
      this.heavy &&
      this.costMul <= 1 &&
      this.heavy.get(node) >= 2 &&
      c0 &&
      c0.n >= 2
    )
      return this.gap('function too costly to follow: ' + (f.name || 'anonymous'));
    const col = this.cur,
      s0 = this.steps,
      k0 = this.childSteps || 0,
      g0 = this.regs.length + this.handlers.length + this.mods.size;
    this.childSteps = 0;
    memo.set(k, 0);
    this.nodeCount.set(node, nc + 1);
    this.depth++;
    this.stack.push(f);
    if (!this.cur.fns.has(node)) this.cur.fns.set(node, { f, order: this.cur.n++ });
    const aw = this.awaiting;
    this.awaiting = false;
    const dq = this.dq;
    this.dq = [];
    const site = this.site,
      oc = this.cond;
    const inv = ++this.inv;
    const scope = new Scope(f.scope, inv);
    const ctx = {
      mod: f.mod,
      scope,
      fscope: scope,
      thisV: node.type === 'ArrowFunctionExpression' ? f.thisV : self || f.thisV || UNDEF,
      home: f.home,
      ret: [],
      inv,
      args: node.type === 'ArrowFunctionExpression' ? f.cargs : A(args),
      yields: null,
      aw,
    };
    let res;
    try {
      node.params.forEach((p, i) => {
        if (p.type === 'Identifier' && p.name === 'this') return;
        if (p.type === 'RestElement')
          this.bind(
            p.argument,
            args.rest && args.length === 1 ? A([], args.rest) : A(args.slice(i)),
            ctx,
            true,
          );
        else this.bind(p, args[i] ?? args.rest ?? UNDEF, ctx, true);
      });
      if (node.body.type === 'BlockStatement') {
        const r = this.block(node.body.body, ctx);
        if (r !== 1 && ctx.ret.length) ctx.ret.push(UNDEF);
        res = ctx.yields ? A(ctx.yields) : ctx.ret.length ? U(...ctx.ret) : UNDEF;
      } else res = this.eval(node.body, ctx);
      for (let i = 0; i < this.dq.length && i < 200; i++) {
        const q = this.dq[i];
        this.site = q.site;
        this.branch(q.f);
      }
    } finally {
      this.dq = dq;
      this.exited = false;
      this.stack.pop();
      this.depth--;
      this.nodeCount.set(node, nc);
      this.cond = oc;
      this.site = site;
      if (memo.get(k) === 0) memo.delete(k);
      const all = this.steps - s0;
      {
        let c = col.cost.get(node);
        if (!c) col.cost.set(node, (c = { self: 0, all: 0, n: 0, good: false }));
        c.self += all - this.childSteps;
        c.all += all;
        c.n++;
        if (this.regs.length + this.handlers.length + this.mods.size !== g0) c.good = true;
      }
      this.childSteps = k0 + all;
    }
    memo.set(k, res);
    return res;
  }
  initFields(k, inst) {
    if (inst?.t !== 'o') return;
    const ctx = {
      mod: k.mod,
      scope: new Scope(k.scope, ++this.inv),
      thisV: inst,
      home: k,
      ret: [],
      inv: this.inv,
    };
    ctx.fscope = ctx.scope;
    for (const [key, v] of k.fields) {
      let x = v ? this.eval(v, ctx, key) : UNDEF;
      if (x.t === 'c' && (x.v == null || typeof x.v === 'boolean') && this.reprop?.has(key))
        x = { t: 'c', v: x.v, soft: true };
      inst.props.set(key, x);
    }
  }
  initInst(k, inst, args, n) {
    if (k.ctor) {
      if (!k.sup) this.initFields(k, inst);
      this.callFn(k.ctor, args, inst);
    } else {
      if (k.sup?.t === 'k') this.initInst(k.sup, inst, args, n);
      else if (k.sup?.t === 'l') inst.lib = newLib(this, k.sup, args, n);
      this.initFields(k, inst);
    }
  }
  construct(f, args, n, ctx) {
    switch (f.t) {
      case 'k': {
        const o = O({}, f);
        o.dep = this.cond;
        o.site = n || f.node;
        const nc = this.nodeCount.get(f.node) || 0;
        if (nc >= 3) return o;
        this.nodeCount.set(f.node, nc + 1);
        try {
          this.initInst(f, o, args, n);
        } finally {
          this.nodeCount.set(f.node, nc);
        }
        if (this.phase !== 'tools' && this.toolObjs.length < 3000) {
          for (const h of ['execute', 'handler', 'run', 'call', 'handle', 'invoke', 'toolCall']) {
            if (
              this.findProto(f, h)?.t === 'f' &&
              (o.props.has('name') || this.findProto(f, 'name'))
            ) {
              this.toolObjs.push({ o, h, cls: true });
              break;
            }
          }
        }
        return o;
      }
      case 'f': {
        if (f.node.oac === undefined) {
          const t = f.mod.src.slice(f.node.start, Math.min(f.node.end, f.node.start + 3000));
          f.node.oac =
            /initSync\(\) can't be called|this\.initSync\s*=/.test(t) &&
            /createAxiosInstance/.test(t);
        }
        if (f.node.oac)
          return newLib(this, L('openapi-client-axios', 'openapi-client-axios'), args, n);
        const o = O({}, f);
        o.dep = this.cond;
        const r = this.callFn(f, args, o);
        return r && (r.t === 'o' || r.t === 'l' || r.t === 'a') ? r : o;
      }
      case 'l':
        return f.root === '%' ? newGlobal(this, f, args, n, ctx) : newLib(this, f, args, n);
      case 'n':
        return f.fn(args) || DATA;
      case 'u': {
        const xs = f.vs.filter((x) => x.t !== 'c');
        return U(...xs.slice(0, 20).map((x) => this.construct(x, args, n, ctx)));
      }
      case 'd':
        if (f.k === 'gap' && !f.rep) {
          this.gap('unresolved constructor' + (f.w ? ' (' + f.w + ')' : ''));
        }
        this.callbacks(args);
        return f.k === 'gap' ? REPORTED : DATA;
    }
    return this.gap('unresolved constructor');
  }
  // ---------- method calls
  method(o, key, args, n = null, ctx = null, opt = false) {
    if (o.t === 'l' && o.root !== '%') {
      const own = o.d?.own?.get(key);
      if (own) return this.callU(own, args, o, n, ctx, '.' + key);
      if ((key === 'bind' || key === 'call' || key === 'apply') && o.p.includes('.')) {
        const last = o.p.slice(o.p.lastIndexOf('.') + 1);
        const par = o.par || L(o.root, o.p.slice(0, o.p.lastIndexOf('.')), o.d, o.inst);
        const go = (a) => {
          const m = REGNAMES.has(last) ? this.registration(par, last, a, n, ctx) : null;
          return m || callLib(this, o, a, n, ctx, par, last);
        };
        if (key === 'bind') {
          const pre = args.slice(1),
            site = this.site;
          return N('bound', (a) => {
            const m = REGNAMES.has(last)
              ? this.registration(par, last, [...pre, ...a], n, ctx)
              : null;
            return m || callLib(this, o, [...pre, ...a], n, ctx, par, last);
          });
        }
        return go(key === 'call' ? args.slice(1) : args[1] ? this.iter(args[1]).els : []);
      }
    }
    if (o.t === 'u') {
      const xs = o.vs.filter((x) => !isNil(x));
      if (!xs.length)
        return this.method(
          UNDEF,
          key,
          args,
          n,
          ctx,
          opt ||
            (key !== 'then' &&
              key !== 'catch' &&
              key !== 'finally' &&
              o.vs.some((x) => x.soft) &&
              this.phase !== 'tools'),
        );
      if (xs.length > 40) {
        const ob = xs.filter((x) => !['c', 's', 'd'].includes(x.t)),
          pr = xs.filter((x) => ['c', 's', 'd'].includes(x.t));
        if (ob.length > 30 || !PURE_METHODS.has(key)) {
          if (ob.length > 60 || !ob.length) return this.gap('dispatch over many receivers .' + key);
        }
        xs.length = 0;
        xs.push(...ob, ...pr.slice(0, 8), derive({ t: 'u', vs: pr }));
      }
      if (xs.length === 1) return this.method(xs[0], key, args, n, ctx, opt);
      const s = this.site;
      return this.branch(() =>
        U(
          ...xs.map((x) => {
            this.site = s;
            return this.method(x, key, args, n, ctx, opt);
          }),
        ),
      );
    }
    if (REGNAMES.has(key)) {
      const r = this.registration(o, key, args, n, ctx);
      if (r) return r;
    }
    // user-defined first
    if (
      (o.t === 'o' && !o.url && o.cls !== 'Map' && o.cls !== 'URLSearchParams') ||
      o.t === 'k' ||
      ((o.t === 'f' || o.t === 'n') && o.props?.has(key))
    ) {
      const f = this.get(o, key);
      if (
        (key === 'parse' ||
          key === 'safeParse' ||
          key === 'parseAsync' ||
          key === 'safeParseAsync') &&
        args.length &&
        f.t !== 'l' &&
        (f.t === 'c' ||
          f.t === 'd' ||
          (f.t === 'f' &&
            /_zod|_parse|issues|safeParse|ZodError|_run|~standard/.test(
              f.mod.src.slice(f.node.start, f.node.end),
            )))
      )
        return key.startsWith('safe') ? O({ success: DATA, data: args[0], error: DATA }) : args[0];
      if (f.t !== 'c') return this.callU(f, args, o, n, ctx, '.' + key);
      if (opt) return UNDEF;
      if (key === 'then') {
        const r = args[0] ? this.callU(args[0], [o], null, n, ctx) : o;
        if (args[1]) this.branch(() => this.callU(args[1], [DATA]));
        return r;
      }
      if (key === 'catch' || key === 'finally') {
        if (args[0]) this.branch(() => this.callU(args[0], key === 'catch' ? [DATA] : []));
        return o;
      }
      if (PURE_METHODS.has(key) || EVENTY.has(key)) {
        this.callbacks(args);
        return DATA;
      }
      if (f.soft) return this.softCall('.' + key, n, ctx);
      if (o.rest) return this.softCall('.' + key, n, ctx);
      return this.gap(`unresolved method .${key}()`);
    }
    if (key === 'then') {
      const f = args[0];
      const r = f && !isNil(f) ? this.callU(f, [o], null, n, ctx) : o;
      if (args[1]) this.branch(() => this.callU(args[1], [DATA]));
      return r;
    }
    if (key === 'catch') {
      let r = null;
      if (args[0]) r = this.branch(() => this.callU(args[0], [DATA]));
      return U(o, r && !isNil(r) ? r : null);
    }
    if (key === 'finally') {
      if (args[0]) this.branch(() => this.callU(args[0], []));
      return o;
    }
    switch (o.t) {
      case 'f':
      case 'n':
        if (key === 'call') return this.call(o, args.slice(1), args[0], n, ctx);
        if (key === 'apply')
          return this.call(
            o,
            args[1]
              ? (() => {
                  const it = this.iter(args[1]);
                  const a = [...it.els];
                  if (it.rest) {
                    a.push(it.rest);
                    a.rest = it.rest;
                  }
                  return a;
                })()
              : [],
            args[0],
            n,
            ctx,
          );
        if (key === 'bind') {
          const pre = args.slice(1),
            self = args[0];
          if (o.t === 'f' && !pre.length)
            return { ...o, thisV: self, id: ID++, bound: true, props: o.props, node: o.node };
          return N('bound', (a, s) => this.call(o, [...pre, ...a], self));
        }
        if (key === 'toString' || SAFE.has(key)) return DATA;
        return opt ? UNDEF : this.gap(`unresolved static .${key}()`);
      case 'l': {
        const f = this.get(o, key);
        return f.t === 'l' && f.root === '%'
          ? callGlobal(this, f, args, n, ctx)
          : f.t === 'c'
            ? DATA
            : callLib(this, f, args, n, ctx, o, key);
      }
      case 'a':
        return this.arrMethod(o, key, args);
      case 'c':
        if (o.v == null) {
          if (opt) return DATA;
          if (SAFE.has(key)) {
            if (this.phase === 'tools') this.callbacks(args, UNSET);
            return UNSET;
          }
          this.callbacks(args);
          return this.softCall('.' + key, n, ctx);
        }
        if (typeof o.v === 'string') return this.strMethod(o, key, args);
        if (o.v instanceof RegExp) {
          if (key === 'test' && isStr(args[0] || UNDEF))
            return C(new RegExp(o.v.source, o.v.flags.replace('g', '')).test(args[0].v));
          return key === 'exec'
            ? args[0] && args[0].t === 'c'
              ? (() => {
                  const m = o.v.exec(String(args[0].v));
                  return m ? this.fromJS([...m]) : NULL;
                })()
              : derive(args[0] || DATA)
            : DATA;
        }
        return DATA;
      case 's':
        return this.strMethod(o, key, args);
      case 'o':
        if (o.cls === 'Map') return this.mapMethod(o, key, args);
        if (o.url) return key === 'toString' || key === 'toJSON' ? o.url : DATA;
        return DATA;
      case 'd':
        if (o.k === 'gap') {
          if (SAFE.has(key)) {
            this.callbacks(args, o);
            return o;
          }
          if (!o.rep) this.gap(`unresolved call .${key}()` + (o.w ? ' (' + o.w + ')' : ''));
          this.callbacks(args, GAP_SILENT);
          return REPORTED;
        }
        return this.dataMethod(o, key, args);
    }
    return DATA;
  }
  dataMethod(o, key, args) {
    if (key === 'reduce') {
      return U(
        args[1],
        this.branch(() => this.callU(args[0] || DATA, [args[1] || o, o, DATA])),
      );
    }
    if (['map', 'flatMap'].includes(key)) {
      const r = args[0] ? this.branch(() => this.callU(args[0], [o, DATA, o])) : DATA;
      return A([], flat(r).some((x) => x.t === 'a') && key === 'flatMap' ? DATA : r);
    }
    if (
      [
        'filter',
        'find',
        'sort',
        'slice',
        'reverse',
        'trim',
        'toLowerCase',
        'toUpperCase',
        'toString',
        'at',
        'pop',
        'shift',
        'concat',
        'replace',
        'replaceAll',
        'normalize',
        'substring',
        'substr',
        'padStart',
        'split',
        'flat',
        'join',
        'values',
        'keys',
        'entries',
        'match',
        'get',
        'trimEnd',
        'trimStart',
        'item',
      ].includes(key)
    ) {
      const pred = key === 'replace' || key === 'replaceAll';
      if (args[pred ? 1 : 0] && !isStr(args[0])) this.callbacks(args.slice(pred ? 1 : 0), o);
      return o.k === 'param' && key === 'match' ? o : o;
    }
    if (key === 'on' || key === 'once' || key === 'addListener' || key === 'addEventListener') {
      this.later(() => this.callbacks(args, DATA));
      return o;
    }
    if (key === 'forEach' || key === 'then') {
      this.callbacks(args, key === 'forEach' ? o : DATA);
      return o;
    }
    this.callbacks(args, DATA);
    if (key === 'pipe' && args[0]) return args[0];
    if (key === 'validate' && args[0]) return O({ value: args[0], issues: DATA });
    if (o.k === 'cfg') return o;
    return DATA;
  }
  strMethod(o, key, args) {
    if (
      o.t === 'c' &&
      (o.v === 'true' || o.v === 'false') &&
      /^(slice|substring|substr)$/.test(key)
    )
      return DATA;
    if (
      o.t === 'c' &&
      args.every((a) => a.t === 'c') &&
      typeof ''[key] === 'function' &&
      !args.some((a) => typeof a.v === 'function')
    ) {
      try {
        const r = o.v[key](...args.map((a) => a.v));
        if (r === null || typeof r !== 'object') return C(r);
        if (Array.isArray(r) && r.length < 500) return this.fromJS([...r]);
      } catch {}
      return DATA;
    }
    switch (key) {
      case 'trim':
      case 'toString':
      case 'toLowerCase':
      case 'toUpperCase':
      case 'normalize':
      case 'valueOf':
      case 'trimEnd':
      case 'trimStart':
      case 'toWellFormed':
        return o;
      case 'replace':
      case 'replaceAll': {
        if (args[1] && args[1].t === 'f') this.callbacks([args[1]], o);
        if (o.t === 'c' && args[0]?.t === 'c' && args[1]) {
          const re = args[0].v;
          const ps = [];
          let last = 0;
          const s = o.v;
          try {
            const it =
              re instanceof RegExp
                ? s.matchAll(
                    new RegExp(re.source, re.flags.includes('g') ? re.flags : re.flags + 'g'),
                  )
                : null;
            if (it) {
              for (const m of it) {
                ps.push(
                  C(s.slice(last, m.index)),
                  args[1].t === 'f'
                    ? derive(
                        this.scratch(() => this.call(args[1], [C(m[0]), ...m.slice(1).map(C)])),
                      )
                    : args[1],
                );
                last = m.index + m[0].length;
                if (!re.global && key === 'replace') break;
              }
            } else {
              const i = s.indexOf(String(re));
              if (i >= 0) {
                ps.push(C(s.slice(0, i)), args[1]);
                last = i + String(re).length;
              }
            }
            ps.push(C(s.slice(last)));
            return concat(ps);
          } catch {}
        }
        if (o.t === 's') {
          const re = args[0]?.t === 'c' ? args[0].v : null;
          const rep = args[1]?.t === 'c' ? String(args[1].v) : null;
          if (typeof re === 'string' && args[1]) {
            const p = [];
            let hit = false;
            for (const x of o.p) {
              if (typeof x === 'string' && x.includes(re) && (key === 'replaceAll' || !hit)) {
                hit = true;
                const i = x.indexOf(re);
                p.push(C(x.slice(0, i)), args[1], C(x.slice(i + re.length)));
              } else p.push(typeof x === 'string' ? C(x) : x);
            }
            return hit ? concat(p) : o;
          }
          if (
            rep === '' &&
            re instanceof RegExp &&
            /\$$/.test(re.source) &&
            typeof o.p[o.p.length - 1] === 'string'
          ) {
            return mk([...o.p.slice(0, -1), o.p[o.p.length - 1].replace(re, '')]);
          }
        }
        return o;
      }
      case 'split':
        return A([], derive(o));
      case 'startsWith':
        if (o.t === 's' && isStr(args[0] || UNDEF) && typeof o.p[0] === 'string') {
          if (o.p[0].startsWith(args[0].v)) return TRUE;
          if (!args[0].v.startsWith(o.p[0])) return FALSE;
        }
        return DATA;
      case 'includes':
        if (
          o.t === 's' &&
          isStr(args[0] || UNDEF) &&
          o.p.some((x) => typeof x === 'string' && x.includes(args[0].v))
        )
          return TRUE;
        return DATA;
      case 'slice':
      case 'substring':
      case 'substr':
        if (o.t === 's' && args[0]?.t === 'c' && args[0].v === 0 && args[1]?.t === 'c') return o;
        if (
          o.t === 's' &&
          args[0]?.t === 'c' &&
          typeof args[0].v === 'number' &&
          args[0].v > 0 &&
          args.length === 1 &&
          typeof o.p[0] === 'string' &&
          o.p[0].length >= args[0].v
        )
          return mk([o.p[0].slice(args[0].v), ...o.p.slice(1)]);
        return args[0]?.t === 'c' && args[0].v === 0 ? o : derive(o);
      case 'concat':
        return concat([o, ...args]);
      case 'match':
      case 'matchAll':
        return derive(o);
      case 'endsWith':
        if (
          o.t === 's' &&
          isStr(args[0] || UNDEF) &&
          typeof o.p[o.p.length - 1] === 'string' &&
          o.p[o.p.length - 1].length >= args[0].v.length
        )
          return C(o.p[o.p.length - 1].endsWith(args[0].v));
        return DATA;
      case 'padStart':
      case 'padEnd':
      case 'repeat':
        return o;
    }
    this.callbacks(args);
    return DATA;
  }
  mapMethod(o, key, args) {
    const k = args[0];
    switch (key) {
      case 'set':
        if (k && args[1]) this.setMap(o, k, args[1]);
        return o;
      case 'get':
        if (k?.t === 'c') return o.props.get(String(k.v)) ?? o.rest ?? UNDEF;
        return U(...[...o.props.values()].slice(0, 80), o.rest, {
          t: 'c',
          v: undefined,
          soft: true,
        });
      case 'has':
        if (k?.t === 'c' && !o.rest && !this.softMaps) {
          return o.props.has(String(k.v)) ? TRUE : { t: 'c', v: false, soft: true };
        }
        return DATA;
      case 'values':
        return A([...o.props.values()], o.rest);
      case 'keys':
        return A([...o.props.keys()].map(C), o.rest ? DATA : null);
      case 'entries':
        return A(
          [...o.props].map(([a, b]) => A([C(a), b])),
          o.rest ? A([DATA, o.rest]) : null,
        );
      case 'forEach':
        for (const [a, b] of [...o.props].slice(0, 500)) this.callU(args[0], [b, C(a), o]);
        if (o.rest) this.branch(() => this.callU(args[0], [o.rest, DATA, o]));
        return UNDEF;
      case 'delete':
        return DATA;
      case 'clear':
        return UNDEF;
    }
    return DATA;
  }
  setMap(o, k, v) {
    if (k.t === 'c' && (k.v === null || typeof k.v !== 'object')) {
      const q = String(k.v);
      o.props.set(q, o.props.has(q) && this.cond > o.dep ? U(o.props.get(q), v) : v);
    } else o.rest = U(o.rest, v);
  }
  arrMethod(o, key, args) {
    const cb = args[0];
    const each = (f) => {
      const s = this.site;
      let i = 0;
      const out = [];
      for (const e of o.els.slice(0, 1500)) {
        this.site = s;
        out.push(f(e, C(i++)));
      }
      this.site = s;
      return out;
    };
    switch (key) {
      case 'push':
      case 'unshift':
      case 'add':
        if (this.cond > (o.dep ?? 0)) o.maybe = true;
        if (args.rest) {
          pushAll(o, args.slice(0, -1));
          o.rest = U(o.rest, args.rest);
        } else if (o.els.length > 4000) return DATA;
        else if (this.cond > 3 && o.els.length > 200) o.rest = U(o.rest, ...args);
        else key === 'unshift' ? o.els.unshift(...args.slice(0, 1000)) : pushAll(o, args);
        return DATA;
      case 'map': {
        const r = each((e, i) => this.callU(cb, [e, i, o]));
        return A(r, o.rest ? this.branch(() => this.callU(cb, [o.rest, DATA, o])) : null);
      }
      case 'flatMap': {
        const r = A();
        for (const v of each((e, i) => this.callU(cb, [e, i, o]))) {
          const q = this.iter(v.t === 'a' || v.t === 'u' ? v : A([v]));
          pushAll(r, q.els);
          if (q.rest) r.rest = U(r.rest, q.rest);
        }
        if (o.rest) {
          r.rest = U(
            r.rest,
            this.iter(this.branch(() => this.callU(cb, [o.rest, DATA, o]))).rest || DATA,
          );
        }
        return r;
      }
      case 'forEach':
        each((e, i) => this.callU(cb, [e, i, o]));
        if (o.rest) this.branch(() => this.callU(cb, [o.rest, DATA, o]));
        return UNDEF;
      case 'filter': {
        if (cb?.t === 'l') return o;
        const r = A([], o.rest);
        each((e, i) => {
          const t = truth(this.callU(cb, [e, i, o]));
          if (t === undefined) r.maybe = true;
          if (t !== false) r.els.push(e);
        });
        if (o.maybe) r.maybe = true;
        if (o.rest) this.branch(() => this.callU(cb, [o.rest, DATA, o]));
        return r;
      }
      case 'find':
      case 'findLast': {
        const may = [];
        let i = 0;
        for (const e of o.els) {
          const t = truth(this.callU(cb, [e, C(i++), o]));
          if (t === true) return may.length ? U(...may, e) : e;
          if (t === undefined) may.push(e);
        }
        if (o.rest) {
          if (truth(this.branch(() => this.callU(cb, [o.rest, DATA, o]))) !== false)
            may.push(o.rest);
        }
        return U(...may.slice(0, 60), may.length ? { t: 'c', v: undefined, soft: true } : UNDEF);
      }
      case 'some':
      case 'every':
      case 'findIndex': {
        let r = each((e, i) => truth(this.callU(cb, [e, i, o])));
        if (o.rest) {
          const q = truth(this.branch(() => this.callU(cb, [o.rest, DATA, o])));
          if (q === false && !r.some((x) => x !== false))
            return key === 'findIndex' ? C(-1) : key === 'some' ? FALSE : DATA;
          return DATA;
        }
        if (key === 'findIndex') {
          const i = r.findIndex((x) => x !== false);
          return i < 0 ? C(-1) : r[i] === true ? C(i) : DATA;
        }
        if (o.maybe && key === 'some' && r.includes(true)) return DATA;
        if (key === 'some') return r.includes(true) ? TRUE : r.includes(undefined) ? DATA : FALSE;
        return r.includes(false) ? FALSE : r.includes(undefined) ? DATA : TRUE;
      }
      case 'reduce': {
        let acc = args[1] ?? o.els[0] ?? DATA;
        o.els.slice(args[1] ? 0 : 1, 400).forEach((e, i) => {
          acc = this.callU(cb, [acc, e, C(i), o]);
        });
        if (o.rest)
          acc = U(
            acc,
            this.branch(() => this.callU(cb, [acc, o.rest, DATA, o])),
          );
        return acc;
      }
      case 'includes':
      case 'has':
      case 'indexOf': {
        const x = args[0] || UNDEF;
        if (
          o.rest &&
          this.argv &&
          o.rest.t === 'd' &&
          o.rest.n === 'argv' &&
          isStr(x) &&
          !o.els.some((e) => this.strictEq(e, x) !== false)
        )
          return key === 'indexOf' ? C(-1) : { t: 'c', v: false, soft: false };
        if (o.rest) return DATA;
        let any = false;
        for (const e of o.els) {
          const q = this.strictEq(e, x);
          if (q === true) return o.maybe ? DATA : key === 'indexOf' ? C(o.els.indexOf(e)) : TRUE;
          if (q === undefined) any = true;
        }
        return any
          ? DATA
          : key === 'indexOf'
            ? C(-1)
            : o.isSet
              ? { t: 'c', v: false, soft: true }
              : FALSE;
      }
      case 'join': {
        if (o.rest || o.els.length > 40) {
          const ps = [];
          const t = taintOf(o);
          if (o.els.length && o.els.length <= 40) {
            o.els.forEach((e, i) => {
              if (i) ps.push(args[0] || C(','));
              ps.push(e);
            });
            if (o.rest) ps.push(args[0] || C(','), derive(o.rest));
            return concat(ps);
          }
          return t || DATA;
        }
        const ps = [];
        o.els.forEach((e, i) => {
          if (i) ps.push(args[0] || C(','));
          ps.push(e);
        });
        return concat(ps);
      }
      case 'concat': {
        const r = A([...o.els], o.rest);
        for (const a of args) {
          if (flat(a).some((x) => x.t === 'a')) {
            const it = this.iter(a);
            pushAll(r, it.els);
            if (it.rest) r.rest = U(r.rest, it.rest);
          } else if (a.t === 'd') r.rest = U(r.rest, a);
          else r.els.push(a);
        }
        return r;
      }
      case 'slice': {
        if (o.rest && args.length === 1 && args[0].t === 'c' && args[0].v >= 0)
          return A(o.els.slice(args[0].v), o.rest);
        if (o.rest || args.some((a) => a.t !== 'c'))
          return args.length ? A([], U(...o.els.slice(0, 60), o.rest)) : A([...o.els], o.rest);
        return A(o.els.slice(args[0]?.v, args[1]?.v));
      }
      case 'splice':
        return A([...o.els], o.rest);
      case 'sort':
      case 'reverse':
      case 'toSorted':
        if (cb) this.scratch(() => this.callbacks(args));
        return key === 'reverse' && !o.rest ? A([...o.els].reverse()) : o;
      case 'flat': {
        const r = A();
        for (const e of o.els) {
          if (flat(e).some((x) => x.t === 'a')) {
            const it = this.iter(e);
            pushAll(r, it.els);
            if (it.rest) r.rest = U(r.rest, it.rest);
          } else r.els.push(e);
        }
        if (o.rest) r.rest = U(r.rest, this.iter(o.rest).rest || o.rest);
        return r;
      }
      case 'pop':
      case 'shift':
      case 'at':
        if (key === 'at' && args[0]?.t === 'c' && !o.rest) return o.els.at(args[0].v) ?? UNDEF;
        if (key === 'shift' && !o.rest && !this.cond && o.els.length) return o.els.shift();
        if (key === 'pop' && !o.rest && !this.cond && o.els.length) return o.els.pop();
        return U(...o.els.slice(0, 60), o.rest, { t: 'c', v: undefined, soft: true });
      case 'values':
        return o;
      case 'keys':
        return A(
          o.els.map((_, i) => C(i)),
          o.rest ? DATA : null,
        );
      case 'entries':
        return A(
          o.els.map((e, i) => A([C(i), e])),
          o.rest ? A([DATA, o.rest]) : null,
        );
      case 'fill':
        return A(
          o.els.map(() => args[0]),
          o.rest ? args[0] : null,
        );
      case 'delete':
      case 'clear':
        return DATA;
    }
    this.callbacks(args);
    return DATA;
  }
  seeds() {
    // functions that register tools, for entry points whose start-up could not be followed
    const out = [];
    const re = /(?:\.|\b)(setRequestHandler|registerTool|addTool|registerAppTool|tool)\(/g;
    for (const m of this.mods.values()) {
      if (!m.src || !m.ast || !/setRequestHandler\(|registerTool\(|\.tool\(|addTool\(/.test(m.src))
        continue;
      const hits = new Map();
      let x;
      re.lastIndex = 0;
      while ((x = re.exec(m.src))) {
        if (
          x[1] === 'tool' &&
          !/^\s*(["'`]|\w+(\.\w+)*\s*,)/.test(m.src.slice(re.lastIndex, re.lastIndex + 60))
        )
          continue;
        if (/function\s+$|async\s+$/.test(m.src.slice(Math.max(0, x.index - 10), x.index)))
          continue;
        hits.set(x.index, 1);
        if (hits.size > 3000) break;
      }
      const pos = [...hits.keys()];
      for (const n of m.ast.body) {
        const inn = pos.filter((p) => p >= n.start && p < n.end);
        if (!inn.length) continue;
        const d = n.type.startsWith('Export') && n.declaration ? n.declaration : n;
        const t = (a, b) => m.src.slice(a, b);
        const lib = (q) =>
          /_registeredTools|assertRequestHandlerCapability|_createRegisteredTool|missing a method literal/.test(
            q,
          );
        if (d.type === 'FunctionDeclaration' && d.id) {
          if (!lib(t(d.start, d.end))) out.push({ m, name: d.id.name, n: inn.length });
        } else if (d.type === 'ClassDeclaration' && d.id) {
          if (!lib(t(d.start, d.end)))
            out.push({
              m,
              name: d.id.name,
              cls: d.body.body
                .filter(
                  (q) =>
                    q.type === 'MethodDefinition' &&
                    q.kind !== 'constructor' &&
                    inn.some((p) => p >= q.start && p < q.end),
                )
                .map((q) => keyName(q.key, q.computed))
                .filter(Boolean),
              n: inn.length,
            });
        } else if (d.type === 'VariableDeclaration')
          for (const q of d.declarations) {
            const i2 = inn.filter((p) => p >= q.start && p < q.end);
            if (!i2.length || q.id.type !== 'Identifier' || !q.init || lib(t(q.start, q.end)))
              continue;
            if (/Function/.test(q.init.type)) out.push({ m, name: q.id.name, n: i2.length });
            else if (q.init.type === 'ClassExpression')
              out.push({
                m,
                name: q.id.name,
                cls: q.init.body.body
                  .filter(
                    (z) =>
                      z.type === 'MethodDefinition' &&
                      z.kind !== 'constructor' &&
                      i2.some((p) => p >= z.start && p < z.end),
                  )
                  .map((z) => keyName(z.key, z.computed))
                  .filter(Boolean),
                n: i2.length,
              });
          }
      }
    }
    return out.sort((a, b) => b.n - a.n).slice(0, 60);
  }
  runSeeds() {
    const inj = GAP('value passed in by code that was not followed');
    for (const s of this.seeds()) {
      const c = s.m.scope?.vars.get(s.name);
      if (!c) continue;
      const old = this.stmtLimit;
      this.stmtLimit = this.steps + 1200000;
      try {
        this.guard(() => {
          const v = this.cellVal(c);
          if (s.cls) {
            for (const k of flat(v))
              if (k.t === 'k') {
                const o = this.construct(k, [inj, inj, inj, inj], null, null);
                for (const mm of s.cls) {
                  const f = this.get(o, mm);
                  if (f.t === 'f') this.callFn(f, [inj, inj, inj, inj], o);
                }
              }
          } else
            for (const f of flat(v)) if (f.t === 'f') this.callFn(f, [inj, inj, inj, inj], null);
        }, s.m);
      } finally {
        this.stmtLimit = old;
      }
    }
  }
  // ---------- MCP registration
  registration(o, key, args, n, ctx) {
    const isFn = (v) => v && flat(v).some((x) => x.t === 'f' || x.t === 'n');
    let f = null;
    if (o.t === 'o' && !o.url && o.cls !== 'Map') {
      f = this.get(o, key);
      if (f.t === 'f') {
        const t = f.mod.src.slice(f.node.start, f.node.end);
        if (
          !/_registeredTools|_createRegisteredTool|is already registered|assertRequestHandlerCapability|_requestHandlers|assertCanSetRequestHandler|Cannot register tool|super\.setRequestHandler|missing a method literal/.test(
            t,
          )
        )
          return null;
      } else if (f.t !== 'l' && f.t !== 'd' && f.t !== 'c' && f.t !== 'u') return null;
      if (f.t === 'c' && !o.lib && o.cls) return null;
      if (f.t === 'c' && !o.cls && !o.rest) return null;
    } else if (o.t === 'k' || o.t === 'a' || o.t === 'c') return null;
    if (o.t === 'l' && o.root === '%') return null;
    const base = { site: this.site, mod: ctx?.mod, node: n, stack: [...this.stack] };
    if (key === 'setRequestHandler') {
      this.handlers.push({ kind: this.schemaKind(args[0], n, ctx), handler: args[1], ...base });
      return UNDEF;
    }
    if (
      key === 'addTool' ||
      key === 'defineTool' ||
      key === 'addTools' ||
      key === 'registerTools'
    ) {
      const list = key.endsWith('s')
        ? this.iter(args[0] || UNDEF).els
        : args.length >= 2 && args[0]?.t !== 'o'
          ? null
          : [args[0]];
      if (!list) {
        if (isFn(args[args.length - 1])) {
          this.reg(args[0], args[1], args[args.length - 2], args[args.length - 1], base);
          return DATA;
        }
        if (args.length >= 2 && isFn(args[1])) return null;
        return null;
      }
      let hit = false;
      for (const t of list)
        for (const q of flat(t || UNDEF))
          if (q.t === 'o') {
            let h;
            for (const k of ['execute', 'handler', 'run', 'callback', 'cb', 'call']) {
              const g = this.get(q, k);
              if (isFn(g)) {
                h = g;
                q.hk = k;
                break;
              }
            }
            if (!h && isFn(args[1])) h = args[1];
            if (h) {
              const self = q;
              this.reg(
                this.get(q, 'name'),
                this.get(q, 'description'),
                U(
                  ...['parameters', 'inputSchema', 'schema', 'input']
                    .map((k) => this.get(q, k))
                    .filter((x) => x.t !== 'c'),
                ),
                h,
                { ...base, self },
              );
              hit = true;
            }
          }
      return hit ? DATA : null;
    }
    // tool / registerTool / registerAppTool
    if (key === 'tool' && args.length === 1 && args[0]?.t === 'o') return null;
    let a = args;
    const h = a[a.length - 1];
    if (a.length < 2 || !isFn(h)) {
      if (key === 'registerTool' && a.length === 2 && a[0]?.t === 'o' && isFn(a[1])) {
      } else if (a.length >= 3 && h && h.t === 'd' && h.k === 'gap') {
        this.reg(a[0], a[1], null, h, base);
        return DATA;
      } else if (a.length >= 2 && h?.t === 'l' && !['c', 'o'].includes(h.t)) {
        this.reg(a[0], a[1], a[a.length - 2], h, base);
        return DATA;
      } else if (a.length === 3 && h?.t === 'o') {
        for (const k of ['handler', 'createTask'])
          if (isFn(this.get(h, k))) {
            this.reg(a[0], a[1], null, this.get(h, k), base);
            return DATA;
          }
        return null;
      } else return null;
    }
    if (a[0]?.t === 'o') {
      this.reg(
        this.get(a[0], 'name'),
        this.get(a[0], 'description'),
        this.get(a[0], 'inputSchema'),
        h,
        base,
      );
      return DATA;
    }
    let desc = null,
      schema = null;
    if (key === 'registerTool') {
      if (a[1]?.t === 'o') {
        desc = this.get(a[1], 'description');
        schema = U(
          ...['inputSchema', 'parameters', 'schema']
            .map((k) => this.get(a[1], k))
            .filter((x) => x.t !== 'c'),
        );
      } else {
        desc = a[1];
        schema = a[2];
      }
    } else {
      for (const x of a.slice(1, -1)) {
        if (!desc && (isStr(x) || x.t === 's')) desc = x;
        else if (!schema && (x.t === 'o' || x.t === 'l')) schema = x;
      }
    }
    if (a[0] && a[0].t === 'o') return null;
    this.reg(a[0], desc, schema, h, base);
    return DATA;
  }
  reg(name, desc, schema, handler, base) {
    this.regs.push({ name, desc, schema, handler, ...base });
  }
  schemaKind(v, n, ctx) {
    const t = v
      ? flat(v)
          .map((x) => (x.t === 'l' ? x.p : x.t === 'c' ? String(x.v) : ''))
          .join(' ')
      : '';
    const m = /ListTools|tools\/list/.test(t)
      ? 'list'
      : /CallTool|tools\/call/.test(t)
        ? 'call'
        : null;
    if (m) return m;
    if (/RequestSchema|\//.test(t)) return 'other';
    const a = n?.arguments?.[0];
    if (a?.type === 'Identifier') {
      if (/ListTools/.test(a.name)) return 'list';
      if (/CallTool/.test(a.name)) return 'call';
      const s = ctx.mod.src;
      const nm = a.name.replace(/\$/g, '\\$');
      const re = new RegExp('(?<![\\w$.])' + nm + '=', 'g');
      let q;
      while ((q = re.exec(s))) {
        const seg = s.slice(q.index, q.index + 200);
        const k = /["'`]tools\/(list|call)["'`]/.exec(seg.split(/,[\w$]+=/)[0] + seg.slice(0, 130));
        if (k) return k[1];
      }
    }
    if (a?.type === 'MemberExpression') {
      const p = a.property.name || '';
      if (/ListTools/.test(p)) return 'list';
      if (/CallTool/.test(p)) return 'call';
    }
    if (v?.t === 'o' || v?.t === 'l') {
      const s = this.findLit(v, 0);
      if (s) return s;
    }
    return null;
  }
  findLit(v, d) {
    if (!v || d > 6) return null;
    if (v.t === 'l' && v.d) {
      for (const x of [v.d.def, v.d.shape, v.d.args?.[0]])
        if (x && x.t !== 'l') {
          const r = this.findLit(x, d + 1);
          if (r) return r;
        }
      return null;
    }
    if (v.t === 'c') return v.v === 'tools/list' ? 'list' : v.v === 'tools/call' ? 'call' : null;
    if (v.t === 'o')
      for (const [k, x] of v.props) {
        if (x.t === 'live' || x.t === 'acc') continue;
        const r = this.findLit(x, d + 1);
        if (r) return r;
      }
    if (v.t === 'a')
      for (const x of v.els) {
        const r = this.findLit(x, d + 1);
        if (r) return r;
      }
    return null;
  }
}
export const GAP_SILENT = REPORTED;
const REGNAMES = new Set([
  'tool',
  'registerTool',
  'addTool',
  'addTools',
  'defineTool',
  'setRequestHandler',
  'registerTools',
  'registerAppTool',
]);
const SAFE = new Set(
  'split replace replaceAll includes push toLowerCase toUpperCase some every startsWith endsWith join slice trim trimEnd trimStart map filter find findIndex forEach concat indexOf lastIndexOf toString sort flatMap flat charAt charCodeAt padStart padEnd match matchAll test reverse substring substr reduce keys entries values toISOString getTime toFixed localeCompare at pop shift unshift splice normalize'.split(
    ' ',
  ),
);
const UNSET = { t: 'd', k: 'gap', n: null, w: 'a value never seen set' };
const EVENTY = new Set([
  'on',
  'once',
  'emit',
  'off',
  'removeListener',
  'removeAllListeners',
  'addEventListener',
  'end',
  'unref',
  'ref',
  'close',
  'setMaxListeners',
]);
Interp.prototype.envRead = function (k) {
  (this.envs ??= new Set()).add(k);
  this.effect('env_read', k);
};
