// installs a package's dependencies by name (no scripts) into deps/<pkg>; returns the folder
import { execFile } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { WORK } from './work.mjs';
export function installDeps(name, version, ms = 90000) {
  const dir = path.join(WORK, 'deps', name.replaceAll('/', '__'));
  if (!/^(@[\w.~-]+\/)?[\w.~-]+$/.test(name) || !/^[\w.+-]+$/.test(version))
    return Promise.resolve(null);
  const st = fs.statfsSync(WORK);
  if (st.bavail * st.bsize < 12e9) return Promise.resolve(null);
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(dir + '/package.json', '{"private":true}');
  return new Promise((res) =>
    execFile(
      'npm',
      [
        'install',
        '--ignore-scripts',
        '--omit=dev',
        '--no-audit',
        '--no-fund',
        '--no-bin-links',
        '--no-package-lock',
        '--prefix',
        dir,
        `${name}@${version}`,
      ],
      { cwd: dir, timeout: ms, env: { ...process.env, PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD: '1' } },
      (e) => res(e && !fs.existsSync(dir + '/node_modules') ? null : dir),
    ),
  );
}
export const dropDeps = (dir) =>
  dir &&
  dir.startsWith(path.join(WORK, 'deps') + path.sep) &&
  fs.rmSync(dir, { recursive: true, force: true });
if (process.argv[1] === fileURLToPath(import.meta.url) && process.argv[2])
  installDeps(process.argv[2], process.argv[3]).then((d) => console.log(d));
