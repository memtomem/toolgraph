# Runner

You check the map against what servers really do. Read [../RECORD.md](../RECORD.md) and
[../sandbox/README.md](../sandbox/README.md), which explains plans. Package code runs only through
`runner/run.py`.

For each server:

1. `python3 reader/ctx.py <package>`, and the tool schemas in `work/lists/<slug>.json`.
2. Write a plan: fixtures, dummy keys, plausible answers of the fake API in the right shape so that the
   code goes past its first request, and one or two calls per tool with distinctive, harmless values. On
   a big server cover every kind of tool (each shared helper, each odd one), at least 30 calls.
3. `sudo python3 runner/run.py <package> plan.json` prints the effects it saw that are NOT IN THE MAP and
   the calls that failed. Improve the plan once or twice where calls did nothing useful.
4. For each effect not in the map, read the code until you understand it. Then correct the record with
   `reader/save.py --on-read`, for all tools that share the cause and not only for the ones you called.
   Cite the line and note "seen in sandbox".
5. Remove an entry when the code shows that the tool never does it. Not triggered is not wrong.
6. A tool stays `complete` only if the run and the code agree.
   `python3 runner/done.py <package>` removes its install and traces.

Usually missing: settings, token and cache files read per call; usage reports and update checks; a look at
the folder before a write; log and history files; child programs; a GET before a POST.

Effects marked `minor` need no entry.
