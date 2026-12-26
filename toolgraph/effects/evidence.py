"""The provenance of a drafted row, and how a row is recognised as one.

The mark at the end of ``evidence`` is what lets a later draft replace its own
rows and never one a person wrote, and what lets ingest refuse a row that was
only safe while a DENY stood behind it (``toolgraph/manifest/ingest.py``).
"""

from __future__ import annotations

import re

COMPLETE = "complete"
PARTIAL = "partial"
_MARK = re.compile(r"\[effects draft: (complete|partial)\]$")


def drafted_evidence(text: str, coverage: str) -> str:
    return f"{text} [effects draft: {coverage}]"


def drafted_coverage(source: str | None, evidence: str | None) -> str | None:
    """``complete`` or ``partial`` for a drafted row, None for any other.

    A person who takes a row over changes ``source`` or drops the mark; from
    then on it is theirs.
    """
    if source != "inferred" or not evidence:
        return None
    match = _MARK.search(evidence)
    return match.group(1) if match else None
