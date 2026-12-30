"""Where the mapper keeps everything it downloads, installs and records.

``EFFECT_MAPPER_WORK``, or ``work/`` next to this file (ignored by git):

    corpus.json       packages to map: name, version, weekly downloads, integrity
    pkgs/<slug>/      unpacked archives, never installed and never run
    lists/<slug>.json tool lists the sandbox got from the running server
    slices/<slug>.txt the code the analyser followed, per tool
    maps/static.jsonl what the analyser found
    maps/static/      a corrected starting point for one package, if there is one
    maps/read/        what a reader confirmed or corrected
    maps/merged.jsonl the input of scripts/build_effect_map.py
    plans/, outs/     sandbox plans and what the runs saw
    sandbox/          installs, raw traces and the throwaway certificate authority
"""

import os
from pathlib import Path

WORK = Path(os.environ.get("EFFECT_MAPPER_WORK") or Path(__file__).resolve().parent / "work")


def slug(package: str) -> str:
    """A package name as one file name."""
    return package.replace("/", "__")
