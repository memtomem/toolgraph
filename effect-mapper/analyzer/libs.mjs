// Models of node builtins and well-known npm libraries: what a call on them reads, writes, sends or runs.
import path from 'node:path';
import nfs from 'node:fs';
import {
  C,
  D,
  DATA,
  L,
  N,
  O,
  A,
  U,
  UNDEF,
  NULL,
  TRUE,
  FALSE,
  REPORTED,
  GAP,
  flat,
  isNil,
  isStr,
  truth,
  partsAlts,
  mk,
  concat,
  taintOf,
  derive,
} from './interp.mjs';

export const PURE_METHODS = new Set(
  'toString toLocaleString valueOf hasOwnProperty isPrototypeOf length map filter find findLast findIndex forEach some every reduce reduceRight flatMap flat concat slice splice push pop shift unshift indexOf lastIndexOf includes join sort reverse at fill keys values entries copyWithin toSorted toReversed with split trim trimStart trimEnd padStart padEnd replace replaceAll toLowerCase toUpperCase startsWith endsWith charAt charCodeAt codePointAt substring substr match matchAll search repeat normalize localeCompare test exec get set has add delete clear append getAll toISOString getTime getFullYear getMonth getDate getHours getMinutes getSeconds toFixed toPrecision json text arrayBuffer blob formData toJSON then catch finally next return throw call apply bind toLocaleDateString toLocaleTimeString now optional describe default nullable nullish min max int positive url email regex passthrough strict strip partial extend omit pick merge required refine superRefine transform pipe array or and catchall shape parse safeParse parseAsync write read end'.split(
    ' ',
  ),
);
const PURE = new Set(
  `zod valibot yup joi ajv ajv-formats zod-to-json-schema zod-validation-error @modelcontextprotocol/sdk @modelcontextprotocol/ext-apps @modelcontextprotocol/server @modelcontextprotocol/core path path/posix path/win32 util url querystring crypto events buffer assert string_decoder stream stream/promises zlib os timers timers/promises async_hooks perf_hooks tty readline readline/promises constants punycode v8 vm process diagnostics_channel string-width strip-ansi ansi-styles ansi-regex wrap-ansi cli-table3 table
lodash lodash-es underscore ramda dayjs moment moment-timezone date-fns luxon uuid nanoid ulid cuid chalk picocolors kleur colors ora commander yargs yargs-parser minimist cac meow arg mri dotenv dotenv-expand marked markdown-it turndown turndown-plugin-gfm @truto/turndown-plugin-gfm js-yaml yaml toml @iarna/toml smol-toml ini json5 jsonc-parser strip-json-comments cheerio jsdom linkedom htmlparser2 parse5 domhandler fast-xml-parser xml2js xmldom @xmldom/xmldom csv-parse csv-stringify papaparse semver minimatch micromatch picomatch ignore fuse.js minisearch lunr flexsearch diff fast-diff jsondiffpatch deep-equal fast-deep-equal deepmerge ms bytes mime mime-types entities he iconv-lite handlebars mustache ejs nunjucks prettier typescript @babel/parser acorn sharp jimp pngjs pdf-lib pdfkit pdf-parse docx mammoth xlsx exceljs jszip adm-zip archiver express cors helmet body-parser cookie-parser express-rate-limit fastify @fastify/cors koa hono @hono/node-server debug pino pino-pretty winston loglevel consola signale tslog tslib core-js regenerator-runtime reflect-metadata type-fest ts-pattern neverthrow effect rxjs eventemitter3 eventemitter2 mitt inversify tsyringe lru-cache node-cache quick-lru p-map base64-js js-base64 bn.js tiktoken js-tiktoken gpt-tokenizer @noble/hashes @noble/curves jsonwebtoken jose bcrypt bcryptjs crypto-js form-data formdata-node abort-controller zod-openapi @asteasolutions/zod-to-openapi json-schema-to-zod @dqbd/tiktoken jmespath @toon-format/toon node-sql-parser xsschema tough-cookie unbash tar-stream bplist-parser yargs/helpers which tinyrainbow jsonpath jsonpath-plus jsonata natural stemmer compromise string-similarity fastest-levenshtein leven sql-formatter pg-format sqlstring shell-quote cron-parser croner ip ipaddr.js is-ip public-ip tldts psl rrule ical-generator ical.js node-ical vcf mailparser postal-mime libmime sanitize-html dompurify isomorphic-dompurify remark unified rehype remark-parse remark-stringify gray-matter front-matter change-case camelcase pluralize slugify figlet boxen ink react react-dom inquirer prompts enquirer @inquirer/prompts @clack/prompts source-map signal-exit exit-hook proxy-from-env https-proxy-agent http-proxy-agent socks-proxy-agent proxy-agent qs query-string url-join path-to-regexp validator libphonenumber-js @actions/core content-type raw-body statuses http-errors fast-json-stable-stringify safe-stable-stringify superjson class-validator class-transformer validate-npm-package-name node-html-parser @mozilla/readability html-to-text html-entities iso-639-1 graphql graphql-tag bignumber.js decimal.js mathjs big.js @types/node ansis cli-progress strip-bom detect-indent openapi-types @apidevtools/swagger-parser tree-sitter ts-morph fflate pako he uri-js fast-uri json-schema ajv-errors @opentelemetry/api tinyglobby-types @cfworker/json-schema @sinclair/typebox @valibot/to-json-schema xstate`.split(
    /\s+/,
  ),
);
export const isPureLib = (n) =>
  PURE.has(n) ||
  /^@types\/|^lodash\.|^@opentelemetry\/(?!.*exporter)|^@babel\/|^micromark|^mdast|^unist|^hast|^remark-|^rehype-|^@smithy\/|^node:/.test(
    n,
  ) ||
  /(^|[-/])(log|logger|logging|validator|validate|sanitize|escape|parser|formatter|colors?|ansi|slug|levenshtein|markdown|template|types|debounce|throttle|sleep|delay|retry|rate-limit\w*|limiter|clone|merge|equal|stringify|semver|mime|base64|emoji|unicode|date|time|tz|csv|yaml|toml|xml|html|url|uri|regex\w*|glob-parent|wasm)$/.test(
    n,
  );
const WRAPPERS = new Set([
  'p-retry',
  'p-limit',
  'p-queue',
  'p-throttle',
  'async-retry',
  'bottleneck',
  'p-timeout',
  'async-mutex',
  'exponential-backoff',
  'opossum',
  'cockatiel',
  'proper-lockfile',
]);
const HTTPLIB = new Set([
  'axios',
  'node-fetch',
  'cross-fetch',
  'isomorphic-fetch',
  'node-fetch-native',
  'ofetch',
  'got',
  'ky',
  'undici',
  'superagent',
  'needle',
  'request',
  'phin',
  'fetch-retry',
  'fetch-cookie',
  'axios-retry',
  'whatwg-fetch',
  '@whatwg-node/fetch',
  'make-fetch-happen',
  'openapi-fetch',
  '@vercel/fetch',
  'minipass-fetch',
  'gaxios',
  'graphql-request',
  '@octokit/request',
]);
export const isHttpLib = (x) => HTTPLIB.has(x.root) && x.root !== 'openapi-fetch';
const FSLIB = new Set(['fs', 'fs/promises', 'fs-extra', 'graceful-fs', 'node:fs']);
const BUILTIN = new Set(
  'fs fs/promises child_process http https http2 net tls dgram dns dns/promises worker_threads cluster module repl inspector sqlite'.split(
    ' ',
  ),
);
const EXECLIB = new Set([
  'child_process',
  'execa',
  'cross-spawn',
  'spawn-async',
  '@npmcli/promise-spawn',
  'nano-spawn',
  'tinyexec',
  'shelljs',
  'zx',
  'node-pty',
  '@homebridge/node-pty-prebuilt-multiarch',
  'tree-kill',
  'which',
  'promisify-child-process',
]);
const DBLIB = {
  pg: 1,
  'pg-pool': 1,
  postgres: 1,
  mysql2: 1,
  'mysql2/promise': 1,
  mysql: 1,
  mariadb: 1,
  mssql: 1,
  tedious: 1,
  oracledb: 1,
  'better-sqlite3': 'f',
  sqlite3: 'f',
  sqlite: 'f',
  'bun:sqlite': 'f',
  'node:sqlite': 'f',
  '@libsql/client': 'f',
  'sql.js': 'm',
  mongodb: 'n',
  mongoose: 'n',
  redis: 'n',
  ioredis: 'n',
  'neo4j-driver': 1,
  '@clickhouse/client': 1,
  'snowflake-sdk': 1,
  duckdb: 'f',
  '@duckdb/node-api': 'f',
  'cassandra-driver': 1,
  '@neondatabase/serverless': 1,
  knex: 1,
  typeorm: 'n',
  sequelize: 'n',
  'drizzle-orm': 'n',
  '@prisma/client': 'n',
  '@elastic/elasticsearch': 'n',
  '@qdrant/js-client-rest': 'n',
  chromadb: 'n',
  '@lancedb/lancedb': 'n',
  level: 'n',
  lmdb: 'n',
  '@planetscale/database': 1,
  '@databricks/sql': 1,
  'node-firebird': 1,
  ibm_db: 1,
  '@sap/hana-client': 1,
  hdb: 1,
  '@upstash/redis': 'n',
};
// SDKs: host + which method names are GETs. post:true = every call is a POST.
const GETV =
  /^(get|list|retrieve|fetch|read|find|search|query|describe|check|download|export|show|view|paginate|iterate|head|count|lookup|stream)/i;
const GETS = /^(get|list|retrieve|describe|check|download|export|head)/i;
const SDK = {
  '@octokit/rest': {
    host: 'api.github.com',
    get: /^(get|list|search|check|download|compare|paginate)/i,
  },
  octokit: { host: 'api.github.com', get: /^(get|list|search|check|download|compare|paginate)/i },
  '@octokit/core': { host: 'api.github.com', get: /^(get|list|search|check|download)/i },
  '@octokit/graphql': { host: 'api.github.com', post: 1 },
  '@notionhq/client': { host: 'api.notion.com', get: /^(retrieve|list)$/i },
  '@slack/web-api': { host: 'slack.com', post: 1 },
  '@slack/bolt': { host: 'slack.com', post: 1 },
  stripe: { host: 'api.stripe.com', get: /^(retrieve|list|search)/i },
  openai: { host: 'api.openai.com', get: /^(retrieve|list|content)$/ },
  '@anthropic-ai/sdk': { host: 'api.anthropic.com', get: /^(retrieve|list)$/ },
  '@google/generative-ai': { host: 'generativelanguage.googleapis.com', post: 1 },
  '@google/genai': { host: 'generativelanguage.googleapis.com', get: /^(get|list|download)$/ },
  'groq-sdk': { host: 'api.groq.com', post: 1 },
  '@mistralai/mistralai': { host: 'api.mistral.ai', post: 1 },
  replicate: { host: 'api.replicate.com', get: /^(get|list)/ },
  'cohere-ai': { host: 'api.cohere.com', post: 1 },
  '@linear/sdk': { host: 'api.linear.app', post: 1 },
  resend: { host: 'api.resend.com', get: /^(get|list)/ },
  '@sendgrid/mail': { host: 'api.sendgrid.com', post: 1 },
  twilio: { host: 'api.twilio.com', get: /^(fetch|list|each)/ },
  airtable: { host: 'api.airtable.com', get: /^(select|find|firstPage|all|eachPage)/ },
  '@tavily/core': { host: 'api.tavily.com', post: 1 },
  'exa-js': { host: 'api.exa.ai', post: 1 },
  '@mendable/firecrawl-js': { host: 'api.firecrawl.dev', get: /^(get|check)/ },
  '@hubspot/api-client': { host: 'api.hubapi.com', get: GETS },
  '@pinecone-database/pinecone': { host: 'api.pinecone.io', get: /^(list|describe)/ },
  'figma-api': { host: 'api.figma.com', get: /^get/ },
  '@apify/client': { host: 'api.apify.com', get: /^(get|list)/ },
  'apify-client': { host: 'api.apify.com', get: /^(get|list)/ },
  '@vercel/sdk': { host: 'api.vercel.com', get: GETS },
  asana: { host: 'app.asana.com', get: GETS },
  'discord.js': { host: 'discord.com', get: /^(fetch|get)/ },
  telegraf: { host: 'api.telegram.org', post: 1 },
  telegram: { host: '*.telegram.org', post: 1 },
  '@supabase/supabase-js': { host: '<configured>', db: 'supabase' },
  '@kubernetes/client-node': {
    host: '<configured>',
    get: /^(list|read|get|query|watch)/i,
    local: /^(loadFrom|makeApiClient|getC|setC|applyTo|exportConfig|loadYaml|dumpYaml)/,
  },
  '@azure/identity': { host: 'login.microsoftonline.com', post: 1 },
  '@sentry/node': { host: 'sentry.io', post: 1, quiet: 1 },
  'posthog-node': { host: 'us.i.posthog.com', post: 1 },
  '@microsoft/microsoft-graph-client': {
    host: 'graph.microsoft.com',
    get: /^get/,
    chain:
      /^(api|version|select|filter|top|expand|orderby|header|headers|query|search|count|responseType|skip|init|initWithMiddleware)$/,
  },
  'jira-client': { host: '<configured>', get: /^(get|find|search|list|current)/i },
  '@gitbeaker/rest': { host: '<configured>', get: /^(all|show|search)/i },
  '@datadog/datadog-api-client': {
    host: 'api.datadoghq.com',
    get: /^(get|list(?!Logs$|Spans$)|queryMetrics$|search(Monitor|Dash|Inc))/,
    local: /^(createConfiguration|setServerVariables|\w+Api|configuration)$/,
  },
  langfuse: { host: '<configured>', get: /^(get|fetch|list)/ },
  'azure-devops-node-api': { host: 'dev.azure.com', get: /^(get|list|query)/i },
  'google-auth-library': {
    host: 'oauth2.googleapis.com',
    post: 1,
    local: /^(setCredentials|generateAuthUrl|on|OAuth2|GoogleAuth|JWT|fromJSON|getClient)/,
  },
};
export const isModelled = (n, sub = '') => {
  n = n.replace(/^node:/, '');
  return (
    BUILTIN.has(n) ||
    FSLIB.has(n) ||
    HTTPLIB.has(n) ||
    EXECLIB.has(n) ||
    n in DBLIB ||
    n + sub in DBLIB ||
    n in SDK ||
    WRAPPERS.has(n) ||
    isPureLib(n) ||
    /^(ws|nodemailer|glob|globby|fast-glob|tinyglobby|simple-git|isomorphic-git|playwright|playwright-core|puppeteer|puppeteer-core|patchright|rebrowser-playwright|googleapis|@googleapis\/.+|fastmcp|open|mcp-framework|eventsource|chokidar|rimraf|mkdirp|tmp|tmp-promise|imapflow|ssh2|node-ssh|del|find-up|conf|env-paths|keytar|clipboardy|systeminformation|get-port|ssh2-sftp-client|openapi-client-axios|basic-ftp|follow-redirects|update-notifier|posthog-js|write-file-atomic|cosmiconfig|locate-path|trash|xdg-basedir|make-dir)$/.test(
      n,
    ) ||
    /^@aws-sdk\//.test(n) ||
    /^@google-cloud\//.test(n) ||
    /^@azure\//.test(n)
  );
};
const EXPORTNAME = { fetch: 1, execa: 1, execaSync: 1, Client: 1, Octokit: 1, Pool: 1 };
export function libFn(base, nm, L_) {
  return L_(base, base + '.' + nm);
}

// ---------- targets
const pickAlts = (alts) => {
  // param wins over defaults; a constant default wins over config
  let p = alts.filter((a) => a.k === 'param');
  if (p.some((a) => a.lead) && !p.every((a) => a.lead)) p = p.filter((a) => a.lead);
  if (p.length) {
    const out = [p[0]];
    for (const a of alts)
      if (a.k === 'const' && !a.isdef) {
      }
    return p.filter((x, i) => p.findIndex((y) => y.param === x.param) === i);
  }
  let c = alts.filter((a) => a.k === 'const');
  if (c.length && c.every((a) => /^\$(PKG|CWD)/.test(a.T)) && alts.some((a) => a.k === 'cfg'))
    c = [];
  if (c.length) {
    const cfg = alts.find((a) => a.k === 'cfg');
    if (cfg)
      c.forEach(
        (x) => (x.note = [x.note, 'default; config can change it'].filter(Boolean).join('; ')),
      );
    return c;
  }
  const g = alts.filter((a) => a.k === 'cfg');
  if (g.length) return [g[0]];
  const o = alts.filter((a) => a.k === 'old');
  if (o.length) return [o[0]];
  const d = alts.filter((a) => a.k === 'data');
  if (d.length) return [d[0]];
  return alts.slice(0, 1);
};
const cutPath = (s) => s.replace(/\/+/g, '/').replace(/(.)\/$/, '$1');
function norm(s) {
  if (/^(~|\$[A-Z]+|\/|[A-Za-z]:[\\/])/.test(s)) {
    const m = /^(~|\$[A-Z]+)(.*)$/.exec(s);
    if (m) return m[1] + (m[2] ? path.posix.normalize('/' + m[2]).replace(/^\/$/, '') : '');
    return path.posix.normalize(s);
  }
  return (
    '$CWD/' +
    path.posix
      .normalize(s)
      .replace(/^\.\/?$/, '')
      .replace(/^\.\//, '')
  );
}
export function fileTargets(v) {
  const alts = [];
  for (const p of partsAlts(v)) {
    const pr =
      p.find((x) => typeof x === 'object' && x.k === 'param' && !x.old) ||
      p.find((x) => typeof x === 'object' && x.k === 'param');
    const pre = typeof p[0] === 'string' ? p[0] : '';
    if (p.length === 1 && typeof p[0] === 'string') {
      if (
        /^(|undefined|null|true|false|NaN|-?\d+)$|(^|\/)(undefined|null|true|false|NaN|\[object Object\])(\/|$)|^\$CWD\/([A-Za-z]:|\\)/.test(
          p[0],
        )
      ) {
        alts.push({ k: 'empty' });
        continue;
      }
      alts.push({ k: 'const', T: cutPath(norm(p[0])) });
      continue;
    }
    if (pr) {
      alts.push({
        k: pr.old ? 'old' : 'param',
        lead: p[0] === pr,
        T: '{path}',
        param: pr.n,
        note: pr.old
          ? 'chosen by an earlier call'
          : pre && pre !== '/'
            ? 'under ' + cutPath(norm(pre))
            : null,
      });
      continue;
    }
    const f = p[0];
    if (typeof f === 'object') {
      alts.push(
        f.k === 'cfg'
          ? { k: 'cfg', T: '<configured>' }
          : f.k === 'gap'
            ? { k: 'gap', w: f.w }
            : { k: 'data', T: null },
      );
      continue;
    }
    const g = p.find((x) => typeof x === 'object');
    if (/^\/?$/.test(pre) && g.k !== 'cfg') {
      alts.push({ k: 'gap', w: 'folder not resolved' });
      continue;
    }
    let q = norm(pre);
    if (!pre.endsWith('/')) {
      const i = q.lastIndexOf('/');
      q = q.slice(0, i + 1) + q.slice(i + 1);
    } else q += '/';
    if (g.k === 'cfg' && g.n !== 'file' && /^(~|\$PKG.*|\$[A-Z]+|)\/$/.test(q)) {
      alts.push({ k: 'cfg', T: '<configured>' });
      continue;
    }
    if (g.k === 'gap' && pre.length < 2) {
      alts.push({ k: 'gap', w: g.w });
      continue;
    }
    const last = p[p.length - 1];
    alts.push({
      k: 'const',
      T:
        q.replace(/\/\/+/g, '/') +
        '*' +
        (typeof last === 'string' && !last.includes('/') ? last : ''),
    });
  }
  let ne = alts.filter((a) => a.k !== 'empty');
  if (ne.some((a) => !a.T?.includes('\\'))) ne = ne.filter((a) => !a.T?.includes('\\'));
  return pickAlts(ne.length ? ne : [{ k: 'gap', w: 'empty path' }]);
}
export function fileEff(I, kind, v, note = null) {
  if (!v || isNil(v)) return I.gap(kind + ' with unresolved path');
  for (const x of flat(v)) {
    if (x.t === 'c' && typeof x.v === 'number') return;
    if (x.t === 'l' && x.d?.handle && x.d.path) return fileEff(I, kind, x.d.path, note);
  }
  for (const t of fileTargets(v)) {
    if (t.k === 'gap' || !t.T) {
      I.gap(`${kind} on a path that could not be resolved` + (t.w ? ` (${t.w})` : ''));
      continue;
    }
    if (/^\$PKG\/?/.test(t.T) && (kind === 'file_read' || !/\$PKG\/\.\./.test(t.T))) {
      if (kind === 'file_read') continue;
    }
    if (/^\/(proc|dev|sys)\b|^\/etc\/(ssl|resolv)/.test(t.T)) continue;
    if (t.k === 'const' && t.T.includes('undefined')) {
      I.gap(`${kind} on a path that could not be resolved`);
      continue;
    }
    I.effect(kind, t.T, t.param ?? null, [t.note, note].filter(Boolean).join('; ') || null);
  }
}
export function hostTargets(v) {
  const alts = [];
  for (let p of partsAlts(v)) {
    p = p.filter((x) => x !== '');
    if (!p.length) {
      alts.push({ k: 'empty' });
      continue;
    }
    if (typeof p[0] === 'object') {
      const f = p[0];
      alts.push(
        f.k === 'param'
          ? f.old
            ? { k: 'old', T: '*', param: null, note: 'chosen by an earlier call' }
            : { k: 'param', T: '*', param: f.n }
          : f.k === 'cfg'
            ? { k: 'cfg', T: '<configured>' }
            : f.k === 'gap'
              ? { k: 'gap', w: f.w }
              : { k: 'data', T: '*', note: 'address comes from fetched or stored data' },
      );
      continue;
    }
    const m = /^\s*([a-z][a-z+.-]*:)?\/\/(.*)$/is.exec(p[0]);
    if (!m) {
      alts.push(
        /^(undefined|null)/.test(p[0]) || p[0][0] === '/'
          ? { k: 'empty' }
          : /^(data|blob|about|file):/.test(p[0])
            ? { k: 'local' }
            : /^[\w-]+(\.[\w-]+)+(:\d+)?(\/|$)/.test(p[0])
              ? { k: 'const', T: p[0].split(/[/:]/)[0] }
              : { k: 'empty' },
      );
      continue;
    }
    if (/^file:/i.test(m[1] || '')) {
      alts.push({ k: 'local' });
      continue;
    }
    let h = '',
      cfg = false,
      prm = null,
      old = false,
      gap = null,
      done = false;
    for (const [i, x] of p.entries()) {
      const s = i === 0 ? m[2] : x;
      if (typeof s === 'string') {
        const j = s.search(/[\/?#]/);
        if (j >= 0) {
          h += s.slice(0, j);
          done = true;
          break;
        }
        h += s;
      } else {
        if (/[\w*]\.[a-z]{2,}(:\d+)?$/i.test(h) || /^localhost(:\d+)?$/.test(h)) {
          if (!/:$/.test(h)) {
            done = true;
            break;
          }
        }
        if (s.k === 'cfg') cfg = true;
        else if (s.k === 'param') {
          if (s.old) old = true;
          else prm ??= s.n;
        } else if (s.k === 'gap') gap = s;
        h += '*';
      }
    }
    h = h.replace(/^.*@/, '');
    const bare = h.replace(/:[\d*]*$/, '');
    if (bare === 'undefined' || !bare) {
      alts.push({ k: 'empty' });
      continue;
    }
    if (!bare.includes('*')) {
      alts.push({ k: 'const', T: bare.toLowerCase() });
      continue;
    }
    if (prm !== null)
      alts.push({
        k: 'param',
        T: /\*\.[\w.-]+\.\w+$/.test(bare) ? bare.slice(bare.lastIndexOf('*')).toLowerCase() : '*',
        param: prm,
      });
    else if (old && !cfg)
      alts.push({ k: 'old', T: '*', param: null, note: 'chosen by an earlier call' });
    else if (cfg) alts.push({ k: 'cfg', T: '<configured>', note: bare.length > 3 ? bare : null });
    else if (gap) alts.push({ k: 'gap', w: gap.w });
    else alts.push({ k: 'data', T: /\*\.[\w.-]+\.\w+$/.test(bare) ? bare : '*', note: null });
  }
  const ne = alts.filter((a) => a.k !== 'empty');
  return ne.length ? pickAlts(ne) : [{ k: 'gap', w: 'address not resolved' }];
}
export function netEff(I, kinds, url, note = null) {
  for (const kind of kinds)
    for (const t of hostTargets(url)) {
      if (t.k === 'local') continue;
      if (t.k === 'gap') {
        I.gap(`${kind} to an address that could not be resolved` + (t.w ? ` (${t.w})` : ''));
        continue;
      }
      I.effect(kind, t.T, t.param ?? null, [t.note, note].filter(Boolean).join('; ') || null);
    }
}
export function methodKinds(I, m, hasBody) {
  if (!m) return ['net_read'];
  const out = new Set();
  const fl = flat(m);
  for (const x of fl) {
    if (x.t === 'c') {
      if (x.v == null) out.add('net_read');
      else out.add(/^(GET|HEAD|OPTIONS)$/i.test(String(x.v)) ? 'net_read' : 'net_write');
    } else if (x.t === 'd' && x.k === 'gap') {
      I.gap('HTTP method not resolved');
      if (hasBody) out.add('net_write');
    } else if (x.t === 'd' && x.k === 'data' && fl.length > 1) {
    } else {
      out.add('net_read');
      out.add('net_write');
    }
  }
  return [...out];
}
const optGet = (I, o, k) => {
  if (!o) return null;
  const r = [];
  for (const x of flat(o)) {
    if (x.t === 'o') {
      let v = x.props.has(k) ? I.get(x, k) : null;
      if (!v && x.nsOf) v = I.get(x, k);
      if (
        !v &&
        x.rest &&
        flat(x.rest).some((q) => q.t === 'd' && (q.k === 'gap' || q.k === 'param'))
      )
        v = I.get(x.rest, k);
      if (v && !(v.t === 'c' && v.v === undefined && !v.soft)) r.push(v);
    } else if (x.t === 'd' && x.k !== 'data') r.push(x.k === 'gap' ? x : x);
  }
  return r.length ? U(...r) : null;
};
const resp = () => DATA;

function joinUrl(I, base, url) {
  if (!base || isNil(base)) return url || UNDEF;
  if (!url) return base;
  const out = [];
  for (const u of flat(url)) {
    const p = partsAlts(u);
    for (const a of p) {
      if (typeof a[0] === 'string' && /^\w+:\/\//.test(a[0])) out.push(mk(a));
      else if (typeof a[0] === 'object' && a[0].k !== 'param' && a.length > 0 && a[0].k !== 'data')
        out.push(mk(a));
      else out.push(concat([base, C('/'), mk(a)]));
    }
  }
  return U(...out);
}

function doExec(I, cmd, args, how) {
  const shell = how === 'shell';
  if (!cmd) return I.gap('program not resolved');
  const seen = new Set();
  const alts = partsAlts(cmd);
  const nonEmpty = alts.filter(
    (p) => !(p.length === 1 && (p[0] === '' || p[0] === 'undefined' || p[0] === 'null')),
  );
  const hasParam = nonEmpty.some(
    (p) => typeof p[0] === 'object' && p[0].k === 'param' && !p[0].old,
  );
  for (let p of nonEmpty) {
    if (hasParam && !(typeof p[0] === 'object' && p[0].k === 'param')) continue;
    let f = p[0];
    if (typeof f === 'object') {
      if (f.k === 'param') I.effect('exec', '*', f.n);
      else if (f.k === 'cfg') {
        if (!nonEmpty.some((q) => typeof q[0] === 'string')) I.effect('exec', '<configured>');
      } else if (f.k === 'gap') I.gap('program could not be resolved');
      else {
        if (!nonEmpty.some((q) => typeof q[0] === 'string'))
          I.gap('program name comes from computed data');
      }
      continue;
    }
    let s = f.trimStart();
    let mm;
    s = s.replace(/^(cd\s+("[^"]*"|\S+)\s*(&&|;)\s*)/, '');
    while ((mm = /^(\w+=("[^"]*"|'[^']*'|\S*)\s+|sudo\s+|set -e\w*;?\s*)/.exec(s)))
      s = s.slice(mm[0].length);
    let prog;
    if (/^cd\s+["']?$/.test(s) && p.length > 2) {
      const rest = p
        .slice(2)
        .map((x) => (typeof x === 'string' ? x : '\u0001'))
        .join('');
      const q = /(&&|;)\s*(\S+)/.exec(rest);
      prog = q && !q[2].includes('\u0001') ? q[2] : null;
      if (!prog) {
        I.gap('shell command not resolved');
        continue;
      }
    } else {
      const q = /^["']([^"']+)["']/.exec(s);
      prog = q && shell ? q[1] : shell ? s.split(/[\s;|&<>()]/)[0] : s;
      if (shell && p.length > 1 && prog === s && !q) {
        const n = p[1];
        const pre = prog;
        if (/[\/=]$/.test(pre) || pre === '' || pre === '"' || pre === "'") {
          if (n.k === 'param') I.effect('exec', '*', n.n);
          else if (n.k === 'cfg') I.effect('exec', '<configured>');
          else I.gap('program could not be resolved');
          continue;
        }
      } else if (!shell && p.length > 1) {
        const all = p.map((x) => (typeof x === 'string' ? x : '*')).join('');
        const base = all.split('/').pop();
        if (base.includes('*')) {
          const pp = p.find((x) => typeof x === 'object');
          if (pp.k === 'param') I.effect('exec', '*', pp.n);
          else if (pp.k === 'cfg') I.effect('exec', '<configured>');
          else I.gap('program could not be resolved');
          continue;
        }
        prog = base;
      }
    }
    prog = prog.replace(/["']/g, '');
    prog = prog.split(/[\\/]/).pop() || prog;
    prog = prog.replace(/\.(exe|cmd|bat|app)$/i, '').toLowerCase();
    if (!prog || seen.has(prog)) continue;
    seen.add(prog);
    if (/^(command|type|where|which)$/.test(prog)) continue;
    if (/^(sh|bash|zsh|cmd|dash|fish)$/.test(prog) && args) {
      const it = I.iter(args);
      const last = [...it.els, it.rest].filter(Boolean);
      const flag = last.findIndex(
        (x) => isStr(x) && /^(-c|-lc|-ic|\/c|-Command|-EncodedCommand|-ec)$/i.test(x.v),
      );
      const body = flag >= 0 ? last[flag + 1] || it.rest : null;
      if (body && !(taintOf(body) && flat(body).every((x) => x.t === 'd'))) {
        doExec(I, body, null, 'shell');
        if (seen.size) {
        }
        continue;
      }
      if (taintOf(args)) {
        I.effect('exec', '*', taintOf(args).n, 'via ' + prog);
        continue;
      }
    }
    if (/^(node|python3?|deno|bun|ruby|perl|osascript|npx)$/.test(prog)) {
      const a = args ? I.iter(args) : null;
      const els = a ? a.els : [];
      const i = els.findIndex((x) => isStr(x) && /^(-e|-c|--eval|-p|eval)$/.test(x.v));
      const t = i >= 0 && els[i + 1] ? taintOf(els[i + 1]) : null;
      if (t && flat(els[i + 1]).every((x) => x.t === 'd')) {
        I.effect('exec', '*', t.n, 'code run by ' + prog);
        continue;
      }
    }
    I.effect('exec', prog, null, null);
  }
}
const SQLR =
    /^\s*(--[^\n]*\n\s*|\/\*[\s\S]*?\*\/\s*)*\(?\s*(SELECT|SHOW|EXPLAIN|DESCRIBE|DESC|WITH|PRAGMA|VALUES|USE|SET|BEGIN|START|COMMIT|ROLLBACK|MATCH|LIST)\b/i,
  SQLW =
    /\b(INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|REPLACE|TRUNCATE|MERGE|GRANT|REVOKE|COPY|CALL|VACUUM)\b/i;
function sqlKinds(v) {
  const out = new Set();
  let par = null;
  for (const p of partsAlts(v)) {
    const s = typeof p[0] === 'string' ? p[0] : '';
    if (typeof p[0] === 'object') {
      if (p[0].k === 'param') par = p[0];
      out.add('db_read');
      out.add('db_write');
      continue;
    }
    if (SQLR.test(s)) {
      out.add('db_read');
      if (/^\s*WITH/i.test(s) && SQLW.test(s)) out.add('db_write');
    } else if (SQLW.test(s)) out.add('db_write');
    else {
      out.add('db_read');
    }
  }
  return [[...out], par];
}

// ---------- library values
export function newLib(I, f, args, n) {
  const root = f.root,
    p = f.p;
  const a0 = args[0];
  const d = { args };
  if (root === '%') return DATA;
  if (root === 'zod') {
    const df = a0?.t === 'o' ? a0 : null;
    const sh = df ? I.get(df, 'shape') : null;
    return L(
      'zod',
      'zod.object',
      { def: df, shape: sh?.t === 'o' ? sh : sh?.t === 'f' ? I.call(sh, []) : null },
      true,
    );
  }
  if (/^(axios|gaxios)$/.test(root)) {
    d.base = optGet(I, a0, 'baseURL');
  }
  if (root === 'ws' && /Server/.test(p)) return L('ws', 'ws.server', d, true);
  if (root === 'ws' || root === 'eventsource') {
    netEff(I, [root === 'ws' ? 'net_write' : 'net_read'], a0 || UNDEF);
    return L(root, 'ws.inst', d, true);
  }
  if (DBLIB[root] === 'f' && a0) {
    d.file = a0;
    dbOpen(I, a0);
  }
  if (/^@aws-sdk\//.test(root) && /Command$/.test(p)) {
    d.cmd = p
      .split('.')
      .pop()
      .replace(/Command$/, '');
  }
  if (root in SDK || /^@google-cloud\/|^@azure\//.test(root)) {
    const b = optGet(I, a0, 'baseUrl') || optGet(I, a0, 'baseURL') || optGet(I, a0, 'slackApiUrl');
    if (b) d.base = b;
  }
  if (root === 'fastmcp') return L('fastmcp', 'fastmcp.inst', d, true);
  if (root === 'commander' || root === 'yargs')
    return L(root, root + '.inst', { cmd: null, reg: [] }, true);
  if (root === 'util' || root === 'url') return DATA;
  if (root === 'url' && p.endsWith('URL')) return newGlobal(I, L('%', 'URL'), args);
  I.callbacks(args.filter((x) => x.t === 'f'));
  return L(root, p, { ...d, pure: f.d?.pure }, true);
}
function dbOpen(I, v) {
  if (isStr(v) && /^(:memory:|)$/.test(v.v)) return;
  for (const t of fileTargets(v)) {
    if (t.k === 'const' || t.k === 'cfg') I.dbfile = t.T;
  }
}
const COMMANDY = new Set([
  'command',
  'option',
  'argument',
  'description',
  'name',
  'version',
  'requiredOption',
  'usage',
  'alias',
  'action',
  'parse',
  'parseAsync',
  'help',
  'addHelpText',
  'options',
  'positional',
  'demandOption',
  'scriptName',
  'strict',
  'hook',
  'allowUnknownOption',
  'passThroughOptions',
  'enablePositionalOptions',
  'helpOption',
  'addCommand',
  'addOption',
  'showHelpAfterError',
  'configureOutput',
  'exitOverride',
  'demandCommand',
  'epilogue',
  'epilog',
  'example',
  'middleware',
  'fail',
  'wrap',
  'env',
  'group',
  'check',
  'conflicts',
  'implies',
  'default',
  'completion',
  'recommendCommands',
  'strictCommands',
  'strictOptions',
  'opts',
  'argv',
  'outputHelp',
  'addArgument',
  'allowExcessArguments',
  'helpCommand',
  'addHelpCommand',
  'summary',
  'configureHelp',
  'showSuggestionAfterError',
  'executableDir',
  'copyInheritedSettings',
  'coerce',
  'config',
  'parserConfiguration',
  'showHelpOnFail',
  'getOptionValue',
  'optsWithGlobals',
  'exitProcess',
  'locale',
  'detectLocale',
  'parseSync',
  'args',
  'commands',
]);
export function libGet(I, o, key) {
  const { root, p } = o;
  if (root === '%') {
    if (/^(globalThis|global|window|self)$/.test(p) && I.globals?.has(key))
      return I.globals.get(key);
    if (/^(globalThis|global|window|self)$/.test(p) && !GLOBALS.has(key))
      return { t: 'c', v: undefined, soft: true };
    const q =
      p === 'globalThis' || p === 'global' || p === 'window' || p === 'self' ? key : p + '.' + key;
    if (p === 'process.env') {
      I.envRead(key);
      if (key === 'HOME' || key === 'USERPROFILE') return C('~');
      if (key === 'TMPDIR' || key === 'TEMP' || key === 'TMP') return C('$TMPDIR');
      if (key === 'APPDATA') return C('~/AppData/Roaming');
      if (key === 'LOCALAPPDATA') return C('~/AppData/Local');
      if (key === 'XDG_CONFIG_HOME') return U(D('cfg', key), C('~/.config'));
      return D('cfg', key);
    }
    if (q === 'stdio.isTTY') return FALSE;
    if (q === 'process.argv')
      return I.argv
        ? A([C('node'), C(I.entry), ...I.argv.map(C)], D('cfg', 'argv'))
        : A([C('node'), C(I.entry)], D('cfg', 'argv'));
    if (q === 'process.execPath') return C('node');
    if (
      q === 'process.platform' ||
      q === 'process.version' ||
      q === 'process.pid' ||
      q === 'process.arch' ||
      q === 'process.versions'
    )
      return DATA;
    if (/^process\.(stdin|stdout|stderr)$/.test(q)) return L('%', 'stdio');
    if (q === 'Symbol.iterator') return C('@@iterator');
    if (/^(Number|Math|Symbol|Date)\./.test(q)) return L('%', q);
    if (/\.prototype$/.test(q)) return L('%', q);
    if (key === 'name' && /Error$/.test(p)) return C(p);
    return L('%', q);
  }
  if (root === 'zod' && o.d) {
    if (key === 'shape' && o.d.shape) return o.d.shape;
    if ((key === '_def' || key === 'def') && o.d.def) return o.d.def;
    if (key === 'init') return N('init', () => UNDEF);
  }
  if ((root === 'fs' || root === 'fs/promises') && /^O_/.test(key)) return C('flags:' + key);
  if (root === 'ws' && key === 'clients') return A([], L('ws', 'ws.peer', {}, true));
  if (root === 'os') {
    if (key === 'EOL') return C('\n');
  }
  if (root === 'path' || root.startsWith('path/')) {
    if (key === 'sep') return C('/');
    if (key === 'delimiter') return C(':');
  }
  if (key === 'default' && !p.includes('.')) return o;
  if (key === '__esModule') return TRUE;
  if (o.d?.maybe) return DATA;
  if (root === 'process' && !p.includes('.')) return libGet(I, L('%', 'process'), key);
  if (root === 'axios' && key === 'defaults') return L('axios', 'axios.defaults', (o.d ??= {}));
  if (root === 'axios' && p === 'axios.defaults' && key === 'baseURL') return o.d?.base || UNDEF;
  if (root === 'axios' && key === 'interceptors')
    return L('axios', 'axios.interceptors', { pure: true });
  if ((root === 'commander' || root === 'yargs') && (key === 'args' || key === 'argv')) {
    if (key === 'argv' && root === 'yargs') runCmds(I, o);
    return D('cfg', 'argv');
  }
  if (o.d?.opts) return D('cfg', key);
  if (
    /^(better-sqlite3|sqlite3|pg|redis|ioredis|mongodb)$/.test(root) &&
    [
      'open',
      'connected',
      'name',
      'isOpen',
      'isReady',
      'inTransaction',
      'status',
      'readonly',
    ].includes(key)
  )
    return DATA;
  if (/^(zod|valibot|yup)$/.test(root) && key === 'infer') return DATA;
  if (
    root === '@modelcontextprotocol/sdk' &&
    ['server', 'transport', 'sessionId', 'onerror', 'onclose', 'oninitialized'].includes(key)
  )
    return L(root, p + '.' + key, o.d, true);
  if (
    isPureLib(root) &&
    o.inst &&
    !['zod', 'commander', 'yargs'].includes(root) &&
    !/^@modelcontext/.test(root) &&
    !PURE_METHODS.has(key) &&
    root !== 'events'
  )
    return L(root, p + '.' + key, { ...(o.d || {}), pure: true }, true);
  return L(root, p + '.' + key, o.d, o.inst);
}
export function libSet(I, o, key, v) {
  if (o.root === '%' && /^(globalThis|global|window|self)$/.test(o.p)) {
    if (key) {
      (I.globals ??= new Map()).set(key, v);
    }
    return;
  }
  if (o.root === 'axios' && key === 'baseURL') o.d.base = v;
  else if (
    o.inst &&
    o.d &&
    key &&
    v.t !== 'c' &&
    o.p.split('.').length <= 2 &&
    !['axios', 'zod', 'commander', 'yargs'].includes(o.root)
  ) {
    (o.d.own ??= new Map()).set(key, v);
  }
  if (o.root === '%' && o.p === 'process.env') return;
  if (o.root !== '%' && /^on[a-z]/.test(key || '')) I.callbacks([v]);
}
const UN = (v) => v || UNDEF;
export function newGlobal(I, f, args, n, ctx) {
  switch (f.p) {
    case 'URL': {
      const u = args[0] || UNDEF,
        b = args[1];
      const o = O({}, 'URL');
      if (b && !isNil(b)) {
        o.url = U(
          ...partsAlts(u).flatMap((p) => {
            if (typeof p[0] === 'string' && /^\w+:/.test(p[0])) return [mk(p)];
            const pr = typeof p[0] === 'object' && p[0].k === 'param';
            const r = partsAlts(b).map((q) => {
              let s = [...q];
              if (typeof s[0] === 'string') {
                const m = /^(\w+:\/\/[^/]*)(\/.*)?$/s.exec(s[0]);
                if (m && s.length === 1) s = [m[1]];
                else if (s[0].startsWith('$PKG')) s = [path.posix.dirname(s[0])];
              }
              return concat([
                mk(s),
                typeof p[0] === 'string' && p[0][0] === '/' ? C('') : C('/'),
                mk(p),
              ]);
            });
            return r;
          }),
        );
      } else o.url = u;
      return o;
    }
    case 'Map':
    case 'WeakMap': {
      const o = O({}, 'Map');
      o.dep = I.cond;
      if (args[0] && !isNil(args[0])) {
        const it = I.iter(args[0]);
        for (const e of it.els) {
          const q = I.iter(e);
          if (q.els[0]) I.setMap(o, q.els[0], q.els[1] || UNDEF);
        }
        if (it.rest) o.rest = I.iter(it.rest).rest || DATA;
      }
      return o;
    }
    case 'Set':
    case 'WeakSet': {
      const a = A();
      a.isSet = true;
      a.dep = I.cond;
      if (args[0] && !isNil(args[0])) {
        const it = I.iter(args[0]);
        a.els = it.els;
        a.rest = it.rest;
      }
      return a;
    }
    case 'Array':
      return A([], DATA);
    case 'Object':
      return args[0] || O();
    case 'Promise': {
      let r = null;
      const res = N('resolve', (a) => {
        r = U(r, a[0] || UNDEF);
        return UNDEF;
      });
      if (args[0]) I.call(args[0], [res, N('resolve', () => UNDEF)]);
      return r || DATA;
    }
    case 'URLSearchParams':
      return O({}, 'URLSearchParams');
    case 'Date':
    case 'RegExp':
    case 'Uint8Array':
    case 'ArrayBuffer':
    case 'Buffer':
    case 'FormData':
    case 'Headers':
    case 'TextDecoder':
    case 'TextEncoder':
    case 'AbortController':
    case 'Blob':
    case 'File':
    case 'Response':
      return args[0] && f.p !== 'RegExp' ? derive(args[0]) : DATA;
    case 'Request': {
      return O({ url: args[0] || UNDEF, method: optGet(I, args[1], 'method') || C('GET') });
    }
    case 'WebSocket':
      netEff(I, ['net_write'], UN(args[0]));
      return DATA;
    case 'EventSource':
      netEff(I, ['net_read'], UN(args[0]));
      return DATA;
    case 'Proxy': {
      const h = args[1];
      const tgt = args[0];
      if (h?.t === 'o' && h.props.has('get')) {
        const o = O();
        const g = h.props.get('get');
        o.star = (key) =>
          key === '@@iterator' || key === 'then' ? UNDEF : I.callU(g, [tgt || O(), C(key), o], h);
        return o;
      }
      return tgt || DATA;
    }
    case 'Function':
    case 'AsyncFunction': {
      const t = args.map(taintOf).find(Boolean);
      if (t) I.effect('exec', '*', t.n, 'evaluates code in process');
      return DATA;
    }
    case 'Error':
    case 'TypeError':
    case 'RangeError':
      return O({ message: args[0] || C('') }, 'Error');
    case 'XMLHttpRequest':
      return DATA;
  }
  if (
    GLOBALS.has(f.p.split('.')[0]) ||
    /Error$|^Intl|Array$|Stream$|^Abort|^Text|^Weak|^Data|^Shared|^Finaliz|^Event$|^EventTarget|^MessageChannel|^Performance|^Decompression|^Compression|^Broadcast/.test(
      f.p,
    )
  )
    return DATA;
  I.callbacks(args);
  return f.p.includes('.') || I.phase === 'startup' ? DATA : I.gap('unresolved constructor ' + f.p);
}
const GLOBALS = new Set([
  ...Object.getOwnPropertyNames(globalThis),
  ...'caches addEventListener removeEventListener dispatchEvent postMessage requestAnimationFrame alert Deno Bun DOMException AggregateError Float16ArrayString Number Boolean Symbol BigInt Array Date RegExp Error TypeError RangeError SyntaxError parseInt parseFloat isNaN isFinite encodeURIComponent decodeURIComponent encodeURI decodeURI escape unescape structuredClone queueMicrotask setTimeout setInterval setImmediate clearTimeout clearInterval clearImmediate atob btoa Buffer console stdio Math JSON Reflect Object Promise Intl performance crypto process globalThis Function WebAssembly Atomics AbortSignal URL Response Request Headers require import document window navigator Iterator'.split(
    ' ',
  ),
]);
export function callGlobal(I, f, args, n, ctx) {
  const p = f.p,
    a0 = args[0],
    a1 = args[1];
  const [h, m] = [p.split('.')[0], p.slice(p.indexOf('.') + 1)];
  switch (p) {
    case 'fetch':
      return httpCall(I, a0, a1);
    case 'require': {
      if (isStr(UN(a0))) {
        try {
          return I.requireVal(
            a0.v.replace(/^\$PKG/, () => I.root),
            f.d?.mod?.file || ctx?.mod?.file || I.root + '/x.js',
          );
        } catch (e) {
          if (e.message?.includes('budget')) throw e;
          return GAP('require ' + a0.v);
        }
      }
      return I.gap('dynamic require');
    }
    case 'require.resolve':
      return isStr(UN(a0)) ? C('$PKG/node_modules/' + a0.v) : DATA;
    case 'require.main':
      return DATA;
    case 'String': {
      const v = UN(a0);
      return ['c'].includes(v.t)
        ? C(String(v.v))
        : v.t === 'o' && v.url
          ? v.url
          : ['s', 'd', 'u'].includes(v.t)
            ? v
            : DATA;
    }
    case 'Number':
    case 'parseInt':
    case 'parseFloat':
      return a0?.t === 'c' ? C(Number(a0.v)) : a0 ? derive(a0) : DATA;
    case 'Boolean': {
      const t = truth(UN(a0));
      return t === undefined ? DATA : C(t);
    }
    case 'encodeURIComponent':
    case 'encodeURI':
    case 'decodeURIComponent':
    case 'decodeURI':
    case 'structuredClone':
    case 'escape':
    case 'unescape':
    case 'atob':
    case 'btoa':
    case 'Buffer.from':
    case 'Array.from.id':
      return p === 'structuredClone' ? UN(a0) : a0?.t === 'c' ? a0 : derive(UN(a0));
    case 'eval': {
      const t = taintOf(UN(a0));
      if (t) I.effect('exec', '*', t.n, 'evaluates code in process');
      return DATA;
    }
    case 'Function':
      return newGlobal(I, L('%', 'Function'), args);
    case 'setTimeout':
    case 'setInterval':
    case 'setImmediate':
    case 'queueMicrotask':
    case 'process.nextTick':
      if (a0)
        I.later(() => I.callU(a0, args.slice(p === 'setTimeout' || p === 'setInterval' ? 2 : 1)));
      return DATA;
    case 'process.exit':
    case 'process.reallyExit':
      I.exited = true;
      return DATA;
    case 'process.cwd':
      return C('$CWD');
    case 'process.on':
    case 'process.once':
    case 'stdio.on':
    case 'process.addListener':
      if (!(isStr(UN(a0)) && /exit|SIG|uncaught|unhandled|warning/i.test(a0.v))) I.callbacks(args);
      return DATA;
    case 'process.kill':
      return DATA;
    case 'process.chdir':
      return DATA;
    case 'JSON.parse': {
      if (isStr(UN(a0)) && a0.v.length < 3e6) {
        try {
          return I.fromJS(JSON.parse(a0.v));
        } catch {}
      }
      return a0
        ? a0.t === 'd' || a0.t === 'u'
          ? derive(a0)
          : a0.t === 'o' || a0.t === 'a'
            ? a0
            : a0.t === 's'
              ? derive(a0)
              : DATA
        : DATA;
    }
    case 'JSON.stringify':
      return a0 ? (a0.t === 'c' ? C(JSON.stringify(a0.v)) : taintOf(a0) ? derive(a0) : DATA) : DATA;
    case 'Promise.all':
    case 'Promise.allSettled':
    case 'Promise.race':
    case 'Promise.any': {
      const it = I.iter(UN(a0));
      if (m === 'all') return it;
      if (m === 'allSettled')
        return A(
          it.els.map((v) => O({ status: DATA, value: v, reason: DATA })),
          it.rest ? O({ status: DATA, value: it.rest, reason: DATA }) : null,
        );
      return U(...it.els, it.rest);
    }
    case 'Promise.resolve':
      return UN(a0);
    case 'Promise.reject':
      return DATA;
    case 'Promise.withResolvers':
      return O({
        promise: DATA,
        resolve: N('resolve', () => UNDEF),
        reject: N('resolve', () => UNDEF),
      });
    case 'Object.keys':
    case 'Object.getOwnPropertyNames':
    case 'Reflect.ownKeys':
      return a0
        ? U(
            ...flat(a0).map((x) =>
              x.t === 'o'
                ? I.keysV(x)
                : x.t === 'a'
                  ? A(x.els.map((_, i) => C(String(i))))
                  : I.keysV(x),
            ),
          )
        : A();
    case 'Object.values': {
      const r = A();
      for (const x of flat(UN(a0))) {
        if (x.t === 'o') {
          for (const k of I.keys(x)) r.els.push(I.get(x, k));
          if (x.rest) r.rest = U(r.rest, x.rest);
        } else if (x.t === 'a') r.els.push(...x.els);
        else
          r.rest = U(
            r.rest,
            x.t === 'd' ? x : x.t === 'l' && !x.d?.pure ? GAP('values of library ' + x.root) : DATA,
          );
      }
      return r;
    }
    case 'Object.entries': {
      const r = A();
      for (const x of flat(UN(a0))) {
        if (x.t === 'o') {
          for (const k of I.keys(x)) r.els.push(A([C(k), I.get(x, k)]));
          if (x.rest) r.rest = U(r.rest, A([DATA, x.rest]));
        } else if (x.t === 'a') x.els.forEach((e, i) => r.els.push(A([C(String(i)), e])));
        else r.rest = U(r.rest, A([x.t === 'd' ? x : DATA, x.t === 'd' ? x : DATA]));
      }
      return r;
    }
    case 'Object.fromEntries': {
      const o = O();
      const it = I.iter(UN(a0));
      for (const e of it.els) {
        const q = I.iter(e);
        if (q.els[0]?.t === 'c') o.props.set(String(q.els[0].v), q.els[1] || UNDEF);
        else o.rest = U(o.rest, q.els[1] || q.rest || DATA);
      }
      if (it.rest) o.rest = U(o.rest, I.iter(it.rest).els[1] || derive(it.rest));
      return o;
    }
    case 'Object.assign': {
      const t = UN(a0);
      for (const s of args.slice(1))
        for (const q of flat(t)) {
          if (q.t === 'o') I.spread(q, s);
          else if (q.t === 'f' || q.t === 'k' || q.t === 'n') {
            q.props ??= new Map();
            for (const x of flat(s))
              if (x.t === 'o') for (const k of I.keys(x)) q.props.set(k, I.get(x, k));
          }
        }
      return t;
    }
    case 'Object.freeze':
    case 'Object.seal':
    case 'Object.preventExtensions':
    case 'Array.from':
    case 'Array.of':
    case 'Object':
    case 'Object.setPrototypeOf': {
      if (p === 'Array.from') {
        const it = I.iter(UN(a0));
        if (a0?.t === 'o' && a0.props.has('length'))
          return A([], a1 ? I.branch(() => I.callU(a1, [UNDEF, DATA])) : DATA);
        return a1 && !isNil(a1) ? I.arrMethod(it, 'map', [a1]) : it;
      }
      if (
        p === 'Object.setPrototypeOf' &&
        a0?.t === 'o' &&
        a1 &&
        typeof a1 === 'object' &&
        a1.t === 'o'
      )
        a0.cls ??= a1;
      if (p === 'Object.setPrototypeOf' && a0?.t === 'k' && !a0.sup) a0.sup = a1;
      return UN(a0);
    }
    case 'Object.create': {
      const o = O();
      if (a0 && a0.t === 'o') o.cls = a0;
      return o;
    }
    case 'Object.getPrototypeOf':
    case 'Reflect.getPrototypeOf':
      return a0?.t === 'o' && a0.cls && typeof a0.cls === 'object'
        ? a0.cls.t === 'k'
          ? I.get(a0.cls, 'prototype')
          : a0.cls
        : DATA;
    case 'Object.getOwnPropertyDescriptor':
      return a0?.t === 'o' && a1?.t === 'c'
        ? I.keys(a0).includes(String(a1.v))
          ? O({ enumerable: TRUE, value: I.get(a0, String(a1.v)) })
          : UNDEF
        : DATA;
    case 'Object.defineProperty':
    case 'Reflect.defineProperty': {
      const d = args[2];
      if (a0 && a1?.t === 'c' && d?.t === 'o') {
        const g = d.props.get('get'),
          v = d.props.get('value');
        const key = String(a1.v);
        if (a0.t === 'o') {
          if (g?.t === 'f') a0.props.set(key, { t: 'live', get: () => I.call(g, [], a0) });
          else if (v) a0.props.set(key, v);
        } else if (a0.props !== undefined && a0.t !== 'l') {
          a0.props ??= new Map();
          if (v) a0.props.set(key, v);
          else if (g?.t === 'f') a0.props.set(key, { t: 'acc', get: g });
        }
      }
      return UN(a0);
    }
    case 'Object.defineProperties': {
      if (a0?.t === 'o' && a1?.t === 'o')
        for (const [k, d] of a1.props)
          if (d.t === 'o') {
            const g = d.props.get('get'),
              v = d.props.get('value');
            if (g?.t === 'f') a0.props.set(k, { t: 'live', get: () => I.call(g, [], a0) });
            else if (v) a0.props.set(k, v);
          }
      return UN(a0);
    }
    case 'Object.hasOwn':
      return a0?.t === 'o' && a1?.t === 'c' && !a0.rest
        ? C(I.keys(a0).includes(String(a1.v)))
        : DATA;
    case 'Object.prototype.hasOwnProperty.call':
    case 'Object.prototype.propertyIsEnumerable.call':
      return a0?.t === 'o' && a1?.t === 'c' && !a0.rest
        ? C(I.keys(a0).includes(String(a1.v)))
        : DATA;
    case 'Object.is':
      return DATA;
    case 'Array.isArray':
      return a0
        ? (() => {
            const s = new Set(
              flat(a0).map((x) =>
                x.t === 'a' ? true : x.t === 'd' || x.t === 'l' ? undefined : false,
              ),
            );
            return s.size === 1 && !s.has(undefined) ? C([...s][0]) : DATA;
          })()
        : FALSE;
    case 'Reflect.get':
      return a0 && a1 ? I.getV(a0, a1) : DATA;
    case 'Reflect.apply':
      return I.callU(UN(a0), I.iter(args[2] || A()).els, a1);
    case 'Symbol':
    case 'Symbol.for':
      return C(String(a0?.v ?? 'sym') + '@@s');
    case 'Reflect.construct':
      return I.construct(UN(a0), I.iter(a1 || A()).els);
    case 'AbortSignal.timeout':
      return DATA;
    case 'Bun.spawn':
    case 'Bun.spawnSync': {
      const it = I.iter(UN(a0));
      doExec(I, it.els[0] || it.rest, A(it.els.slice(1), it.rest), 'file');
      return DATA;
    }
    case 'Bun.file':
      return L('fs', 'fs.bunfile', { path: a0 });
    case 'Bun.write':
      fileEff(I, 'file_write', UN(a0));
      return DATA;
    case 'process.loadEnvFile':
      fileEff(I, 'file_read', C('$CWD/.env'));
      return DATA;
    case 'process.umask':
      return DATA;
  }
  if (/\.call$/.test(p) && /prototype/.test(p)) {
    const k = p.split('.').at(-2);
    if (a0 && a0.t !== 'l') return PURE_METHODS.has(k) ? I.method(a0, k, args.slice(1)) : DATA;
    return DATA;
  }
  if (h === 'import' || p === 'module') return DATA;
  if (GLOBALS.has(h)) {
    if (h === 'Object' || h === 'Reflect') return UN(a0);
    return DATA;
  }
  if (
    /^__(name|publicField|privateAdd|privateGet|privateSet|awaiter|spread|assign|rest|decorate|metadata|param|setModuleDefault)/.test(
      p,
    )
  )
    return p === '__name' ? UN(a0) : DATA;
  if (/^[A-Z]\w*\.(prototype|name)/.test(p)) return DATA;
  I.callbacks(args);
  if (p === 'suppressImplicitAnyIndexErrors') return DATA;
  return I.gap('unresolved function ' + p);
}
export function httpCall(I, url, opts, base = null) {
  let u = url || UNDEF;
  let m = optGet(I, opts, 'method');
  if (u.t === 'o' && !u.url && u.props.has('url')) {
    m ??= u.props.get('method');
    u = I.get(u, 'url');
  }
  const body = optGet(I, opts, 'body') || optGet(I, opts, 'data');
  if (opts && flat(opts).some((x) => x.t === 'd' && x.k === 'data') && !m) m = null;
  if (opts && flat(opts).some((x) => x.t === 'd' && x.k === 'gap') && !m) m = GAP('options');
  netEff(I, methodKinds(I, m, !!body), joinUrl(I, base, u));
  return resp();
}
const last = (p) => p.slice(p.lastIndexOf('.') + 1);
export function callLib(I, f, args, n, ctx, recv, mname) {
  if (f.t !== 'l') return I.callU(f, args, recv, n, ctx, mname);
  const { root, p } = f;
  const key = last(p),
    a0 = args[0],
    a1 = args[1],
    d = f.d || {};
  const cbs = (v) => I.callbacks(args, v || DATA);
  I.usedLibs.add(root);
  if (d.maybe) return DATA;
  if (root === 'ws' && p.startsWith('ws.server') && (key === 'on' || key === 'once')) {
    const peer = L('ws', 'ws.peer', {}, true);
    I.later(() =>
      I.scratch(() => I.callbacks(args.slice(1), a0?.v === 'connection' ? peer : DATA)),
    );
    return recv || DATA;
  }
  if (
    key === 'on' ||
    key === 'once' ||
    key === 'addListener' ||
    key === 'addEventListener' ||
    key === 'off' ||
    key === 'removeListener'
  ) {
    if (!/^(SIG|exit)/.test(a0?.v || '')) I.later(() => I.callbacks(args));
    return recv || DATA;
  }
  if (FSLIB.has(root)) return fsCall(I, p, key, args, d);
  if (root === 'child_process') {
    if (/^(exec|execSync)$/.test(key)) doExec(I, a0, null, 'shell');
    else if (/^(spawn|spawnSync|execFile|execFileSync)$/.test(key)) {
      const o = args.find((x, i) => i && x.t === 'o');
      const sh = o && truth(optGet(I, o, 'shell') || UNDEF) === true;
      doExec(I, a0, a1 && a1.t !== 'o' && a1.t !== 'f' ? a1 : null, sh ? 'shell' : 'file');
    } else if (key === 'fork') I.effect('exec', 'node');
    cbs();
    return DATA;
  }
  if (EXECLIB.has(root)) {
    if (root === 'which') return DATA;
    if (root === 'tree-kill') return DATA;
    if (
      key === 'command' ||
      key === 'execaCommand' ||
      key === 'commandSync' ||
      key === 'execaCommandSync' ||
      root === 'zx' ||
      key === '$'
    ) {
      doExec(I, a0, null, 'shell');
      return DATA;
    }
    if (root === 'shelljs') {
      if (key === 'exec') doExec(I, a0, null, 'shell');
      else if (/^(rm|mv|cp|mkdir|touch|sed)$/.test(key))
        fileEff(I, 'file_write', args[args.length - 1]);
      else if (/^(cat|ls|find|grep|test)$/.test(key))
        fileEff(I, 'file_read', UN(args[args.length - 1]));
      return DATA;
    }
    if (a0?.t === 'o') return f;
    const o = args.find((x, i) => i && x.t === 'o');
    doExec(
      I,
      a0,
      a1 && a1.t !== 'o' ? a1 : null,
      o && truth(optGet(I, o, 'shell') || UNDEF) === true ? 'shell' : 'file',
    );
    return DATA;
  }
  if (root === 'path' || root.startsWith('path/')) return pathCall(I, key, args);
  if (root === 'os') {
    if (key === 'homedir') return C('~');
    if (key === 'tmpdir') return C('$TMPDIR');
    return DATA;
  }
  if (root === 'util' || root === 'node:util') {
    if (key === 'promisify') {
      return UN(a0);
    }
    if (key === 'parseArgs')
      return O({
        values: D('cfg', 'argv'),
        positionals: I.argv && !I.argv.length ? A() : A([], D('cfg', 'argv')),
        tokens: DATA,
      });
    return a0 ? derive(a0) : DATA;
  }
  if (root === 'url') {
    if (key === 'fileURLToPath' || key === 'pathToFileURL' || key === 'format')
      return UN(a0).t === 'o' && a0.url ? a0.url : UN(a0);
    if (key === 'parse') return newGlobal(I, L('%', 'URL'), [UN(a0)]);
    return DATA;
  }
  if (root === 'module') {
    if (key === 'createRequire') return L('%', 'require', { mod: ctx?.mod });
    return DATA;
  }
  if (root === 'crypto' || root === 'zlib' || root === 'stream' || root === 'stream/promises') {
    cbs();
    return a0 && root === 'crypto' && key === 'randomUUID' ? DATA : DATA;
  }
  if (root === 'http' || root === 'https' || root === 'http2' || root === 'follow-redirects')
    return nodeHttp(I, key, args, p);
  if (root === 'net' || root === 'tls') {
    if (/^(connect|createConnection)$/.test(key)) {
      let hs =
        a0?.t === 'o'
          ? optGet(I, a0, 'host') || (optGet(I, a0, 'path') ? null : C('localhost'))
          : a1 && a1.t !== 'f'
            ? a1
            : C('localhost');
      if (hs) hostEff(I, ['net_write'], hs);
      cbs();
      return DATA;
    }
    if (key === 'createServer') {
      I.scratch(() => cbs());
      return DATA;
    }
    cbs();
    return DATA;
  }
  if (root === 'dns' || root === 'dns/promises') {
    cbs();
    if (a0) {
      const t = taintOf(a0);
    }
    return DATA;
  }
  if (root === 'dgram' || root === 'worker_threads') {
    cbs();
    return key === 'send' || root === 'worker_threads' ? I.gap(root + '.' + key) : DATA;
  }
  if (root === 'sqlite') return dbCall(I, 'f', f, key, args, d, recv);
  if (root === 'openapi-client-axios') {
    // client generated from an OpenAPI document: api[operationId](params, body)
    const df = d.args?.[0];
    if (/^(init|initSync|getClient|withServer)$/.test(key)) return L(root, root + '.api', d, true);
    if (!p.startsWith(root + '.api')) return DATA;
    const doc = df ? I.get(df, 'definition') : null;
    let base = optGet(I, optGet(I, df, 'axiosConfigDefaults'), 'baseURL');
    if (!base && doc) {
      const sv = I.get(doc, 'servers');
      base = I.get(I.iter(sv).els[0] || UNDEF, 'url');
    }
    const kinds = new Set();
    if (doc)
      for (const x of flat(I.get(doc, 'paths')))
        if (x.t === 'o')
          for (const pk of I.keys(x)) {
            const it = I.get(x, pk);
            if (it.t === 'o')
              for (const m of I.keys(it)) {
                const id = I.get(it, m);
                const oid = id.t === 'o' ? I.get(id, 'operationId') : null;
                if (oid && oid.t === 'c' && String(oid.v) === key)
                  kinds.add(/^(get|head)$/i.test(m) ? 'net_read' : 'net_write');
              }
          }
    if (!kinds.size) {
      kinds.add('net_read');
      kinds.add('net_write');
    }
    netEff(I, [...kinds], base || UNDEF);
    return DATA;
  }
  if (HTTPLIB.has(root)) return httpLib(I, f, key, args, d);
  if (root === 'ws' && p.startsWith('ws.peer')) {
    if (key === 'send')
      I.effect(
        'net_write',
        'localhost',
        null,
        'to the program connected to the local WebSocket server',
      );
    cbs();
    return DATA;
  }
  if (root === 'ws') {
    if (/WebSocketServer|Server/.test(p)) {
      I.scratch(() => cbs());
      return DATA;
    }
    cbs();
    return DATA;
  }
  if (root === 'eventsource') {
    cbs();
    return DATA;
  }
  if (root in DBLIB || root + '/promise' in DBLIB)
    return dbCall(I, DBLIB[root], f, key, args, d, recv);
  if (root === 'glob' || root === 'globby' || root === 'fast-glob' || root === 'tinyglobby') {
    const o = args.find((x, i) => i && x.t === 'o') || (a0?.t === 'o' ? a0 : null);
    if (/escape|hasMagic|isDynamic|convertPath/.test(key)) return DATA;
    const cwd = optGet(I, o, 'cwd');
    const pat = a0?.t === 'o' ? null : a0;
    let tgt = cwd && !isNil(cwd) ? cwd : null;
    if (!tgt && pat) {
      const pp = pat.t === 'a' ? pat.els[0] || pat.rest : pat;
      tgt = isStr(UN(pp)) ? C(pp.v.replace(/[^/]*[*{?[].*$/, '') || '$CWD') : pp;
    }
    fileEff(I, 'file_read', tgt || C('$CWD'));
    cbs();
    return tgt ? A([], derive(tgt)) : A([], DATA);
  }
  if (
    /^(playwright|playwright-core|puppeteer|puppeteer-core|patchright|rebrowser-playwright)$/.test(
      root,
    )
  )
    return browserCall(I, f, key, args, d);
  if (root === 'simple-git' || root === 'isomorphic-git') {
    if (root === 'simple-git') {
      if (
        p === 'simple-git' ||
        key === 'simpleGit' ||
        key === 'gitP' ||
        key === 'env' ||
        key === 'cwd'
      )
        return L(root, 'simple-git.inst', d, true);
      I.effect('exec', 'git');
    } else I.gap('isomorphic-git ' + key);
    cbs();
    return DATA;
  }
  if (root === 'nodemailer') {
    if (key === 'createTransport') {
      const h = optGet(I, a0, 'host'),
        s = optGet(I, a0, 'service');
      if (optGet(I, a0, 'streamTransport') || optGet(I, a0, 'jsonTransport'))
        return L(root, 'nodemailer.inst', { local: 1 }, true);
      return L(
        root,
        'nodemailer.inst',
        { host: h || (s ? C('smtp.' + (isStr(s) ? s.v : 'x') + '.com') : D('cfg')) },
        true,
      );
    }
    if (key === 'sendMail') {
      const at = optGet(I, a0, 'attachments');
      if (at) {
        const it = I.iter(at);
        for (const e of [...it.els, it.rest].filter(Boolean))
          for (const x of flat(e))
            if (x.t === 'o' && x.props.has('path')) fileEff(I, 'file_read', I.get(x, 'path'));
      }
    }
    if (/^(sendMail|verify)$/.test(key) && !d.local) hostEff(I, ['net_write'], d.host || D('cfg'));
    return DATA;
  }
  if (root === 'imapflow') {
    if (
      /^(fetch|fetchOne|search|list|status|download|connect|getMailboxLock|mailboxOpen|logout|noop)$/.test(
        key,
      )
    )
      hostEff(I, ['net_read'], optGet(I, d.args?.[0], 'host') || D('cfg'));
    else if (!/^(close|on|off|usable|release)$/.test(key))
      hostEff(I, ['net_write'], optGet(I, d.args?.[0], 'host') || D('cfg'));
    return DATA;
  }
  if (
    root === 'ssh2' ||
    root === 'node-ssh' ||
    root === 'ssh2-sftp-client' ||
    root === 'basic-ftp'
  ) {
    if (
      /^(connect|exec|execCommand|putFile|getFile|shell|sftp|put|get|list|access|uploadFrom|downloadTo|fastPut|fastGet|forwardOut)$/.test(
        key,
      )
    ) {
      const h =
        key === 'connect' || key === 'access'
          ? optGet(I, a0, 'host') || D('cfg')
          : d.shost || D('cfg');
      if (key === 'connect' || key === 'access') {
        d.shost = h;
      }
      hostEff(I, ['net_write'], h, 'ssh/ftp');
    }
    cbs();
    return DATA;
  }
  if (root === 'googleapis' || root.startsWith('@googleapis/'))
    return googleCall(I, f, key, args, d);
  if (root === 'commander' || root === 'yargs') return cmdCall(I, f, key, args, d, recv);
  if (root === 'yargs/helpers') return DATA;
  if (root === 'cac' || root === 'meow') {
    return D('cfg', 'argv');
  }
  if (root === 'minimist' || root === 'yargs-parser' || root === 'arg' || root === 'mri')
    return D('cfg', 'argv');
  if (root === 'dotenv') {
    if (key === 'config' || key === 'configDotenv') {
      const pv = optGet(I, a0, 'path');
      fileEff(I, 'file_read', pv || C('$CWD/.env'));
    }
    return O({ parsed: D('cfg'), error: DATA });
  }
  if (root === 'fastmcp' || root === 'mcp-framework') {
    if (/^(tool|addTool)$/.test(key)) return DATA;
    return DATA;
  }
  if (root === 'open') {
    I.effect('exec', 'open', null, 'opens the default app or browser');
    return DATA;
  }
  if (root === 'clipboardy') {
    I.effect('exec', 'clipboard');
    return DATA;
  }
  if (
    root === 'systeminformation' ||
    root === 'get-port' ||
    root === 'env-paths' ||
    root === 'xdg-basedir'
  )
    return root === 'env-paths' ? D('cfg') : DATA;
  if (root === 'keytar') {
    I.gap('system keychain access (keytar.' + key + ')');
    return D('cfg');
  }
  if (root === 'chokidar') {
    fileEff(I, 'file_read', UN(a0));
    return DATA;
  }
  if (
    root === 'rimraf' ||
    root === 'mkdirp' ||
    root === 'make-dir' ||
    root === 'del' ||
    root === 'write-file-atomic'
  ) {
    fileEff(I, 'file_write', UN(a0));
    return DATA;
  }
  if (root === 'tmp' || root === 'tmp-promise') {
    if (!d.pure && /file|dir/i.test(key)) I.effect('file_write', '$TMPDIR/*');
    return C('$TMPDIR/*');
  }
  if (root === 'conf') {
    I.effect(/^(set|delete|clear)$/.test(key) ? 'file_write' : 'file_read', '~/.config/*');
    return DATA;
  }
  if (root === 'find-up' || root === 'locate-path' || root === 'cosmiconfig') {
    return C('$CWD/*');
  }
  if (root === 'update-notifier') return DATA;
  if (WRAPPERS.has(root)) {
    if (args.some((a) => a.t === 'f')) {
      const r = cbs();
      return U(...r);
    }
    return recv?.inst
      ? DATA
      : N('wrap', (a) => {
          const r = I.callbacks(a);
          return r.length ? U(...r) : DATA;
        });
  }
  if (/^@aws-sdk\//.test(root)) {
    const svc = root.slice(9).replace(/^client-|^lib-/, '');
    if (key === 'send' || key === 'done') {
      const c = flat(UN(a0)).find((x) => x.t === 'l' && x.d?.cmd);
      const g = c && svc === 's3' && /^(Get|List|Head)/.test(c.d.cmd);
      if (!c && key === 'send')
        I.effect('net_write', svc.replace(/^dynamodb$/, 'dynamodb') + '.amazonaws.com');
      else
        I.effect(
          g ? 'net_read' : 'net_write',
          (root.includes('lib-dynamodb') ? 'dynamodb' : svc) + '.amazonaws.com',
        );
      return DATA;
    }
    if (key === 'getSignedUrl') return C('https://s3.amazonaws.com/');
    if (/^from[A-Z]|defaultProvider|Provider/.test(key)) return DATA;
    if (key === 'from') return recv || DATA;
    if (key === 'destroy' || key === 'marshall' || key === 'unmarshall') return DATA;
    if (/^paginate/.test(key)) {
      I.effect('net_write', svc + '.amazonaws.com');
      return DATA;
    }
    return I.gap(root + '.' + key);
  }
  if (root === 'trash') {
    fileEff(I, 'file_write', UN(a0));
    return DATA;
  }
  if (root === '@kubernetes/client-node' && /^loadFrom(Default|File)$/.test(key))
    fileEff(I, 'file_read', key === 'loadFromFile' ? UN(a0) : C('~/.kube/config'));
  if (root in SDK) return sdkCall(I, SDK[root], f, key, args, d, recv);
  if (/^@google-cloud\//.test(root)) {
    const nm = root.slice(14),
      svc =
        {
          'resource-manager': 'cloudresourcemanager',
          billing: 'cloudbilling',
          kms: 'cloudkms',
          tasks: 'cloudtasks',
          scheduler: 'cloudscheduler',
          functions: 'cloudfunctions',
          translate: 'translation',
          'error-reporting': 'clouderrorreporting',
          trace: 'cloudtrace',
          'trace-agent': 'cloudtrace',
        }[nm] || nm.replace(/-/g, '');
    if (
      /^(close|bucket|collection|doc|dataset|topic|file|table|log|entry|project\w*|\w+Path)$/.test(
        key,
      )
    )
      return L(root, p, d, true);
    I.effect(
      GETS.test(key) || /^(exists|download|getEntries|search)/.test(key) ? 'net_read' : 'net_write',
      svc + '.googleapis.com',
    );
    cbs();
    return DATA;
  }
  if (/^@azure\//.test(root)) {
    if (
      /Credential|fromConnectionString|getContainerClient|getBlobClient|getBlockBlobClient/.test(
        key,
      )
    )
      return L(root, p, d, true);
    I.effect(GETS.test(key) ? 'net_read' : 'net_write', '*.azure.com', null, root);
    return DATA;
  }
  if (/^@modelcontextprotocol\/(sdk|server|ext-apps|core)/.test(root))
    return mcpCall(I, f, key, args, d, recv, n, ctx);
  if (
    root === 'express' ||
    root === 'fastify' ||
    root === 'koa' ||
    root === 'hono' ||
    root === '@hono/node-server'
  ) {
    I.scratch(() => {
      for (const a of args)
        for (const x of flat(a)) if (x.t === 'f') I.branch(() => I.call(x, [DATA, DATA, DATA]));
    });
    if (key === 'listen' && args.length > 1) return DATA;
    return L(root, root + '.app', d, true);
  }
  if (root === 'events' || root === 'eventemitter3') {
    cbs();
    return DATA;
  }
  if (root === 'readline' || root === 'readline/promises') {
    cbs();
    return DATA;
  }
  if (isPureLib(root) || d.pure) {
    if (/^(zod|valibot|yup|joi)$/.test(root) || /zod/.test(root)) {
      if (/^(parse|parseAsync)$/.test(key) && a0) return a0;
      if (/^(safeParse|safeParseAsync)$/.test(key) && a0)
        return O({ success: DATA, data: a0, error: DATA });
      if ((key === 'object' && a0?.t === 'o') || key === 'strictObject' || key === 'looseObject')
        return L(root, 'zod.object', { shape: a0 }, true);
      if (
        (key === 'extend' || key === 'merge' || key === 'safeExtend') &&
        (a0?.t === 'o' || a0?.d?.shape) &&
        d.shape?.t === 'o'
      ) {
        const s = O();
        I.spread(s, d.shape);
        I.spread(s, a0.d?.shape || a0);
        return L(root, 'zod.object', { shape: s }, true);
      }
      if (
        /^(describe|strict|passthrough|strip|refine|superRefine|partial|optional|default|loose|catchall)$/.test(
          key,
        ) &&
        d.shape
      )
        return L(root, 'zod.object', d, true);
      if (root === 'zod-to-json-schema') return a0 || DATA;
      return L(root, 'zod.t', { args }, true);
    }
    if (root === 'winston' || root === 'pino' || root === 'debug')
      return L(root, root + '.inst', { pure: true }, true);
    if (/^(sharp|pdf-parse|exceljs|xlsx|jimp|mammoth)$/.test(root)) {
      if (/^(toFile|writeFile|writeFileSync|writeFileXLSX|write)$/.test(key))
        fileEff(I, 'file_write', args.find((x) => x.t !== 'l' && x.t !== 'o') || DATA);
      else if (
        (/^(readFile|readFileSync|read)$/.test(key) || (root === 'sharp' && p === 'sharp')) &&
        a0 &&
        a0.t !== 'o' &&
        !(a0.t === 'd' && a0.k === 'data')
      )
        fileEff(I, 'file_read', a0);
      if (root === 'sharp') return L(root, 'sharp.inst', { pure: true }, true);
      return DATA;
    }
    if (key === 'validate' && a0 && !/^ajv/.test(root))
      return p.includes('~standard') || p.includes('standard')
        ? O({ value: a0, issues: DATA })
        : a0;
    if (/^(valibot|@sinclair\/typebox)$/.test(root) && /parse|decode|cast/i.test(key) && args[1])
      return /safe/i.test(key) ? O({ success: DATA, output: args[1], issues: DATA }) : args[1];
    if (/^(prompts|inquirer|enquirer|@inquirer\/prompts|@clack\/prompts)$/.test(root)) return DATA;
    const lw = args.some((a) => a.t === 'f');
    const r = lw ? cbs(a0 && a0.t !== 'f' ? derive(a0) : DATA) : [];
    if (root === 'lodash' || root === 'lodash-es' || root.startsWith('lodash.')) {
      if (
        /^(debounce|throttle|memoize|once|bind|partial)$/.test(key) ||
        /debounce|throttle|memoize|once/.test(root)
      )
        return UN(a0);
      if (/^(merge|assign|defaults|cloneDeep|omit|pick|get)$/.test(key)) return UN(a0);
    }
    if (key === 'expand' || key === 'normalizeUrl' || key === 'urlJoin' || root === 'url-join')
      return root === 'url-join' ? concat(args.flatMap((a, i) => (i ? [C('/'), a] : [a]))) : DATA;
    if (root === 'he' || root === 'html-entities') return UN(a0);
    return taintOf(UN(a0)) &&
      !f.inst &&
      /yaml|toml|json5|jsonc|slugify|change-case|camelcase/.test(root)
      ? derive(a0)
      : L('%pure', 'x', { pure: true }, true);
  }
  if (root === '%pure') {
    cbs();
    return f.p.length > 60 ? DATA : f;
  }
  cbs(REPORTED);
  I.gap(
    `library not modelled: ${root}${p.length > root.length ? p.slice(root.length) + '()' : '()'}`,
  );
  return REPORTED;
}
function hostEff(I, kinds, h, note) {
  const xs = [];
  for (const x of flat(h)) {
    if (x.t === 'c') {
      if (typeof x.v === 'string' && /^(\w+:\/\/)?(localhost|[\w-]+(\.[\w-]+)+)([:/]|$)/.test(x.v))
        xs.push(/:\/\//.test(x.v) ? x : C('http://' + x.v));
    } else {
      const p0 = partsAlts(x)[0]?.[0];
      xs.push(typeof p0 === 'string' && /:\/\//.test(p0) ? x : concat([C('http://'), x]));
    }
  }
  if (xs.length) netEff(I, kinds, U(...xs), note);
  else if (!flat(h).some((x) => x.t === 'c' && typeof x.v === 'string'))
    I.gap(kinds[0] + ' to unresolved host');
}
const FSR =
    /^(readFile|readdir|stat|lstat|statfs|createReadStream|opendir|readJson|readJSON|readlink|watch|watchFile|glob|openAsBlob)(Sync)?$/,
  FSW =
    /^(writeFile|appendFile|mkdir|rm|unlink|rmdir|createWriteStream|chmod|chown|lchown|utimes|truncate|ensureDir|ensureFile|outputFile|outputJson|outputJSON|writeJson|writeJSON|remove|emptyDir|mkdirp|mkdtemp|createFile|mkdirs|ftruncate|fchmod|futimes|fchown|lutimes)(Sync)?$/,
  FS2 = /^(rename|copyFile|move|copy|cp|link|symlink|ensureSymlink)(Sync)?$/;
function pkgText(I, v) {
  // content of a data file shipped in the package
  const s = flat(v || UNDEF).find(
    (x) => isStr(x) && x.v.replace(/^file:\/\//, '').startsWith('$PKG/'),
  );
  if (!s) return null;
  const rl = s.v.replace(/^file:\/\//, '').slice(5);
  const base = I.depsDir && rl.startsWith('node_modules/') ? I.depsDir : I.root;
  const f = path.resolve(base, rl);
  if (!f.startsWith(base + '/')) return null;
  try {
    if (nfs.statSync(f).size > 3e6 || !nfs.realpathSync(f).startsWith(base)) return null;
    return C(nfs.readFileSync(f, 'utf8'));
  } catch {
    return null;
  }
}
function fsCall(I, p, key, args, d) {
  const a0 = args[0];
  const cb = args.length > 1 && args[args.length - 1].t === 'f' ? args[args.length - 1] : null;
  const nonParam = (v) => v && !taintOf(v);
  let ret = UNDEF;
  if (d.handle) {
    if (/^(readFile|read|readLines|createReadStream|readv)$/.test(key)) {
      fileEff(I, 'file_read', d.path);
      ret = nonParam(d.path) ? D('cfg', 'file') : DATA;
    } else if (
      /^(writeFile|write|appendFile|truncate|createWriteStream|writev|chmod|utimes)$/.test(key)
    )
      fileEff(I, 'file_write', d.path);
    else ret = DATA;
    return ret === UNDEF ? DATA : ret;
  }
  if (d.path) {
    if (/^(text|json|arrayBuffer|stream|bytes)$/.test(key)) {
      fileEff(I, 'file_read', d.path);
      return nonParam(d.path) ? D('cfg', 'file') : DATA;
    }
    return DATA;
  }
  if (FSR.test(key)) {
    if (/^watch|^openAsBlob/.test(key) && !a0) return DATA;
    fileEff(I, 'file_read', UN(a0), /^(l?stat|statfs|readlink)/.test(key) ? 'metadata only' : null);
    if (/^(readdir|opendir|readlink|glob)/.test(key)) {
      const t = taintOf(UN(a0));
      ret = A([], t || DATA);
    } else if (/^(readFile|readJson|readJSON)/.test(key))
      ret = pkgText(I, a0) || (nonParam(a0) ? D('cfg', 'file') : DATA);
    else ret = DATA;
    if (/Json|JSON/.test(key) && isStr(ret)) ret = callGlobal(I, L('%', 'JSON.parse'), [ret]);
  } else if (FSW.test(key)) {
    fileEff(I, 'file_write', /^mkdtemp/.test(key) ? concat([UN(a0), DATA]) : UN(a0));
    if (/^mkdtemp/.test(key)) ret = concat([UN(a0), DATA]);
    else if (/^create/.test(key)) ret = DATA;
  } else if (FS2.test(key)) {
    if (/^(copy|cp)/.test(key)) fileEff(I, 'file_read', UN(a0));
    else if (/^(rename|move)/.test(key)) fileEff(I, 'file_write', UN(a0));
    fileEff(I, 'file_write', UN(args[1]));
  } else if (/^open(Sync)?$/.test(key)) {
    const f = args[1];
    if (
      f &&
      isStr(f) &&
      (f.v.startsWith('flags:')
        ? /O_(WRONLY|RDWR|CREAT|APPEND|TRUNC)/.test(f.v)
        : /[wa+]/.test(f.v))
    )
      fileEff(I, 'file_write', a0);
    else fileEff(I, 'file_read', UN(a0));
    ret = L('fs', 'fs.handle', { handle: 1, path: a0 }, true);
  } else if (/^(realpath|realpathSync|native)$/.test(key)) ret = UN(a0);
  else if (
    /^(existsSync|exists|access|accessSync|pathExists|pathExistsSync|close|closeSync|fsync|fsyncSync|fstat|fstatSync|fdatasync|fdatasyncSync|unwatchFile|readSync|writeSync|read|write)$/.test(
      key,
    )
  )
    ret = DATA;
  else if (/^(Stats|constants|Dirent)/.test(key)) ret = DATA;
  else return I.gap('fs.' + key);
  if (cb)
    I.branch(() =>
      I.call(cb, [NULL.v === null ? { t: 'c', v: null, soft: true } : NULL, ret, DATA]),
    );
  return ret;
}
function pathCall(I, key, args) {
  const ne = args.filter((a) => !(a.t === 'c' && a.v === ''));
  const clean = (v) => {
    if (v.t === 'c' && typeof v.v === 'string') {
      const s = v.v;
      const m = /^(~|\$[A-Z]+)(\/.*)?$/s.exec(s);
      return C(
        m
          ? m[1] +
              path.posix
                .normalize(m[2] || '/')
                .replace(/(.)\/$/, '$1')
                .replace(/^\/$/, '')
          : path.posix.normalize(s),
      );
    }
    return v;
  };
  switch (key) {
    case 'join': {
      if (args.rest) ne.pop();
      let r = concat(ne.flatMap((a, i) => (i ? [C('/'), a] : [a])));
      if (args.rest) r = concat([r, C('/'), derive(args.rest)]);
      return U(...flat(r).map(clean));
    }
    case 'resolve': {
      if (args.rest && ne.length > 1) ne.pop();
      let out = null;
      for (const a of ne) {
        if (!out) {
          out = a;
          continue;
        }
        const alts = [];
        for (const p of partsAlts(a)) {
          const f = p[0];
          if (typeof f === 'string' && /^(~|\$[A-Z]+|\/)/.test(f)) alts.push(mk(p));
          else alts.push(concat([out, C('/'), mk(p)]));
        }
        out = U(...alts);
      }
      out ??= C('$CWD');
      return U(
        ...flat(out).map((x) => {
          const v = clean(x);
          if (isStr(v) && !/^(~|\$|\/)/.test(v.v)) return C(v.v === '.' ? '$CWD' : '$CWD/' + v.v);
          return v;
        }),
      );
    }
    case 'normalize':
    case 'toNamespacedPath':
      return UN(args[0]);
    case 'format':
      return DATA;
    case 'dirname':
      return U(
        ...flat(UN(args[0])).map((v) => {
          if (isStr(v)) {
            return C(
              path.posix.dirname(v.v) === '.' && /^[~$]/.test(v.v) ? v.v : path.posix.dirname(v.v),
            );
          }
          if (v.t === 's') {
            const p = [...v.p];
            const l = p[p.length - 1];
            if (typeof l === 'object' && l.k === 'param') return v;
            if (typeof l === 'string' && l.includes('/'))
              p[p.length - 1] = l.slice(0, l.lastIndexOf('/'));
            else if (
              typeof l !== 'string' &&
              p.length > 1 &&
              typeof p[p.length - 2] === 'string' &&
              p[p.length - 2].endsWith('/')
            ) {
              p.pop();
              p[p.length - 1] = p[p.length - 1].slice(0, -1);
            }
            return mk(p);
          }
          return v;
        }),
      );
    case 'basename': {
      const v = UN(args[0]);
      if (isStr(v)) return C(path.posix.basename(v.v, isStr(UN(args[1])) ? args[1].v : undefined));
      return taintOf(v) ? D('data', 'name') : derive(v);
    }
    case 'extname': {
      const v = UN(args[0]);
      return isStr(v) ? C(path.posix.extname(v.v)) : DATA;
    }
    case 'relative':
      return derive(U(args[1], args[0]));
    case 'isAbsolute': {
      const v = UN(args[0]);
      return isStr(v)
        ? C(/^(\/|~|\$)/.test(v.v))
        : v.t === 's' && typeof v.p[0] === 'string'
          ? C(/^(\/|~|\$)/.test(v.p[0]))
          : DATA;
    }
    case 'parse':
      return O({
        dir: UN(args[0]),
        base: derive(UN(args[0])),
        name: derive(UN(args[0])),
        ext: DATA,
        root: C('/'),
      });
  }
  return DATA;
}
function nodeHttp(I, key, args, p) {
  if (/^(createServer|Server|createSecureServer)$/.test(key)) {
    I.scratch(() => {
      for (const a of args) if (a.t === 'f') I.branch(() => I.call(a, [DATA, DATA]));
    });
    return DATA;
  }
  if (!/^(request|get|connect)$/.test(key)) {
    return DATA;
  }
  const a0 = args[0];
  const cb = args.find((a) => a.t === 'f');
  const o = args.find((a) => a.t === 'o' && !a.url);
  let m = optGet(I, o, 'method');
  if (!m || key === 'get') m = C('GET');
  const kinds = methodKinds(I, m, true);
  let url = a0;
  if (a0 === o || (a0?.t === 'u' && a0.vs.some((x) => x === o))) {
    const h = optGet(I, o, 'hostname') || optGet(I, o, 'host');
    if (h) {
      hostEff(I, kinds, h);
      url = null;
    } else if (optGet(I, o, 'socketPath')) url = null;
    else url = I.get(o, 'href') || UNDEF;
  }
  if (url) netEff(I, kinds, url);
  if (cb) I.branch(() => I.call(cb, [DATA]));
  I.callbacks(args.filter((a) => a !== cb));
  return DATA;
}
function httpLib(I, f, key, args, d) {
  const { root, p } = f;
  const a0 = args[0],
    a1 = args[1];
  if (root === 'axios' || root === 'gaxios') {
    if (d.pure) {
      I.scratch(() => I.callbacks(args));
      return DATA;
    }
    if (key === 'create')
      return L('axios', 'axios.inst', { base: optGet(I, a0, 'baseURL') || d.base }, true);
    if (
      /^(isAxiosError|isCancel|getUri|toFormData|spread|all|AxiosError|source|CancelToken|AxiosHeaders)$/.test(
        key,
      )
    )
      return key === 'isAxiosError' ? DATA : DATA;
    let m, url, cfg;
    if (/^(get|delete|head|options)$/.test(key)) {
      m = C(key.toUpperCase());
      url = a0;
      cfg = a1;
    } else if (/^(post|put|patch|postForm|putForm|patchForm)$/.test(key)) {
      m = C(key.toUpperCase().replace('FORM', ''));
      url = a0;
      cfg = args[2];
    } else {
      if (a0 && a0.t === 'o') {
        cfg = a0;
        url = optGet(I, a0, 'url');
      } else if (a0 && a0.t === 'd') {
        cfg = null;
        if (a0.k === 'gap') return a0.rep ? REPORTED : I.gap('axios request config not resolved');
        url = a0.k === 'param' ? a0 : optGet(I, a1, 'url') || C('/');
        cfg = a1;
        if (a0.k === 'data' || a0.k === 'cfg') {
          m = DATA;
        }
      } else {
        url = a0;
        cfg = a1;
      }
      m = optGet(I, cfg, 'method') || m || C('GET');
    }
    const base = optGet(I, cfg, 'baseURL') || d.base;
    netEff(I, methodKinds(I, m, !!optGet(I, cfg, 'data')), base ? joinUrl(I, base, url) : UN(url));
    return DATA;
  }
  if (root === 'undici') {
    if (
      /^(setGlobalDispatcher|getGlobalDispatcher|Agent|ProxyAgent|FormData|Headers|close|destroy|EnvHttpProxyAgent)$/.test(
        key,
      )
    )
      return DATA;
    if (/Pool|Client/.test(p) && f.inst) {
      netEff(I, methodKinds(I, optGet(I, a0, 'method')), UN(d.args?.[0]));
      return DATA;
    }
    return httpCall(I, a0, a1);
  }
  if (root === 'openapi-fetch') {
    if (/^(GET|POST|PUT|PATCH|DELETE|HEAD)$/.test(key)) {
      netEff(I, [key === 'GET' || key === 'HEAD' ? 'net_read' : 'net_write'], d.base || D('cfg'));
      return DATA;
    }
    if (key === 'use') return DATA;
    return L(root, 'openapi-fetch.inst', { base: optGet(I, a0, 'baseUrl') }, true);
  }
  if (root === 'graphql-request') {
    if (/setHeader/.test(key)) return DATA;
    netEff(I, ['net_write'], f.inst ? UN(d.args?.[0]) : UN(a0));
    return DATA;
  }
  if (
    root === 'got' ||
    root === 'ky' ||
    root === 'ofetch' ||
    root === 'superagent' ||
    root === 'needle' ||
    root === 'request'
  ) {
    if (key === 'extend' || key === 'create' || key === 'defaults')
      return L(
        root,
        root + '.inst',
        {
          base:
            optGet(I, a0, 'prefixUrl') ||
            optGet(I, a0, 'baseURL') ||
            optGet(I, a0, 'baseUrl') ||
            d.base,
        },
        true,
      );
    if (/^(get|head)$/.test(key)) {
      netEff(I, ['net_read'], joinUrl(I, d.base || optGet(I, a1, 'prefixUrl'), a0));
      return DATA;
    }
    if (/^(post|put|patch|delete|del)$/.test(key)) {
      netEff(I, ['net_write'], joinUrl(I, d.base || optGet(I, a1, 'prefixUrl'), a0));
      return DATA;
    }
    if (/^(json|text|buffer|set|send|query|timeout|auth|type|accept|field|attach)$/.test(key))
      return DATA;
    return httpCall(I, a0, a1, d.base || optGet(I, a1, 'baseURL') || optGet(I, a1, 'prefixUrl'));
  }
  if (/^(Headers|FormData|Response|AbortError|FetchError|isRedirect|Blob|File)$/.test(key))
    return DATA;
  if (root === 'axios-retry') return DATA;
  if (root === 'fetch-retry' || root === 'fetch-cookie') return L('node-fetch', 'node-fetch');
  if (root === '@octokit/request') return sdkCall(I, SDK['@octokit/core'], f, 'request', args, d);
  return httpCall(I, a0, a1);
}
function dbCall(I, kind, f, key, args, d, recv) {
  const { root, p } = f;
  const a0 = args[0];
  I.callbacksLater = null;
  const T = '<configured>';
  const note = root + (d.file ? '; file ' + (fileTargets(d.file)[0].T || '?') : '');
  const par = d.file ? taintOf(d.file) : null;
  const eff = (ks, pr) => {
    for (const k of ks) I.effect(k, par ? '*' : T, par ? par.n : null, note);
  };
  const inst = (dd = {}) => L(root, root + '.inst', { ...d, ...dd }, true);
  const cbs = () => I.callbacks(args.filter((a) => a.t === 'f'));
  if (kind === 1 || kind === 'f' || kind === 'm') {
    if (
      kind === 'f' &&
      (p === root || /^(open|openDatabase|createClient|Database)$/.test(key)) &&
      !f.inst
    ) {
      const v = a0?.t === 'o' ? optGet(I, a0, 'filename') || optGet(I, a0, 'url') : a0;
      if (v) dbOpen(I, v);
      return inst({ file: v });
    }
    if (
      /^(connect|createConnection|createPool|createClient|getConnection|promise|input|request|pool|Pool|acquire|driver|session|connectionPool|ConnectionPool|neon|verbose|create|loadExtension|basic|unsafeMode|cursor|connectAsync|DBSQLClient|openSession|executeStatement_)$/.test(
        key,
      ) &&
      !(root === 'postgres')
    ) {
      if (args.some((a) => a.t === 'f'))
        I.branch(() => {
          for (const a of args)
            if (a.t === 'f') I.call(a, [{ t: 'c', v: null, soft: true }, inst()]);
        });
      return inst();
    }
    if (
      /^(end|close|release|destroy|on|off|escape|escapeId|format|types|setTypeParser|removeAllListeners|serialize|parallelize|ping|threadId|isOpen|interrupt|int|integer|toString|toNumber|isInt)$/.test(
        key,
      )
    ) {
      cbs();
      return DATA;
    }
    if (
      /^(query|execute|exec|prepare|run|all|get|each|raw|batch|unsafe|executeQuery|runAndReadAll|runAndRead|sql|executeStatement|readQuery|writeQuery|executeRead|executeWrite|executeMultiple|iterate|values|pragma|command|insert|first|transaction|beginTransaction|commit|rollback|begin|streamAsync|stream|finalize|bind|pluck|expand|safeIntegers|json|text|fetchAll)$/.test(
        key,
      ) ||
      root === 'postgres' ||
      root === '@neondatabase/serverless'
    ) {
      if (
        d.stmt &&
        /^(run|all|get|each|iterate|values|execute|finalize|bind|pluck|raw|expand|safeIntegers)$/.test(
          key,
        )
      ) {
        cbs();
        return /^(bind|pluck|raw|expand|safeIntegers)$/.test(key) ? f : DATA;
      }
      if (
        root === 'postgres' &&
        p === 'postgres' &&
        a0 &&
        ((isStr(a0) && /^postgres/.test(a0.v)) || a0.t !== 'c')
      )
        return L(root, 'postgres.sql', d, true);
      if (
        key === 'transaction' ||
        key === 'executeRead' ||
        key === 'executeWrite' ||
        (key === 'begin' && args.some((a) => a.t === 'f'))
      ) {
        const fn = args.find((a) => a.t === 'f');
        if (fn) {
          if (kind === 'f') return fn;
          return I.call(fn, [inst()]);
        }
        return DATA;
      }
      if (/^(beginTransaction|commit|rollback|begin|json|text|fetchAll|stream)$/.test(key))
        return DATA;
      if (key === 'pragma') return DATA;
      if (key === 'insert') {
        eff(['db_write']);
        return DATA;
      }
      let q =
        a0?.t === 'o'
          ? optGet(I, a0, 'text') ||
            optGet(I, a0, 'sql') ||
            optGet(I, a0, 'query') ||
            optGet(I, a0, 'sqlText')
          : a0;
      if (!q || isNil(q)) {
        if (d.stmt) return DATA;
        q = D('data');
      }
      if (q.t === 'a') {
        for (const e of [...q.els, q.rest].filter(Boolean)) {
          const s = e.t === 'o' ? optGet(I, e, 'sql') || e : e;
          const [k] = sqlKinds(s);
          eff(k);
        }
      } else {
        const [k, pr] = sqlKinds(q);
        if (flat(q).some((x) => x.t === 'd' && x.k === 'gap')) {
          I.gap('SQL text not resolved');
        }
        eff(k, pr);
      }
      if (args.some((a) => a.t === 'f'))
        I.branch(() => {
          for (const a of args)
            if (a.t === 'f') I.call(a, [{ t: 'c', v: null, soft: true }, DATA, DATA]);
        });
      return key === 'prepare' ? L(root, root + '.stmt', { ...d, stmt: 1 }, true) : DATA;
    }
    if (root === 'knex') {
      if (/^(select|first|where|from|table|count|columnInfo|pluck)$/.test(key)) {
        eff(['db_read']);
        return inst();
      }
      if (/^(insert|update|delete|del|raw)$/.test(key)) {
        eff(key === 'raw' ? sqlKinds(UN(a0))[0] : ['db_write']);
        return inst();
      }
      return inst();
    }
    if (kind === 1 && p === root) return inst();
    cbs();
    return I.gap(`${root}.${key}()`);
  }
  if (
    p === root ||
    (/^(connect|createClient|db|collection|Redis|Client|admin|duplicate|multi|pipeline|model|define|getRepository|createQueryBuilder|initialize|authenticate|openTable|getClient|manager|from|where|orderBy|limit|offset|leftJoin|innerJoin|set|values|returning|drizzle|sql|eq|and|or|desc|asc|sort|project|skip|toArray|hasNext|next|exec|open|quit|disconnect|close|end|\$connect|\$disconnect|sync|isValid|Schema|startSession|on|createSchema|pgTable|sqliteTable|text|integer|raw|like|inArray|groupBy|as|ping|lean|populate|getTableName)$/.test(
      key,
    ) &&
      !(key === 'exec' && !d.op))
  ) {
    const r = args.find((a) => a.t === 'f');
    if (r) I.callbacks(args);
    if (key === 'initialize' || key === 'toArray' || key === 'next')
      return key === 'initialize' ? inst() : DATA;
    return inst();
  }
  const rd =
    /^(get|mget|hget|hgetall|hmget|smembers|scard|sismember|lrange|llen|zrange|zscore|zcard|keys|scan|exists|ttl|pttl|type|info|dbsize|strlen|find|findOne|findMany|findUnique|findFirst|findAll|findById|findAndCount|findUniqueOrThrow|findFirstOrThrow|count|countDocuments|estimatedDocumentCount|distinct|aggregate|groupBy|listCollections|listDatabases|indexes|listIndexes|stats|explain|select|search|query|scroll|list|getCollection|getCollections|getAll|hkeys|hvals|hlen|hexists|xrange|xlen|memory|getMany|getOne|getRawMany|listTables|hGetAll|sMembers|lRange|zRange|scanIterator|dbSize|hGet|mGet|tableNames|countRows|command|watch|options|\$queryRaw|\$queryRawUnsafe|cat|indices|retrieve|findOneBy|findBy|listTools|xread|getrange|heartbeat|collectionExists|embed)/i;
  const both =
    /^(\$queryRaw|\$queryRawUnsafe|call|sendCommand|runCommand|command|aggregate|query)$/;
  if (
    /^(call|sendCommand|runCommand|command|query|execute)$/.test(key) &&
    !/chroma|qdrant|elastic|lance/.test(root)
  )
    eff(
      root === 'typeorm' || root === 'sequelize' || root === 'drizzle-orm'
        ? sqlKinds(UN(a0))[0]
        : ['db_read', 'db_write'],
    );
  else eff([rd.test(key) ? 'db_read' : 'db_write']);
  I.callbacks(args);
  return inst({ op: 1 });
}
function browserCall(I, f, key, args, d) {
  const a0 = args[0];
  const pg = () => L(f.root, 'playwright.page', d, true);
  const nm =
    /chromium|firefox|webkit/.exec(f.p)?.[0] || (/puppeteer/.test(f.root) ? 'chrome' : 'chromium');
  if (/^(launch|launchPersistentContext|launchServer)$/.test(key)) {
    const ex = optGet(
      I,
      args.find((a) => a.t === 'o'),
      'executablePath',
    );
    I.effect('exec', nm, null, 'starts a browser');
    return pg();
  }
  if (/^(connect|connectOverCDP)$/.test(key)) {
    netEff(
      I,
      ['net_write'],
      a0?.t === 'o'
        ? optGet(I, a0, 'browserURL') || optGet(I, a0, 'browserWSEndpoint') || C('http://localhost')
        : UN(a0),
    );
    return pg();
  }
  if (/^(get|post|put|patch|delete|head|fetch)$/.test(key) && a0) {
    netEff(
      I,
      key === 'fetch'
        ? methodKinds(I, optGet(I, a1_(args), 'method'))
        : [/^(get|head)$/.test(key) ? 'net_read' : 'net_write'],
      UN(a0),
    );
    return DATA;
  }
  if (key === 'from' || key === 'fromNullable') return pg();
  if (key === 'goto') {
    netEff(I, ['net_read'], UN(a0));
    return DATA;
  }
  if (/^(setContent|goBack|goForward|reload)$/.test(key)) return DATA;
  if (
    /^(click|dblclick|tap|fill|type|press|check|uncheck|selectOption|select|setInputFiles|evaluate|evaluateHandle|evaluateAll|\$eval|\$\$eval|dragTo|dragAndDrop|dispatchEvent|addScriptTag|addInitScript|hover|focus|pressSequentially|down|up|move|wheel|submit|uploadFile)$/.test(
      key,
    )
  ) {
    if (
      /^(evaluate|\$eval|\$\$eval|evaluateAll|evaluateHandle|addInitScript|hover|focus|move|wheel|down|up)$/.test(
        key,
      )
    ) {
      const t = taintOf(UN(a0));
      if (key.includes('eval') && t && !flat(a0).some((x) => x.t === 'f')) {
        I.effect(
          'net_write',
          '*',
          null,
          'runs a script given by ' + (t.n || 'the caller') + ' in the page',
        );
      }
      return DATA;
    }
    if (key === 'setInputFiles' || key === 'uploadFile')
      fileEff(I, 'file_read', args[args.length - 1]);
    I.effect('net_write', '*', null, 'acts on the open page');
    return DATA;
  }
  if (key === 'screenshot' || key === 'pdf') {
    const pv = optGet(
      I,
      args.find((a) => a.t === 'o'),
      'path',
    );
    if (pv && !isNil(pv)) fileEff(I, 'file_write', pv);
    return DATA;
  }
  if (key === 'saveAs') {
    fileEff(I, 'file_write', UN(a0));
    return DATA;
  }
  if (key === 'storageState') {
    const pv = optGet(I, a0, 'path');
    if (pv && !isNil(pv)) fileEff(I, 'file_write', pv);
    return DATA;
  }
  if (
    /^(newPage|newContext|pages|contexts|context|browser|page|locator|getBy\w+|first|last|nth|frame|frames|mainFrame|frameLocator|\$|\$\$|waitForSelector|keyboard|mouse|filter|target|targets|createCDPSession|newCDPSession|createBrowserContext|defaultBrowserContext|request|tracing|elementHandle|asElement|all|waitForEvent|waitForFunction|use|parent)$/.test(
      key,
    )
  )
    return key === 'pages' ||
      key === 'contexts' ||
      key === 'frames' ||
      key === 'all' ||
      key === '$$' ||
      key === 'targets'
      ? A([], pg())
      : pg();
  if (key === 'route' || key === 'exposeFunction') {
    I.callbacks(args);
    return DATA;
  }
  I.callbacks(args);
  if (
    !/^(wait|is|get|input|inner|text|all|title|url|content|close|set|count|bounding|bring|video|cookies|clear|add|version|user|stop|start|send|detach|request|response|status|header|json|body|method|type|accept|dismiss|message|suggested|path|failure|dispose|unroute|route|abort|continue|fulfill|on|off|remove|view|emulate|create|metrics|disconnect|process|snapshot|aria|describe|highlight|scroll|blur|opener|expose|grant|reset|storage|name|args|location|text|property|jsonValue|executable|devices|chromium|firefox|webkit|errors|selectors|connected)/i.test(
      key,
    )
  )
    return I.gap(f.root + '.' + key);
  return DATA;
}
const a1_ = (a) => a[1];
const GH = {
  gmail: 'gmail.googleapis.com',
  drive: 'www.googleapis.com',
  calendar: 'www.googleapis.com',
  oauth2: 'www.googleapis.com',
};
function googleCall(I, f, key, args, d) {
  const rest = f.p
    .slice(f.root.length)
    .split('.')
    .filter((x) => x && x !== 'google' && x !== 'default' && !/^\w+_v\d/.test(x));
  if (rest[0] === 'auth' || /OAuth2|GoogleAuth|JWT/.test(f.p)) {
    if (
      /^(getToken|refreshAccessToken|revokeToken|getAccessToken|refreshToken|authorize|getTokenInfo|verifyIdToken)$/.test(
        key,
      )
    )
      I.effect('net_write', 'oauth2.googleapis.com');
    if (key === 'generateAuthUrl') return C('https://accounts.google.com/o/oauth2/v2/auth');
    return f.inst ? DATA : L(f.root, 'googleapis.auth', d, true);
  }
  if (!d.svc) {
    const svc = f.root.startsWith('@googleapis/') ? f.root.slice(12) : rest[0];
    return L(f.root, f.root, { svc }, true);
  }
  const host = GH[d.svc] || d.svc + '.googleapis.com';
  if (key === 'options') return DATA;
  const w =
    !/^(get|list|export|search|query|lookup|batchGet|getProfile|download|watchList|aggregatedList|getIamPolicy_|runReport_)/.test(
      key,
    ) ||
    /^(getIamPolicy|batchGetByDataFilter)$/.test(key) ||
    (d.svc === 'searchconsole' && key === 'query') ||
    (d.svc === 'webmasters' && key === 'query') ||
    (d.svc === 'calendar' && f.p.includes('freebusy')) ||
    (d.svc.startsWith('analytics') && /^run|^batchRun/.test(key));
  I.effect(w ? 'net_write' : 'net_read', host);
  return DATA;
}
function sdkCall(I, s, f, key, args, d, recv) {
  if (s.quiet) {
    return DATA;
  }
  if (s.local && s.local.test(key)) return L(f.root, f.root + '.inst', d, true);
  const cbs = () => I.callbacks(args);
  if (!f.inst && f.p === f.root && !recv)
    return L(
      f.root,
      f.root + '.inst',
      {
        args,
        base:
          optGet(
            I,
            args.find((a) => a.t === 'o'),
            'baseUrl',
          ) ||
          optGet(
            I,
            args.find((a) => a.t === 'o'),
            'baseURL',
          ),
      },
      true,
    );
  if (
    !f.inst &&
    !recv?.inst &&
    /^(tavily|createClient|graphql|replicate|setApiKey|client|setAccessToken|Client|neon|webhooks|getPersonalAccessTokenHandler|getHandlerFromToken|getBearerHandler|defaults|configure|base)$/.test(
      key,
    ) &&
    key !== 'graphql'
  )
    return L(f.root, f.root + '.inst', { args }, true);
  const eff = (k) => {
    if (d.base && !isNil(d.base)) netEff(I, [k], d.base);
    else if (s.host === '<configured>') I.effect(k, '<configured>');
    else I.effect(k, s.host);
  };
  if (s.db === 'supabase') {
    if (/^(select)$/.test(key)) eff(d.w ? 'net_write' : 'net_read');
    else if (
      /^(insert|update|upsert|delete|rpc|invoke|upload|remove|move|copy|signInWithPassword|signUp|signInWithOtp|signOut|createSignedUrl)$/.test(
        key,
      )
    ) {
      eff('net_write');
      return L(f.root, f.root + '.inst', { ...d, w: 1 }, true);
    } else if (/^(download|list|getUser|listBuckets)$/.test(key)) eff('net_read');
    cbs();
    return L(f.root, f.root + '.inst', d, true);
  }
  if (/octokit/.test(f.root)) {
    if (key === 'graphql') {
      eff('net_write');
      return DATA;
    }
    if (key === 'request' && args[0]) {
      const v = args[0];
      const ms = partsAlts(v).map((p) =>
        typeof p[0] === 'string' ? /^\s*(\w+)\s/.exec(p[0])?.[1] : null,
      );
      for (const m of ms)
        if (m) eff(/^(GET|HEAD)$/i.test(m) ? 'net_read' : 'net_write');
        else if (typeof partsAlts(v)[0][0] === 'string') eff('net_read');
        else {
          eff('net_read');
          eff('net_write');
        }
      return DATA;
    }
    if (key === 'paginate' || key === 'iterator') {
      eff('net_read');
      if (args[1]?.t === 'f') cbs();
      return A([], DATA);
    }
    if (/^(defaults|plugin|auth|hook|log)$/.test(key)) return f;
  }
  if (s.chain && s.chain.test(key)) return L(f.root, f.root + '.inst', d, true);
  if (
    /^(on|use|setHeader|setToken|channel|command|event|start|login|configure|close|flush|shutdown|stop|toString|webhooks)$/.test(
      key,
    ) &&
    !s.post
  ) {
    cbs();
    return recv || DATA;
  }
  if (/^(on|flush|shutdown|command|event)$/.test(key)) {
    cbs();
    return DATA;
  }
  if (
    /^(isFullPage|isFullBlock|isNotionClientError|isFullDatabase|toFile|APIError|extractText)/.test(
      key,
    )
  )
    return DATA;
  if (
    [
      'chats',
      'conversations',
      'models',
      'getGenerativeModel',
      'startChat',
      'base',
      'table',
      'index',
      'Index',
      'namespace',
      'actor',
      'run',
      'dataset',
      'task',
      'keyValueStore',
      'actors',
      'runs',
      'datasets',
      'log',
    ].includes(key) &&
    /google|airtable|pinecone|apify/.test(f.root)
  )
    return L(f.root, f.p, d, true);
  if (f.p.split('.').length <= 1 && !f.inst) return DATA;
  eff(s.post ? 'net_write' : s.get.test(key) ? 'net_read' : 'net_write');
  cbs();
  return DATA;
}
function mcpCall(I, f, key, args, d, recv, n, ctx) {
  if (/Client/.test(f.p) && !/^(OAuth|register)/.test(key) && f.inst) {
    if (
      /^(callTool|request|readResource|getPrompt|listTools|listResources|connect|listPrompts|ping)$/.test(
        key,
      )
    ) {
      if (key === 'connect') {
        const t = args[0];
        for (const x of flat(UN(t)))
          if (x.t === 'l' && x.d?.args) {
            if (/Stdio/.test(x.p))
              doExec(
                I,
                optGet(I, x.d.args[0], 'command') || DATA,
                optGet(I, x.d.args[0], 'args'),
                'file',
              );
            else if (/SSE|Streamable|WebSocket/.test(x.p))
              netEff(I, ['net_write'], UN(x.d.args[0]));
          }
        return DATA;
      }
      return I.gap(`forwards to another MCP server (${key})`);
    }
    return DATA;
  }
  if (key === 'connect') I.connected = true;
  if (key === 'handleRequest' || key === 'handlePostMessage') return DATA;
  I.callbacks(
    args.filter(
      (a) => a.t === 'f' && !/^(resource|prompt|registerResource|registerPrompt)$/.test(key),
    ),
  );
  return /^(createMcpExpressApp|createMcpHonoApp)$/.test(key)
    ? L('express', 'express.app', {}, true)
    : DATA;
}
function cmdCall(I, f, key, args, d, recv) {
  // commander/yargs: run the action that matches the chosen subcommand
  const root = f.root;
  const a0 = args[0];
  if (!f.d || !f.d.reg) {
    const g = (I['cmd_' + root] ??= { cmd: null, reg: [] });
    if (
      f.p === root ||
      key === 'default' ||
      key === 'yargs' ||
      key === 'hideBin' ||
      key === 'createCommand'
    ) {
      if (key === 'hideBin') return DATA;
      return L(root, root + '.inst', g, true);
    }
    d = g;
  }
  if (key === 'hideBin') return DATA;
  const mk_ = (dd) => L(root, root + '.inst', dd, true);
  const cname = (v) =>
    isStr(v) ? v.v.trim().split(/\s+/)[0] : v?.t === 'a' ? cname(v.els[0]) : null;
  if (key === 'command') {
    if (root === 'yargs' && a0?.t === 'o') {
      const h = I.get(a0, 'handler');
      d.reg.push({ cmd: cname(I.get(a0, 'command')), fn: h });
      return mk_(d);
    }
    const nm = cname(a0);
    const isDef =
      args[args.length - 1]?.t === 'o' &&
      truth(optGet(I, args[args.length - 1], 'isDefault') || UNDEF) === true;
    if (root === 'yargs' || args.filter((a) => a.t === 'f').length > 1) {
      const fns = args.filter((a) => a.t === 'f');
      d.reg.push({ cmd: /^(\$0|\*)/.test(nm || '') ? null : nm, fn: fns[fns.length - 1] });
      return mk_(d);
    }
    return mk_({ cmd: isDef ? null : nm, reg: d.reg, up: d });
  }
  if (key === 'action') {
    d.reg.push({ cmd: d.cmd, fn: a0 });
    return mk_(d);
  }
  if (key === 'addCommand') {
    const c = a0?.t === 'l' ? a0.d : null;
    if (c?.reg) d.reg.push(...c.reg);
    return mk_(d);
  }
  if (key === 'Command' || key === 'name') return mk_(d);
  if (/^(parse|parseAsync|parseSync)$/.test(key)) {
    runCmds(I, f);
    return root === 'yargs' ? D('cfg', 'argv') : mk_(d);
  }
  if (key === 'opts' || key === 'optsWithGlobals' || key === 'getOptionValue')
    return D('cfg', 'argv');
  if (key === 'help' || key === 'outputHelp') return DATA;
  if (/^(option|requiredOption|positional|argument|hook)$/.test(key)) return mk_(d);
  return mk_(d);
}
function runCmds(I, f) {
  const d = f.d?.reg ? f.d : I['cmd_' + f.root];
  if (!d || d.ran) return;
  d.ran = true;
  const cfg = D('cfg', 'argv');
  const all = d.reg.filter((r) => r.fn);
  const want = I.sub ?? (I.argv ? (I.argv[0] ?? null) : undefined);
  let sel = want === undefined ? all : all.filter((r) => (r.cmd ?? null) === (want ?? null));
  if (want !== undefined && !sel.length && want) sel = all.filter((r) => r.cmd == null);
  const go = () => {
    for (const r of sel) I.branch(() => I.callU(r.fn, [cfg, cfg, cfg, cfg], null));
  };
  go();
}
