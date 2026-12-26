#!/usr/bin/env python3
"""short view of an out.json"""

import json
import sys

o = json.load(open(sys.argv[1]))
print(
    o["package"],
    o.get("version"),
    o["status"],
    o.get("error"),
    o.get("timing"),
    "guessed:",
    list(o.get("env_guessed") or {}),
    "ports:",
    o.get("ports_opened"),
)


def pr(w):
    for e in w.get("effects", []):
        print(
            "     -" if e.get("minor") else "    *",
            e["kind"],
            e["target"],
            e["param"] or "",
            "|",
            e["note"] or "",
            "|",
            "; ".join(e["detail"])[:230],
            "| via",
            ",".join(e["via"]),
        )
    for c in w.get("connects", []):
        print("     CONNECT", c)
    if w.get("listens"):
        print("     LISTENS", w["listens"])
    for g in w.get("gaps", []):
        print("     gap:", g)


print("  startup")
pr(o.get("startup") or {})
for c in o.get("calls", []):
    print(
        "  ",
        c["tool"],
        json.dumps(c["arguments"])[:120],
        "->",
        c["outcome"],
        c.get("ms"),
        "ms",
        (c.get("response") or "")[:160],
    )
    pr(c)
if o["status"] in ("error", "started"):
    print("  stderr:", (o.get("stderr_tail") or "")[-700:], o.get("stdout_junk"))
