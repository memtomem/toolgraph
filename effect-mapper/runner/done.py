#!/usr/bin/env python3
"""done.py <package>: delete its install and raw traces when finished."""

import glob
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from work import WORK, slug

if len(sys.argv) != 2:
    raise SystemExit(__doc__)
for start in (WORK / "sandbox" / "installs", WORK / "sandbox" / "runs"):
    mark = "@" if start.name == "installs" else "-"
    for prefix in ("", "pypi__"):
        name = f"{prefix}{slug(sys.argv[1])}{mark}"
        for folder in glob.glob(glob.escape(str(start / name)) + "*"):
            shutil.rmtree(folder, ignore_errors=True)
