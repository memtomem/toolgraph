// usage: trace.mjs <slug> [tool]   the functions followed for one tool, and what it was given
import { analyze } from './analyze.mjs';
import { WORK } from './work.mjs';
const r = analyze(WORK + '/pkgs/' + process.argv[2] + '/package', { debug: 1 });
const s = r.slices.find((x) => x.t.name === process.argv[3]) || r.slices[0];
for (const [n, { f }] of s.col.fns)
  console.log(
    r.I.loc(n, f.mod),
    f.name,
    f.mod.src.slice(n.start, n.start + 90).replace(/\s+/g, ' '),
  );
console.log(
  JSON.stringify(
    r.rec.tools
      .find((t) => t.name === s.t.name)
      .effects.map((e) => [e.kind, e.target, e.param, e.evidence]),
  ),
);
console.log(s.col.gaps.keys().toArray().slice(0, 12));
